import time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app.config import Settings
from app.main import create_app

SENTENCES = [
    "A stack returns the element that was inserted most recently.",
    "A queue returns the element that has waited for the longest time.",
    "Binary search needs a sorted array and halves the range every step.",
    "A balanced search tree keeps insertion and deletion logarithmic.",
    "Dynamic programming stores the results of overlapping smaller problems.",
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


def create(client, data=None, content=None):
    return client.post(
        "/api/rooms", data={"name": "Ada", "count": 3} | (data or {}),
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
            assert wait_for(a, "reveal")["reveal"]["source"]["page"] == 1
            wait_for(b, "reveal")
            a.send_json({"type": "next", "index": index})
        assert len(wait_for(a, "finished")["players"]) == 2
    path = f"/api/rooms/{host['code']}/missed.apkg"
    assert client.get(path, headers={"X-Player-Token": guest["token"]}).content[:2] == b"PK"
    assert client.get(path, headers={"X-Player-Token": "wrong"}).status_code == 403


def test_wrong_token_cannot_connect(client):
    code = create(client).json()["code"]
    with client.websocket_connect(f"/ws/{code}") as socket:
        socket.send_json({"token": "ğuess"})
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
        assert create(client, {"passcode": "wrong"}).status_code == 403
        assert time.monotonic() - started >= 1
        assert create(client, {"passcode": "şifre"}).status_code == 200


def test_security_headers(client):
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]
