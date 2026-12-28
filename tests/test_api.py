import json
import time
from io import BytesIO
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient
from conftest import make
from reportlab.pdfgen import canvas

from app.brain import LLMBrain
from app.config import Settings
from app.llm import LLMClient
from app.main import create_app

SENTENCES = [
    "A stack is a structure that returns the newest element first.",
    "A queue is a structure that returns the oldest element first.",
    "Binary search is a method that halves a sorted range every step.",
    "Dynamic programming means storing the results of smaller problems.",
    "A graph is a set of nodes that are connected by edges.",
]


def pdf(lines=SENTENCES):
    buffer = BytesIO()
    page = canvas.Canvas(buffer)
    for row, line in enumerate(lines):
        page.drawString(50, 780 - row * 20, line)
    page.save()
    return buffer.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("app.main.RECONNECT_GRACE", 0)
    with TestClient(create_app(Settings(database_path=str(tmp_path / "t.db")))) as client:
        yield client


def create(client, data=None, content=None, passcode=""):
    return client.post(
        "/api/rooms", data={"name": "Ada", "count": 3} | (data or {}), headers={"X-Host-Passcode": quote(passcode)},
        files=[("exams", ("exam.pdf", content or pdf(), "application/pdf"))])


def wait_for(socket, state):
    for _ in range(50):
        message = socket.receive_json()
        if message.get("state") == state:
            return message
    raise AssertionError(f"never reached {state}")


def test_a_whole_game(client):
    host = create(client).json()
    guest = client.post(f"/api/rooms/{host['code'].lower()}/players", json={"name": "Bob"}).json()
    with client.websocket_connect(f"/ws/{host['code']}") as a, client.websocket_connect(f"/ws/{host['code']}") as b:
        a.send_json({"token": host["token"]})
        b.send_json({"token": guest["token"]})
        wait_for(a, "lobby")
        a.send_json({"type": "next", "index": -1})
        for index in range(3):
            for socket in (a, b):
                view = wait_for(socket, "question")
                assert view["index"] == index
                socket.send_json({"type": "answer", "index": index, "picked": [0], "text": "some words"})
            reveal = wait_for(a, "reveal")["reveal"]
            assert reveal["source"]["page"] == 1 and reveal["source"]["quote"] in reveal["explanation"]
            wait_for(b, "reveal")
            a.send_json({"type": "next", "index": index})
        assert len(wait_for(a, "finished")["players"]) == 2
    path = f"/api/rooms/{host['code']}/missed.apkg"
    assert client.get(path, headers={"X-Player-Token": guest["token"]}).content[:2] == b"PK"
    assert client.get(path, headers={"X-Player-Token": "wrong"}).status_code == 403
    path = path.replace(".apkg", ".json")
    room = client.app.state.rooms.get(host["code"])
    missed = room.missed(room.by_token(guest["token"]))
    cards = client.get(path, headers={"X-Player-Token": guest["token"]}).json()
    assert cards and [c["prompt"] for c in cards] == [q.prompt for q in missed]
    assert client.get(path, headers={"X-Player-Token": "wrong"}).status_code == 403


@pytest.mark.parametrize("kind", ["json", "apkg"])
def test_no_cards_before_the_game_is_over(client, kind):
    host = create(client).json()
    response = client.get(f"/api/rooms/{host['code']}/missed.{kind}", headers={"X-Player-Token": host["token"]})
    assert response.status_code == 409 and "model_answer" not in response.text


def open_room_with_replies(tmp_path, monkeypatch, *replies):
    """Creates a room for three questions with an Anthropic service that sends these replies."""
    monkeypatch.setattr("app.main.RECONNECT_GRACE", 0)
    replies = iter(replies)

    def respond(_):
        text, stop_reason = next(replies)
        return httpx.Response(200, json={"content": [{"type": "text", "text": text}], "stop_reason": stop_reason})

    settings = Settings("anthropic", "m", "k", "pass", str(tmp_path / "t.db"))
    brain = LLMBrain(LLMClient(settings, httpx.MockTransport(respond)))
    with TestClient(create_app(settings, brain)) as client:
        host = create(client, passcode="pass").json()
        with client.websocket_connect(f"/ws/{host['code']}") as socket:
            socket.send_json({"token": host["token"]})
            while (message := socket.receive_json())["state"] == "preparing":
                pass
            return message


def test_a_room_opens_although_the_reply_was_cut_off(tmp_path, monkeypatch):
    questions = json.dumps({"questions": [
        {"kind": "single", "prompt": f"Question {n}", "options": ["a", "b"], "correct": [0],
         "model_answer": "a", "estimated_seconds": 20} for n in range(6)
    ]})
    reviews = json.dumps({"reviews": [{"index": n, "keep": True} for n in range(5)]})
    view = open_room_with_replies(
        tmp_path, monkeypatch, (questions[:-40], "max_tokens"), (reviews, "end_turn"))
    assert view["state"] == "lobby" and view["total"] == 3


