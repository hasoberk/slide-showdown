"""The game itself: rooms, players and the question → grading → reveal loop.

Everything here runs on one asyncio event loop. State only changes between awaits, so
there are no locks, but every await is a moment when another player's message can come in.
"""

import asyncio
import logging
import secrets
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from . import scoring
from .answers import read_number
from .brain import Brain, shuffled
from .llm import LLMError
from .models import KINDS, ONE_OPTION, TYPED, Grade, Kind, Page, Question, printable
from .timing import TimingStore, time_limit

log = logging.getLogger(__name__)

CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # without I, L, O, 0 and 1
MAX_PLAYERS = 12
MAX_ROOMS = 100
MAX_REPLAYS = 100  # counted on their own, because starting one needs no passcode
ROOM_LIFETIME = 3 * 60 * 60  # after the last activity
ROOM_GONE = 4004  # tells the page to forget the room
# Answers sent in the last moment still have to travel to the server.
NETWORK_GRACE = 1.0
MAX_ANSWER_CHARS = 3000
MAX_SHORT_CHARS = 100
NOT_MATCHED = -1  # an item that the player left open
APPEALABLE = ("open", "short")  # a right answer can be worded in a way that nobody expected
# For all attempts together. Everybody waits for the slowest grade, and an appeal can replace it.
GRADING_LIMIT = 45

State = Literal["preparing", "failed", "lobby", "question", "grading", "reveal", "finished"]


class GameError(Exception):
    """Has a message that is safe to show to the player."""


def valid_pick(question: Question, picked: Any) -> list[int]:
    """What the player chose, or nothing if it does not fit the question."""
    lowest = NOT_MATCHED if question.kind == "matching" else 0
    if not isinstance(picked, list) or not all(
        type(i) is int and lowest <= i < len(question.options) for i in picked
    ):
        return []
    if question.kind == "matching":
        complete = len(picked) == len(question.items) and set(picked) != {NOT_MATCHED}
        return picked if complete else []
    if question.kind == "ordering":
        return picked if sorted(picked) == sorted(question.correct) else []
    picked = sorted(set(picked))
    return picked[:1] if question.kind in ONE_OPTION else picked


class Socket(Protocol):
    async def send_json(self, data: Any) -> None: ...

    async def close(self, code: int) -> None: ...


@dataclass
class Answer:
    picked: list[int]
    text: str
    elapsed: float
    correctness: float | None = None
    points: int = 0
    feedback: str = ""
    missing: list[str] = field(default_factory=list)
    appealed: bool = False
    accepted: bool = False
    votes: dict[str, bool] = field(default_factory=dict)


@dataclass
class Player:
    name: str
    is_host: bool
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    sockets: set[Socket] = field(default_factory=set)
    answers: dict[int, Answer] = field(default_factory=dict)

    @property
    def score(self) -> int:
        return sum(answer.points for answer in self.answers.values())

    @property
    def right_time(self) -> float:
        """Time spent on fully correct answers. Decides ties."""
        return sum(a.elapsed for a in self.answers.values() if a.correctness == 1)

    @property
    def right_count(self) -> int:
        return sum(a.correctness == 1 for a in self.answers.values())


