import asyncio

import pytest
from conftest import make

from app.brain import shuffled, solved
from app.demo import DemoBrain
from app.models import Grade, Question
from app.rooms import ROOM_GONE, ROOM_LIFETIME, GameError, Rooms
from app.timing import TimingStore


class Socket:
    def __init__(self):
        self.messages = []
        self.closed = None

    async def send_json(self, data):
        self.messages.append(data)

    async def close(self, code):
        self.closed = code


class Brain(DemoBrain):
    def __init__(self, questions, grade=Grade(correctness=0.5)):
        self.questions, self.grade = questions, grade

    async def write_questions(self, pages, count, language, kinds):
        return self.questions

    async def grade_open(self, question, answer):
        if isinstance(self.grade, Exception):
            raise self.grade
        return self.grade


async def start(tmp_path, questions, names=("Ada", "Bob"), mode="race", **brain):
    rooms = Rooms(Brain(questions, **brain), TimingStore(str(tmp_path / "t.db")))
    room = rooms.create(mode)
    players = [room.add_player(name, is_host=i == 0) for i, name in enumerate(names)]
    for player in players:
        player.sockets.add(Socket())
    await room.prepare([], 1, "")
    await room.next(players[0], -1)
    return room, players


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


def last(player):
    return next(iter(player.sockets)).messages[-1]


def test_answers_stay_secret_until_everybody_answered(tmp_path):
    async def run():
        room, (ada, bob) = await start(tmp_path, [make()])
        await room.answer(ada, 0, [0], None)
        view = last(bob)
        assert view["state"] == "question" and "reveal" not in view and "correct" not in str(view)
        assert next(p for p in view["players"] if p["name"] == "Ada")["answered"]
        await room.answer(bob, 0, [1], None)
        await settle()
        assert last(bob)["reveal"]["correct"] == room.question.correct
        assert ada.score > 1000 and bob.score == 0
    asyncio.run(run())


def test_only_the_first_answer_counts(tmp_path):
    async def run():
        room, (ada, _) = await start(tmp_path, [make()])
        await room.answer(ada, 0, [1], None)
        await room.answer(ada, 0, [0], None)
        assert ada.answers[0].picked == [1]
    asyncio.run(run())


@pytest.mark.parametrize("picked", [None, "0", [9], [-1], [True], [[0]], []])
def test_nonsense_answers_are_refused(tmp_path, picked):
    async def run():
        room, (ada, _) = await start(tmp_path, [make()])
        with pytest.raises(GameError):
            await room.answer(ada, 0, picked, None)
        assert not ada.answers
    asyncio.run(run())


def test_broken_characters_are_refused(tmp_path):
    async def run():
        room, (ada, _) = await start(tmp_path, [make("open")])
        with pytest.raises(GameError, match="cannot be shown"):
            await room.answer(ada, 0, None, "last in \ud800")
        assert not ada.answers
        await room.answer(ada, 0, None, "last in 😀")  # a whole emoji is fine
        assert ada.answers
        room.state = "lobby"
        with pytest.raises(GameError, match="cannot be shown"):
            room.add_player("Cem\ud800")
        room.add_player("Cem 😀")
    asyncio.run(run())


def test_a_message_that_cannot_be_sent_is_logged(tmp_path, caplog):
    async def run():
        room, (ada, bob) = await start(tmp_path, [make()])

        async def fail(_):
            raise error
        next(iter(ada.sockets)).send_json = fail
        error = RuntimeError("closed")
        await room.broadcast()
        assert not caplog.records
        error = UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed")
        await room.broadcast()
        assert room.code in caplog.text and last(bob)["state"] == "question"
    asyncio.run(run())


def test_time_runs_out(tmp_path, monkeypatch):
    monkeypatch.setattr("app.rooms.NETWORK_GRACE", 0)
    monkeypatch.setattr("app.rooms.time_limit", lambda *_: 0.02)

    async def run():
        room, (ada, bob) = await start(tmp_path, [make()])
        await room.answer(ada, 0, [0], None)
        await asyncio.sleep(0.1)
        assert room.state == "reveal" and bob.score == 0
        assert room.missed(bob) == room.questions and not room.missed(ada)
    asyncio.run(run())


def test_double_tap_does_not_skip_a_question(tmp_path):
    async def run():
        room, (ada, bob) = await start(tmp_path, [make(), make(prompt="2"), make(prompt="3")])
        for player in (ada, bob):
            await room.answer(player, 0, [0], None)
        await settle()
        await room.next(ada, 0)
        await room.next(ada, 0)
        assert room.index == 1
        with pytest.raises(GameError):
            await room.next(bob, 1)
        ada.sockets.clear()
        await room.close_if_complete()
        await room.answer(bob, 1, [0], None)
        await settle()
        await room.next(bob, 1)  # the host is gone, so Bob may go on
        assert room.index == 2
    asyncio.run(run())


def test_appeal_needs_a_majority_of_the_others(tmp_path):
    async def run():
        room, (ada, bob, cem) = await start(tmp_path, [make("open")], ("Ada", "Bob", "Cem"))
        for player in (ada, bob, cem):
            await room.answer(player, 0, None, "last in")
        await settle()
        assert ada.score == 500
        await room.vote(bob, ada.id, True)
        assert not ada.answers[0].votes  # no appeal yet
        await room.appeal(ada)
        await room.vote(ada, ada.id, True)
        await room.vote(bob, ada.id, True)
        assert ada.score == 500
        await room.vote(cem, ada.id, True)
        assert ada.score == 1000 and bob.score == 500
    asyncio.run(run())