def test_a_room_that_cannot_open_says_why(tmp_path, monkeypatch):
    view = open_room_with_replies(tmp_path, monkeypatch, *[("", "max_tokens")] * 3)
    assert view["state"] == "failed" and "length limit" in view["error"]


def test_wrong_token_cannot_connect(client):
    code = create(client).json()["code"]
    with client.websocket_connect(f"/ws/{code}") as socket:
        socket.send_json({"token": "ğuess"})
        assert socket.receive()["code"] == 4004


def test_a_player_comes_back_to_a_running_game(client):
    host = create(client).json()
    code = host["code"]
    guest = client.post(f"/api/rooms/{code}/players", json={"name": "Bob"}).json()
    room = client.app.state.rooms.get(code)
    with client.websocket_connect(f"/ws/{code}") as a:
        a.send_json({"token": host["token"]})
        wait_for(a, "lobby")
        with client.websocket_connect(f"/ws/{code}") as b:
            b.send_json({"token": guest["token"]})
            wait_for(b, "lobby")
            a.send_json({"type": "next", "index": -1})
            wait_for(b, "question")
            for socket in (a, b):
                socket.send_json({"type": "answer", "index": 0, "picked": room.questions[0].correct})
            before = wait_for(b, "reveal")
        a.send_json({"type": "next", "index": 0})
        wait_for(a, "question")

        with client.websocket_connect(f"/ws/{code}") as b:
            b.send_json({"token": guest["token"]})
            after = wait_for(b, "question")
            score = {p["id"]: p["score"] for p in before["players"]}[before["you"]["id"]]
            me = next(p for p in after["players"] if p["id"] == after["you"]["id"])
            assert after["index"] == 1 and len(after["players"]) == 2
            assert (me["id"], me["name"], me["score"]) == (before["you"]["id"], "Bob", score)
            assert score > 0
            b.send_json({"type": "answer", "index": 1, "picked": [0]})
            while not after["mine"]:
                after = wait_for(b, "question")


def test_a_broken_character_does_not_freeze_the_room(client):
    host = create(client).json()
    code = host["code"]
    joined = client.post(f"/api/rooms/{code}/players", content=b'{"name": "Bob\\ud800"}',
                         headers={"Content-Type": "application/json"})
    assert joined.status_code == 400 and "cannot be shown" in joined.json()["detail"]
    guest = client.post(f"/api/rooms/{code}/players", json={"name": "Bob"}).json()
    client.app.state.rooms.get(code).questions[:] = [make("open")]
    with client.websocket_connect(f"/ws/{code}") as a, client.websocket_connect(f"/ws/{code}") as b:
        a.send_json({"token": host["token"]})
        b.send_json({"token": guest["token"]})
        wait_for(a, "lobby")
        a.send_json({"type": "next", "index": -1})
        wait_for(b, "question")
        b.send_text('{"type": "answer", "index": 0, "text": "last \\ud800"}')
        while (message := b.receive_json())["type"] != "error":
            pass
        assert "cannot be shown" in message["message"]
        for socket in (a, b):
            socket.send_json({"type": "answer", "index": 0, "text": "last in"})
        assert wait_for(a, "reveal") and wait_for(b, "reveal")


def test_nobody_can_take_the_place_of_an_offline_player(client):
    host, other = create(client).json(), create(client).json()
    code = host["code"]
    guest = client.post(f"/api/rooms/{code}/players", json={"name": "Bob"}).json()
    with client.websocket_connect(f"/ws/{code}") as a:
        a.send_json({"token": host["token"]})
        lobby = wait_for(a, "lobby")
        # Neither the name nor anything that the other players can see is enough.
        assert client.post(f"/api/rooms/{code}/players", json={"name": "bob"}).status_code == 400
        a.send_json({"type": "next", "index": -1})
        question = wait_for(a, "question")
        assert client.post(f"/api/rooms/{code}/players", json={"name": "Bob"}).status_code == 400
        assert guest["token"] not in str(lobby) + str(question)
        bob = next(p for p in question["players"] if p["name"] == "Bob")
        assert not bob["online"]
        for guess in (bob["id"], "Bob", "", None, other["token"]):
            with client.websocket_connect(f"/ws/{code}") as socket:
                socket.send_json({"token": guess})
                assert socket.receive()["code"] == 4004


def test_bad_uploads(client):
    assert create(client, content=b"not a pdf").status_code == 400
    assert "selectable text" in create(client, content=pdf([])).json()["detail"]
    assert client.post("/api/rooms", data={"name": "Ada"}).status_code == 400
    assert create(client, {"count": 99}).status_code == 422
    assert create(client, {"name": "  "}).status_code == 400
    assert not client.app.state.rooms.rooms


def test_too_large_upload_is_refused_early(client, monkeypatch):
    monkeypatch.setattr("app.main.MAX_UPLOAD", 100)
    assert create(client).status_code == 413