class Room:
    def __init__(self, code: str, mode: Literal["race", "solo"], brain: Brain, timings: TimingStore,
                 replay: bool = False):
        self.code = code
        self.replay = replay  # the player has seen these questions before
        self.mode = mode
        self.brain = brain
        self.timings = timings
        self.state: State = "preparing"
        self.error = ""
        self.warnings: list[str] = []
        self.active_at = time.monotonic()
        self.players: dict[str, Player] = {}
        self.questions: list[Question] = []
        self.index = -1
        self.started_at = 0.0
        self.tasks: set[asyncio.Task] = set()
        self.timer: asyncio.Task | None = None

    # --- setup -----------------------------------------------------------------

    def spawn(self, coroutine) -> asyncio.Task:
        # asyncio keeps only weak references, so an unstored task can vanish half way.
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error("Room task failed", exc_info=task.exception())

    async def prepare(
        self, pages: list[Page], count: int, language: str, kinds: Collection[Kind] = KINDS
    ) -> None:
        try:
            questions = await self.brain.write_questions(pages, count, language, kinds)
            self.set_questions(questions)
            if len(questions) < count:
                self.warnings.append(
                    f"Only {len(questions)} of {count} questions were good enough. "
                    "More PDFs or more question types can help."
                )
            self.state = "lobby"
        except LLMError as error:
            self.state, self.error = "failed", str(error)
        except Exception:
            log.exception("Writing questions failed")
            self.state, self.error = "failed", "Something went wrong while writing the questions."
        await self.broadcast()

    def set_questions(self, questions: list[Question]) -> None:
        factors = {kind: self.timings.factor(kind) for kind in {q.kind for q in questions}}
        for question in questions:
            question.time_limit = time_limit(
                question.kind, question.estimated_seconds, factors[question.kind]
            )
        self.questions = questions

    def add_player(self, name: str, is_host: bool = False) -> Player:
        name = " ".join(name.split())
        if not 1 <= len(name) <= 20:
            raise GameError("Use a name between 1 and 20 characters.")
        if name != printable(name):
            raise GameError("This name has a character that cannot be shown.")
        if not is_host:
            if self.mode == "solo":
                raise GameError("This is a solo room.")
            if self.state not in ("preparing", "lobby"):
                raise GameError("This game has already started.")
            if len(self.players) >= MAX_PLAYERS:
                raise GameError("This room is full.")
        if any(p.name.casefold() == name.casefold() for p in self.players.values()):
            raise GameError("Somebody in this room already uses that name.")
        player = Player(name, is_host)
        self.players[player.id] = player
        return player

    def by_token(self, token: str) -> Player | None:
        return next(
            (p for p in self.players.values() if secrets.compare_digest(p.token.encode(), token.encode())),
            None,
        )

    # --- game loop -------------------------------------------------------------

    @property
    def question(self) -> Question:
        return self.questions[self.index]

    def online(self) -> list[Player]:
        return [p for p in self.players.values() if p.sockets]

    def can_control(self, player: Player) -> bool:
        # If the host's phone dies, the others must be able to go on.
        return player.is_host or not any(p.is_host for p in self.online())

    async def next(self, player: Player, seen_index: int) -> None:
        if not self.can_control(player):
            raise GameError("Only the host can do that.")
        # A double tap sends "next" twice. The second one still names the old question.
        if self.state not in ("lobby", "reveal") or seen_index != self.index:
            return
        if self.index + 1 == len(self.questions):
            self.state = "finished"
        else:
            self.index += 1
            self.state = "question"
            self.started_at = time.monotonic()
            self.timer = self.spawn(self._time_out(self.index))
        await self.broadcast()

    async def _time_out(self, index: int) -> None:
        await asyncio.sleep(self.question.time_limit + NETWORK_GRACE)
        if self.state == "question" and self.index == index:
            await self._close_question()

    async def answer(self, player: Player, index: int, picked: Any, text: Any) -> None:
        if self.state != "question" or index != self.index or index in player.answers:
            return
        question = self.question
        elapsed = min(time.monotonic() - self.started_at, question.time_limit)
        if question.kind in TYPED:
            longest = MAX_ANSWER_CHARS if question.kind == "open" else MAX_SHORT_CHARS
            text = text.strip()[:longest] if isinstance(text, str) else ""
            picked = []
        else:
            text = ""
            picked = valid_pick(question, picked)
        if text != printable(text):
            # Stored, it would make every later message to the whole room fail.
            raise GameError("Your answer has a character that cannot be shown.")
        if not picked and not text:
            raise GameError("Your answer is empty.")
        if question.kind == "number" and not read_number(text, question.unit):
            unit = f" in {question.unit}" if question.unit else ""
            raise GameError(f"Write one number{unit}, for example 12.5 or 3/4.")
        player.answers[index] = Answer(picked, text, elapsed)
        await self.close_if_complete()

    async def close_if_complete(self) -> None:
        if self.state != "question":
            return
        online = self.online()
        if online and all(self.index in p.answers for p in online):
            await self._close_question()
        else:
            await self.broadcast()

    async def _close_question(self) -> None:
        self.state = "grading"
        if self.timer and self.timer is not asyncio.current_task():
            self.timer.cancel()
        # A task of its own: grading takes seconds and must not block a player's socket.
        self.spawn(self._grade())

    async def _grade(self) -> None:
        await self.broadcast()
        index, question = self.index, self.question
        given = [(p, p.answers[index]) for p in self.players.values() if index in p.answers]
        grades = await asyncio.gather(*(self._grade_one(question, answer) for _, answer in given))
        for (_, answer), grade in zip(given, grades):
            answer.correctness, answer.feedback = grade.correctness, grade.feedback
            answer.missing = grade.missing
            answer.points = scoring.points(question, grade.correctness or 0, answer.elapsed)
        self._record_times(index)
        self.state = "reveal"
        await self.broadcast()

    async def _grade_one(self, question: Question, answer: Answer) -> Grade:
        if question.kind != "open":
            return Grade(correctness=scoring.grade(question, answer.picked, answer.text))
        if self.replay:  # anybody can start one, so it must not cost API credit
            return Grade(correctness=None, feedback="Compare your answer with the right one. Did you have it?")
        try:
            async with asyncio.timeout(GRADING_LIMIT):
                return await self.brain.grade_open(question, answer.text)
        except Exception:
            log.exception("Grading failed")
            return Grade(correctness=None, feedback="Could not be graded. You can appeal.")

    def _record_times(self, index: int) -> None:
        if self.replay:  # known questions are answered faster
            return
        question = self.questions[index]
        rows = []
        for player in self.online():
            answer = player.answers.get(index)
            seconds = answer.elapsed if answer else question.time_limit
            rows.append((question.kind, question.estimated_seconds, seconds, answer is None))
        try:
            self.timings.record(rows)
        except Exception:  # statistics must never stop a game
            log.exception("Could not store timings")

    # --- appeals ---------------------------------------------------------------

    async def appeal(self, player: Player) -> None:
        answer = player.answers.get(self.index)
        if self.state != "reveal" or not answer or answer.appealed:
            return
        if self.question.kind not in APPEALABLE or answer.correctness == 1:
            return
        answer.appealed = True
        if self.mode == "solo":
            self._accept(answer)
        await self.broadcast()

    async def vote(self, voter: Player, player_id: str, agree: bool) -> None:
        player = self.players.get(player_id)
        answer = player.answers.get(self.index) if player else None
        if self.state != "reveal" or not answer or not answer.appealed or answer.accepted:
            return
        if voter is player:
            return
        answer.votes[voter.id] = agree
        judges = [p for p in self.online() if p is not player]
        if sum(answer.votes.values()) * 2 > len(judges):
            self._accept(answer)
        await self.broadcast()

    def _accept(self, answer: Answer) -> None:
        answer.accepted = True
        answer.correctness = 1
        answer.points = scoring.points(self.question, 1, answer.elapsed)

    # --- what players see --------------------------------------------------------

    def ranking(self) -> list[Player]:
        # Same score: more fully correct answers win, then the faster ones.
        return sorted(
            self.players.values(), key=lambda p: (-p.score, -p.right_count, p.right_time)
        )

    def missed_indexes(self, player: Player) -> list[int]:
        return [
            index for index in range(len(self.questions))
            if index not in player.answers or player.answers[index].correctness != 1
        ]

    def missed(self, player: Player) -> list[Question]:
        return [self.questions[index] for index in self.missed_indexes(player)]

    def view(self, player: Player) -> dict:
        """The room as one player may see it. Answers stay hidden until the reveal."""
        view = {
            "type": "state",
            "state": self.state,
            "code": self.code,
            "mode": self.mode,
            "replay": self.replay,
            "error": self.error,
            "warnings": self.warnings if player.is_host else [],
            "index": self.index,
            "total": len(self.questions),
            "you": {"id": player.id, "is_host": player.is_host, "can_control": self.can_control(player)},
            "players": [
                {
                    "id": p.id,
                    "name": p.name,
                    "score": p.score,
                    "right": p.right_count,
                    "right_time": round(p.right_time, 1),
                    "online": bool(p.sockets),
                    "is_host": p.is_host,
                    "answered": self.index in p.answers,
                }
                for p in self.ranking()
            ],
        }
        if self.state in ("question", "grading", "reveal"):
            q = self.question
            mine = player.answers.get(self.index)
            view["question"] = {
                "kind": q.kind, "prompt": q.prompt, "options": q.options, "items": q.items,
                "unit": q.unit, "time_limit": q.time_limit,
                "seconds_left": max(0.0, q.time_limit - (time.monotonic() - self.started_at)),
            }
            view["mine"] = {"picked": mine.picked, "text": mine.text} if mine else None
        if self.state == "reveal":
            view["reveal"] = self._reveal(player)
        if self.state == "finished":
            view["missed"] = len(self.missed(player))
        return view

    def _reveal(self, viewer: Player) -> dict:
        q = self.question
        return {
            "correct": q.correct,
            "model_answer": q.model_answer,
            "explanation": q.explanation,
            "option_notes": q.option_notes,
            "rubric": q.rubric,
            "accepted": q.accepted,
            "number": q.number,
            "tolerance": q.tolerance,
            "basis": q.basis,
            "source": {"file": q.source_file, "page": q.source_page, "quote": q.source_quote[:300]},
            "results": [
                {
                    "id": p.id, "name": p.name, "text": a.text, "correctness": a.correctness,
                    "points": a.points, "elapsed": round(a.elapsed, 1), "feedback": a.feedback,
                    "missing": [] if a.accepted else a.missing,
                    "appealed": a.appealed, "accepted": a.accepted,
                    "my_vote": a.votes.get(viewer.id),
                }
                for p in self.ranking() if (a := p.answers.get(self.index))
            ],
        }

    async def broadcast(self) -> None:
        # Everything that happens in a room ends in a broadcast, so this is the last activity.
        self.active_at = time.monotonic()
        targets = [(s, self.view(p)) for p in self.players.values() for s in list(p.sockets)]
        results = await asyncio.gather(*(s.send_json(view) for s, view in targets), return_exceptions=True)
        for error in results:
            # A dead connection is cleaned up by its own handler. These two mean that the message
            # itself is broken, and then nobody in the room gets any updates.
            if isinstance(error, (TypeError, ValueError)):
                log.error("Room %s could not be sent", self.code, exc_info=error)

    def close(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        for player in self.players.values():
            for socket in list(player.sockets):
                self.spawn(self._hang_up(socket))

    @staticmethod
    async def _hang_up(socket: Socket) -> None:
        try:
            await socket.close(ROOM_GONE)
        except Exception:  # the connection is already gone
            pass


class Rooms:
    def __init__(self, brain: Brain, timings: TimingStore) -> None:
        self.brain = brain
        self.timings = timings
        self.rooms: dict[str, Room] = {}

    def create(self, mode: Literal["race", "solo"]) -> Room:
        self.remove_old()
        if sum(not room.replay for room in self.rooms.values()) >= MAX_ROOMS:
            raise GameError("The server is full. Try again later.")
        return self._add(mode)

    def create_replay(self, questions: list[Question]) -> Room:
        """A solo room with questions from an earlier test, ready to start."""
        self.remove_old()
        replays = [room for room in self.rooms.values() if room.replay]
        if len(replays) >= MAX_REPLAYS:
            # Finished or left ones make room for new ones. A test that somebody is solving stays.
            left = [room for room in replays if not room.online()]
            if not left:
                raise GameError("The server is full. Try again later.")
            oldest = min(left, key=lambda room: room.active_at)
            oldest.close()
            del self.rooms[oldest.code]
        room = self._add("solo", replay=True)
        room.set_questions([shuffled(question) for question in questions])
        room.state = "lobby"
        return room

    def _add(self, mode: Literal["race", "solo"], replay: bool = False) -> Room:
        while (code := "".join(secrets.choice(CODE_LETTERS) for _ in range(6))) in self.rooms:
            pass
        self.rooms[code] = Room(code, mode, self.brain, self.timings, replay)
        return self.rooms[code]

    def get(self, code: str) -> Room | None:
        self.remove_old()
        return self.rooms.get(code.upper())

    def remove_old(self) -> None:
        now = time.monotonic()
        for code, room in list(self.rooms.items()):
            if now - room.active_at > ROOM_LIFETIME:
                room.close()
                del self.rooms[code]