def test_failed_grading_does_not_stop_the_game(tmp_path):
    async def run():
        room, (ada,) = await start(
            tmp_path, [make("open")], ("Ada",), "solo", grade=RuntimeError("AI is down"))
        await room.answer(ada, 0, None, "last in, first out")
        await settle()
        assert room.state == "reveal" and ada.answers[0].correctness is None
        await room.appeal(ada)
        assert ada.score == 1000
    asyncio.run(run())


def test_slow_grading_does_not_stop_the_game(tmp_path, monkeypatch):
    monkeypatch.setattr("app.rooms.GRADING_LIMIT", 0.02, raising=False)

    async def run():
        room, (ada, bob) = await start(tmp_path, [make("open")])

        async def grade_open(_, text):
            if text == "slow":
                await asyncio.sleep(60)
            return Grade(correctness=1)
        room.brain.grade_open = grade_open
        await room.answer(ada, 0, None, "slow")
        await room.answer(bob, 0, None, "fast")
        await asyncio.sleep(0.2)
        assert room.state == "reveal" and bob.score == 1000
        assert ada.answers[0].correctness is None and "appeal" in ada.answers[0].feedback
        await room.appeal(ada)
        await room.vote(bob, ada.id, True)
        assert ada.score == 1000
    asyncio.run(run())


def test_equal_points_go_to_the_faster_player(tmp_path):
    async def run():
        room, (ada, bob) = await start(tmp_path, [make("open")], grade=Grade(correctness=1))
        await room.answer(ada, 0, None, "x")
        await room.answer(bob, 0, None, "x")
        await settle()
        ada.answers[0].elapsed, bob.answers[0].elapsed = 9, 4
        assert ada.score == bob.score and room.ranking() == [bob, ada]
    asyncio.run(run())


def test_only_unused_rooms_are_removed(tmp_path, monkeypatch):
    now = 1000.0
    monkeypatch.setattr("app.rooms.time.monotonic", lambda: now)

    async def run():
        nonlocal now
        rooms = Rooms(Brain([make(), make()]), TimingStore(str(tmp_path / "t.db")))
        room = rooms.create("race")
        ada = room.add_player("Ada", is_host=True)
        ada.sockets.add(Socket())
        await room.prepare([], 1, "")
        now += ROOM_LIFETIME - 1
        await room.next(ada, -1)
        now += ROOM_LIFETIME - 1  # old, but somebody played in the meantime
        assert rooms.get(room.code) is room
        await room.answer(ada, 0, [0], None)
        await settle()
        assert room.state == "reveal"
        now += ROOM_LIFETIME + 1
        assert rooms.get(room.code) is None
        await settle()
        assert next(iter(ada.sockets)).closed == ROOM_GONE
    asyncio.run(run())


def test_joining_rules(tmp_path):
    async def run():
        room, _ = await start(tmp_path, [make()])
        with pytest.raises(GameError, match="already started"):
            room.add_player("Late")
        room.state = "lobby"
        for name in ("ada", " ", "x" * 21):
            with pytest.raises(GameError):
                room.add_player(name)
    asyncio.run(run())


def test_a_solved_question_survives_shuffling_and_a_new_check():
    for kind in ("matching", "ordering"):
        for _ in range(20):
            question = make(kind)
            back = Question.model_validate(solved(shuffled(question)).model_dump())
            pairs = [back.options[i] for i in back.correct]
            assert pairs == [question.options[i] for i in question.correct]
            assert sorted(back.options) == sorted(question.options)


def test_a_replay_costs_nothing_and_does_not_change_the_time_limits(tmp_path):
    async def run():
        rooms = Rooms(Brain([], grade=AssertionError("asked the AI")), TimingStore(str(tmp_path / "t.db")))
        rooms.timings.record = lambda rows: pytest.fail("recorded a replay")
        room = rooms.create_replay([make("open", time_limit=1)])
        ada = room.add_player("Ada", is_host=True)
        ada.sockets.add(Socket())
        assert room.questions[0].time_limit > 1  # set by the server, not by the browser
        await room.next(ada, -1)
        await room.answer(ada, 0, None, "last in, first out")
        await settle()
        assert room.state == "reveal" and ada.answers[0].correctness is None
        await room.appeal(ada)  # "I was right"
        assert ada.answers[0].correctness == 1
    asyncio.run(run())


def test_replays_never_take_the_place_of_games(tmp_path, monkeypatch):
    monkeypatch.setattr("app.rooms.MAX_REPLAYS", 2)
    monkeypatch.setattr("app.rooms.MAX_ROOMS", 1)

    async def run():
        rooms = Rooms(Brain([]), TimingStore(str(tmp_path / "t.db")))
        busy, left = rooms.create_replay([make()]), rooms.create_replay([make()])
        busy.active_at -= 100
        busy.add_player("Ada", is_host=True).sockets.add(Socket())
        game = rooms.create("race")  # replays do not count
        newest = rooms.create_replay([make()])
        assert set(rooms.rooms) == {busy.code, game.code, newest.code} and left.code not in rooms.rooms
        newest.add_player("Bob", is_host=True).sockets.add(Socket())
        with pytest.raises(GameError, match="full"):
            rooms.create_replay([make()])
    asyncio.run(run())