def test_passcode(tmp_path, monkeypatch):
    settings = Settings(host_passcode="şifre", database_path=str(tmp_path / "t.db"))
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/config").json()["needs_passcode"]
        started = time.monotonic()
        assert create(client, passcode="wrong").status_code == 403
        assert time.monotonic() - started >= 1
        assert create(client, passcode="şifre").status_code == 200


def body_that_must_not_be_read():
    raise AssertionError("the body was read")
    yield b""


def test_large_requests_are_refused_without_reading_them(tmp_path):
    settings = Settings(host_passcode="şifre", database_path=str(tmp_path / "t.db"))
    with TestClient(create_app(settings)) as client:
        def post(path, size):
            return client.post(path, content=body_that_must_not_be_read(), headers={"Content-Length": str(size)})
        assert post("/api/rooms/ABCDEF/players", 1_000_000).status_code == 413
        assert post("/api/rooms", 1_000_000).status_code == 403
        assert post("/api/rooms%0A", 1_000).status_code == 403  # the router accepts this path too


def test_security_headers(client):
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]


def test_an_updated_page_is_not_hidden_by_the_browser_cache(client):
    for path in ("/", "/static/app.js"):
        response = client.get(path)
        assert response.headers["cache-control"] == "no-cache"
        # An unchanged file is confirmed without sending it again.
        etag = response.headers["etag"]
    assert client.get("/static/app.js", headers={"If-None-Match": etag}).status_code == 304


def test_thirty_files_and_one_bad_one(client):
    def upload(number):
        files = [("notes", ("same name.pdf", pdf(), "application/pdf"))] * (number - 1)
        return client.post("/api/rooms", data={"name": "Ada", "language": "en"},
                           files=[*files, ("notes", ("scan.pdf", pdf([]), "application/pdf"))])
    created = upload(30)
    assert created.status_code == 200
    room = client.app.state.rooms.get(created.json()["code"])
    assert len(room.warnings) == 2 and "scan.pdf" in room.warnings[0] and "Only 5 of 8" in room.warnings[1]
    assert upload(31).status_code == 400


def test_question_types_are_chosen_when_the_room_is_created(client):
    code = create(client, {"kinds": ["truefalse", "short"]}).json()["code"]
    room = client.app.state.rooms.get(code)
    deadline = time.monotonic() + 5
    while room.state == "preparing" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert {q.kind for q in room.questions} == {"truefalse", "short"}
    assert create(client, {"kinds": ["riddle"]}).status_code == 422


def test_unknown_language(client):
    assert create(client, {"language": "Klingon"}).status_code == 422


def finish(socket, code, token):
    """Answers every question of a solo room and returns the last view."""
    socket.send_json({"token": token})
    total = wait_for(socket, "lobby")["total"]
    socket.send_json({"type": "next", "index": -1})
    for index in range(total):
        wait_for(socket, "question")
        socket.send_json({"type": "answer", "index": index, "picked": [0], "text": "some words"})
        wait_for(socket, "reveal")
        socket.send_json({"type": "next", "index": index})
    return wait_for(socket, "finished")


def test_a_finished_test_can_be_solved_again(tmp_path, monkeypatch):
    monkeypatch.setattr("app.main.RECONNECT_GRACE", 0)
    settings = Settings(host_passcode="pass", database_path=str(tmp_path / "t.db"))
    with TestClient(create_app(settings)) as client:
        host = create(client, {"mode": "solo"}, passcode="pass").json()
        path, headers = f"/api/rooms/{host['code']}/test.json", {"X-Player-Token": host["token"]}
        assert client.get(path, headers=headers).status_code == 409
        with client.websocket_connect(f"/ws/{host['code']}") as socket:
            finish(socket, **host)
        assert client.get(path, headers={"X-Player-Token": "wrong"}).status_code == 403
        test = client.get(path, headers=headers).json()
        assert len(test["questions"]) == 3 and set(test["missed"]) <= {0, 1, 2}
        # Without the passcode: a friend who only joined does not have it.
        again = client.post("/api/replays", json={"name": "Ada", "questions": test["questions"]})
        assert again.status_code == 200
        with client.websocket_connect(f"/ws/{again.json()['code']}") as socket:
            view = finish(socket, **again.json())
        assert view["replay"] and view["total"] == 3 and view["mode"] == "solo"


def test_a_replay_checks_what_the_browser_sends(client):
    question = make().model_dump()

    def post(**changes):
        return client.post("/api/replays", json={"name": "Ada", "questions": [question]} | changes).status_code

    assert post() == 200
    assert post(questions=[]) == 422
    assert post(questions=[question] * 21) == 422
    assert post(questions=[question | {"correct": [9]}]) == 422
    assert post(questions=[question | {"prompt": "x" * 1024 * 1024}]) == 413
    assert post(name="") == 400
    assert len(client.app.state.rooms.rooms) == 1
    broken = json.dumps({"name": "Ada", "questions": [question | {"prompt": "\ud800"}]})
    response = client.post("/api/replays", content=broken, headers={"Content-Type": "application/json"})
    assert response.status_code == 422
