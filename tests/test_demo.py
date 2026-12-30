"""The live demo on GitHub Pages. It has no server, so its rules are written again in JavaScript."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import make

from app import scoring
from app.models import KINDS

DEMO = Path(__file__).parent.parent / "demo"
sys.path.insert(0, str(DEMO))

import build  # noqa: E402


def test_the_quiz_has_every_type_and_passes_the_checks_of_the_app():
    questions = build.load_questions()
    assert sorted(q.kind for q in questions) == sorted(KINDS)
    assert all(q.basis == "document" and q.time_limit for q in questions)


def test_a_made_up_quote_stops_the_build(monkeypatch):
    monkeypatch.setattr(build, "is_grounded", lambda question, pages: False)
    with pytest.raises(ValueError, match="not on its page"):
        build.load_questions()


def test_the_page_works_below_the_root_of_the_address(tmp_path):
    build.build(tmp_path / "site")
    page = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert '"/' not in page
    assert page.index("demo/server.js") < page.index("static/app.js")
    for path in ("static/app.js", "static/style.css", "demo/server.js", "demo/rules.js", "demo/quiz.json", "preview.png"):
        assert (tmp_path / "site" / path).is_file()


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_the_demo_gives_the_same_points_as_the_server():
    half_unit = make("number", number=12.5, tolerance=0.5, unit="mW")
    word = make("short", accepted=["Last-In", "naïve", "C++", ";"])
    cases = [
        *[(make("single"), picked, "") for picked in ([0], [1], [])],
        *[(make("truefalse"), picked, "") for picked in ([0], [1])],
        *[(make("multiple"), picked, "") for picked in ([0], [0, 1], [0, 2], [2, 3], [0, 1, 2], [0, 1, 2, 3])],
        *[(make("matching"), picked, "") for picked in ([0, 1, 2], [0, 2, 1], [-1, 1, 3], [3, 2, 1])],
        *[(make("ordering"), picked, "") for picked in ([0, 1, 2, 3], [1, 0, 2, 3], [3, 2, 1, 0], [1, 2, 3, 0])],
        *[(word, [], text) for text in ("the last in", "LAST–IN.", "naive", "c++", "c", ";", "an", "")],
        *[(half_unit, [], text) for text in ("12.5", "12,5 mW", "12.5 MW", "13", "13.1", "25/2", "1/0", "1.25x10^1", "2 5/2", "x")],
        *[(make("number", number=1234), [], text) for text in ("1,234", "1.234", "1 234", "1.234,0", "1,23,4", "1.234e3", "−1234", "$1234")],
        *[(make("number", number=1000), [], text) for text in ("10^3", "1e3", "1·10^3", "-10^3", "1.000", "1.000.000")],
    ]
    expected = []
    for question, picked, text in cases:
        correctness = scoring.grade(question, picked, text)
        expected.append([pytest.approx(correctness), scoring.points(question, correctness, 25)])
    rules = (DEMO / "rules.js").read_text(encoding="utf-8")
    given = json.dumps([[question.model_dump(), picked, text] for question, picked, text in cases])
    script = f"""{rules}
console.log(JSON.stringify({given}.map(([question, picked, text]) => {{
  const correctness = grade(question, picked, text);
  return [correctness, points(question, correctness, 25)];
}})));"""
    result = subprocess.run(["node", "--input-type=module"], input=script, capture_output=True, encoding="utf-8", timeout=30)
    assert not result.stderr
    for (question, picked, text), wanted, got in zip(cases, expected, json.loads(result.stdout), strict=True):
        assert got == wanted, (question.kind, picked, text)


# Runs demo/server.js in Node. Every tab is a new copy of the module, all with the same storage.
TABS = """
import { readFileSync } from "node:fs";
delete Response.json; // Safari before 17
const stored = new Map();
globalThis.localStorage = {
  getItem: (key) => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, value), removeItem: (key) => stored.delete(key),
};
const wait = (time) => new Promise((done) => setTimeout(done, time));
let tabs = 0;
async function openTab() {
  const listeners = [];
  globalThis.window = {
    fetch: async (url) => new Response(readFileSync(url)),
    addEventListener: (type, listener) => type === "storage" && listeners.push(listener),
  };
  await import(`SERVER?tab=${tabs++}`);
  const { fetch, WebSocket } = window;
  return {
    post: async (path, body) => (await fetch(path, { method: "POST", body: JSON.stringify(body) })).json(),
    get: async (path) => (await fetch(path)).json(),
    storageChanged: () => listeners.forEach((listener) => listener({ key: "demo-rooms" })),
    async join({ code, token }) {
      const player = new WebSocket(`ws://demo/ws/${code}`);
      const seen = { closed: 0, last: null, send: (message) => player.send(JSON.stringify(message)) };
      player.onopen = () => seen.send({ token });
      player.onmessage = ({ data }) => { seen.last = JSON.parse(data); };
      player.onclose = ({ code }) => { seen.closed = code; };
      await wait(20);
      return seen;
    },
  };
}
"""


def run_tabs(tmp_path, script: str):
    build.build(tmp_path / "site")
    (tmp_path / "site" / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    server = (tmp_path / "site" / "demo" / "server.js").as_uri()
    result = subprocess.run(["node", "--input-type=module"], input=TABS.replace("SERVER", server) + script,
                            capture_output=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_the_demo_answers_without_response_json(tmp_path):
    config = run_tabs(tmp_path, 'const tab = await openTab(); console.log(JSON.stringify(await tab.get("/api/config")));')
    assert config["sample"] is True


def test_the_demo_has_no_lookbehind():
    """Safari before 16.4 does not load a script with one."""
    for script in ("server.js", "rules.js"):
        text = (DEMO / script).read_text(encoding="utf-8")
        assert "(?<=" not in text and "(?<!" not in text, script


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_an_older_demo_game_can_go_on_after_a_new_one(tmp_path):
    older = run_tabs(tmp_path, """
const tab = await openTab();
const first = await tab.post("/api/rooms");
(await tab.join(first)).send({ type: "answer", index: 0, picked: [0], text: "1" });
await tab.post("/api/rooms");
const { closed, last } = await (await openTab()).join(first);
console.log(JSON.stringify({ closed, same: last?.code === first.code, state: last?.state }));
process.exit();""")
    assert older == {"closed": 0, "same": True, "state": "reveal"}


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
@pytest.mark.parametrize("told", [True, False], ids=["storage event", "only its own timer"])
def test_a_forgotten_tab_does_not_undo_a_demo_game(tmp_path, told):
    questions = [make("single", time_limit=limit).model_dump() for limit in (0, 60)]
    forgotten, after = run_tabs(tmp_path, f"""
const [one, two] = [await openTab(), await openTab()];
const room = await one.post("/api/replays", {{ questions: {json.dumps(questions)} }});
const old = await one.join(room);
old.send({{ type: "next", index: -1 }}); // ends after one second, the grace
const current = await two.join(room);
current.send({{ type: "answer", index: 0, picked: [0], text: "" }});
current.send({{ type: "next", index: 0 }});
if ({json.dumps(told)}) one.storageChanged();
else await wait(1200);
await wait(20);
const forgotten = old.last;
const after = (await (await openTab()).join(room)).last;
console.log(JSON.stringify([forgotten, after]));
process.exit();""")
    assert (forgotten["index"], forgotten["state"]) == (1, "question")
    assert (after["index"], after["state"]) == (1, "question")
