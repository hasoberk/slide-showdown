import asyncio
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.websockets import WebSocketDisconnect

from .anki import build_deck
from .brain import Brain, LLMBrain, solved
from .config import Settings, load_settings
from .demo import DemoBrain
from .llm import LLMClient
from .models import KINDS, Kind, Question
from .pdf import PdfError, read_pages
from .rooms import ROOM_GONE, GameError, Player, Room, Rooms
from .timing import TimingStore

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
MAX_FILES = 30
MAX_UPLOAD = 200 * 1024 * 1024
MAX_JOIN = 4 * 1024  # a request to join holds only a name
MAX_REPLAY = 1024 * 1024  # 20 long questions
MAX_MESSAGE = 20_000
# What a study card shows. The page builds the cards from this.
CARD_FIELDS = {"kind", "prompt", "options", "items", "correct", "model_answer", "explanation", "basis",
               "source_file", "source_page"}
# A phone that locks or changes network is usually back within seconds.
RECONNECT_GRACE = 5

SECURITY_HEADERS = {
    # style-src needs 'unsafe-inline' because KaTeX positions formulas with inline styles.
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
# The browser may keep a copy, but asks each time whether it is still current. Without this it
# guesses, and can run the old page against a new server for hours after an update.
CACHE_HEADERS = {"Cache-Control": "no-cache"}


class JoinRequest(BaseModel):
    name: str


class ReplayRequest(BaseModel):
    """A test that the browser kept. It can hold anything, so every question is checked again."""

    name: str
    questions: list[Question] = Field(min_length=1, max_length=20)


def create_app(settings: Settings | None = None, brain: Brain | None = None) -> FastAPI:
    settings = settings or load_settings()
    # Uvicorn only sets up its own log lines. Without this, the app's timings would be lost.
    logging.basicConfig(format="%(levelname)s:     %(message)s")
    logging.getLogger("app").setLevel(logging.INFO)
    brain = brain or (DemoBrain() if settings.provider == "demo" else LLMBrain(LLMClient(settings)))
    rooms = Rooms(brain, TimingStore(settings.database_path))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async def sweep():
            # Without this, the last rooms of the day would stay in memory all night.
            while True:
                await asyncio.sleep(600)
                rooms.remove_old()

        sweeper = asyncio.create_task(sweep())
        yield
        sweeper.cancel()
        for room in rooms.rooms.values():
            room.close()
        await brain.close()

    app = FastAPI(title="Slide Showdown", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.rooms = rooms

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method == "POST":
            # Checked before the body is read, otherwise a huge upload fills the disk or the memory
            # first. Everything that is not a join or a replay counts as creating a room, so an odd
            # path cannot slip past the passcode.
            joining = request.scope["path"].startswith("/api/rooms/")
            replaying = request.scope["path"] == "/api/replays"
            length = request.headers.get("content-length", "")
            if not length.isdigit():
                return JSONResponse({"detail": "Content-Length is required."}, 411)
            if (joining and int(length) > MAX_JOIN) or (replaying and int(length) > MAX_REPLAY):
                return JSONResponse({"detail": "This request is too large."}, 413)
            if int(length) > MAX_UPLOAD:
                return JSONResponse({"detail": f"The files are larger than {MAX_UPLOAD // 1024**2} MB together."}, 413)
            # Percent-encoded by the page, because headers cannot hold every letter.
            passcode = unquote(request.headers.get("x-host-passcode", ""))
            if not joining and not replaying and settings.host_passcode and not secrets.compare_digest(
                passcode.encode(), settings.host_passcode.encode()
            ):
                await asyncio.sleep(1)  # slows down guessing
                return JSONResponse({"detail": "The host passcode is wrong."}, 403)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS | CACHE_HEADERS)
        return response

    @app.exception_handler(GameError)
    async def game_error(_: Request, error: GameError):
        return JSONResponse({"detail": str(error)}, 400)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, error: RequestValidationError):
        # The default reply repeats the input, and a broken character in it cannot be sent back.
        return JSONResponse({"detail": "Please check the form."}, 422)

    def find_room(code: str) -> Room:
        room = rooms.get(code)
        if not room:
            raise HTTPException(404, "There is no room with this code.")
        return room

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/config")
    async def config():
        return {"needs_passcode": bool(settings.host_passcode), "demo": settings.provider == "demo"}

    @app.post("/api/rooms")
    async def create_room(
        name: Annotated[str, Form()],
        mode: Annotated[Literal["race", "solo"], Form()] = "race",
        count: Annotated[int, Form(ge=3, le=20)] = 8,
        language: Annotated[Literal["pdf", "en"], Form()] = "pdf",
        kinds: Annotated[list[Kind], Form()] = list(KINDS),
        exams: Annotated[list[UploadFile] | None, File()] = None,
        notes: Annotated[list[UploadFile] | None, File()] = None,
    ):
        files = [(f, True) for f in exams or []] + [(f, False) for f in notes or []]
        if not files:
            raise HTTPException(400, "Add at least one PDF.")
        if len(files) > MAX_FILES:
            raise HTTPException(400, f"Add at most {MAX_FILES} PDFs.")
        pages, warnings, names = [], [], set()
        started = time.monotonic()
        for number, (file, is_exam) in enumerate(files, start=1):
            filename = (file.filename or "file.pdf")[-80:]
            if filename in names:  # sources are looked up by name, so names must differ
                filename = f"{number}-{filename}"
            names.add(filename)
            try:
                # Parsing is slow and would freeze every running game on this thread.
                pages += await asyncio.to_thread(read_pages, filename, await file.read(), is_exam)
            except PdfError as error:
                warnings.append(str(error))
        if not pages:
            raise HTTPException(400, " ".join(warnings[:3]))
        log.info("Read %d pages from %d PDFs in %.1f s", len(pages), len(files), time.monotonic() - started)
        room = rooms.create(mode)
        room.warnings = warnings
        try:
            player = room.add_player(name, is_host=True)
        except GameError:
            del rooms.rooms[room.code]
            raise
        room.spawn(room.prepare(pages, count, language, set(kinds)))
        return {"code": room.code, "token": player.token}

    @app.post("/api/rooms/{code}/players")
    async def join_room(code: str, body: JoinRequest):
        room = find_room(code)
        player = room.add_player(body.name)
        await room.broadcast()
        return {"code": room.code, "token": player.token}

    @app.post("/api/replays")
    async def replay_test(body: ReplayRequest):
        room = rooms.create_replay(body.questions)
        try:
            player = room.add_player(body.name, is_host=True)
        except GameError:
            del rooms.rooms[room.code]
            raise
        return {"code": room.code, "token": player.token}

    def find_finished(code: str, token: str) -> tuple[Room, Player]:
        room = find_room(code)
        player = room.by_token(token)
        if not player:
            raise HTTPException(403, "You are not in this room.")
        if room.state != "finished":
            raise HTTPException(409, "The game is not over yet.")
        return room, player

    @app.get("/api/rooms/{code}/test.json")
    async def whole_test(code: str, x_player_token: Annotated[str, Header()]):
        """What the browser keeps, so that the player can solve the test again later."""
        room, player = find_finished(code, x_player_token)
        return {
            "questions": [solved(q).model_dump() for q in room.questions],
            "missed": room.missed_indexes(player),
        }

    @app.get("/api/rooms/{code}/missed.json")
    async def missed_questions(code: str, x_player_token: Annotated[str, Header()]):
        room, player = find_finished(code, x_player_token)
        return [q.model_dump(include=CARD_FIELDS) for q in room.missed(player)]

    @app.get("/api/rooms/{code}/missed.apkg")
    async def missed_cards(code: str, x_player_token: Annotated[str, Header()]):
        room, player = find_finished(code, x_player_token)
        deck = await asyncio.to_thread(build_deck, f"Slide Showdown {room.code}", room.missed(player))
        return Response(
            deck, media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="slide-showdown-{room.code}.apkg"'},
        )

    @app.websocket("/ws/{code}")
    async def play(socket: WebSocket, code: str):
        await socket.accept()
        room = rooms.get(code)
        player = None
        try:
            # The token comes as the first message, because URLs end up in server logs.
            hello = await asyncio.wait_for(socket.receive_text(), 10)
            if room:
                player = room.by_token(str(parse(hello).get("token", "")))
            if not room or not player:
                await socket.close(ROOM_GONE)
                return
            player.sockets.add(socket)
            await room.broadcast()
            while True:
                message = parse(await socket.receive_text())
                try:
                    await handle(room, player, message)
                except GameError as error:
                    await socket.send_json({"type": "error", "message": str(error)})
        except (WebSocketDisconnect, TimeoutError, RuntimeError):
            pass
        finally:
            if room and player:
                player.sockets.discard(socket)
                await room.broadcast()
                await asyncio.sleep(RECONNECT_GRACE)
                await room.close_if_complete()

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def parse(text: str) -> dict:
    if len(text) > MAX_MESSAGE:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def handle(room: Room, player: Player, message: dict) -> None:
    match message.get("type"):
        case "next":
            await room.next(player, message.get("index"))
        case "answer":
            await room.answer(player, message.get("index"), message.get("picked"), message.get("text"))
        case "appeal":
            await room.appeal(player)
        case "vote":
            await room.vote(player, str(message.get("player")), message.get("agree") is True)
