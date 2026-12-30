"""Builds the live demo for GitHub Pages: the page of the app, prepared questions and no server.

    python demo/build.py          # writes to _site
    python -m http.server -d _site

The page is app/static, so the demo cannot look different from the app. The questions pass the same
checks as those of the AI: the Question model, and the check that every quote is on its page.
"""

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.grounding import is_grounded  # noqa: E402
from app.models import Page, Question  # noqa: E402
from app.timing import time_limit  # noqa: E402

URL = "https://hasoberk.github.io/slide-showdown/"
DESCRIPTION = "Turn past exams and lecture slides into a live multiplayer quiz. Play a sample quiz in your browser."
HEAD = f"""<meta http-equiv="Content-Security-Policy" content="default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'">
<meta property="og:title" content="Slide Showdown">
<meta property="og:description" content="{DESCRIPTION}">
<meta property="og:type" content="website">
<meta property="og:url" content="{URL}">
<meta property="og:image" content="{URL}preview.png">
<meta name="twitter:card" content="summary_large_image">
"""


def load_questions() -> list[Question]:
    quiz = json.loads((ROOT / "demo" / "quiz.json").read_text(encoding="utf-8"))
    pages = [Page(**page) for page in quiz["pages"]]
    questions = [Question(**question) for question in quiz["questions"]]
    for question in questions:
        if not is_grounded(question, pages):
            raise ValueError(f"This quote is not on its page: {question.source_quote}")
        question.time_limit = time_limit(question.kind, question.estimated_seconds, 1)
    return questions


def replaced(text: str, old: str, new: str) -> str:
    """Fails instead of publishing a broken page when index.html has changed."""
    if old not in text:
        raise ValueError(f"index.html no longer contains {old}")
    return text.replace(old, new)


def build(target: Path) -> None:
    questions = [question.model_dump() for question in load_questions()]
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(ROOT / "app" / "static", target / "static", ignore=shutil.ignore_patterns("index.html"))
    (target / "demo").mkdir()
    for script in ("server.js", "rules.js"):
        shutil.copy(ROOT / "demo" / script, target / "demo")
    (target / "demo" / "quiz.json").write_text(json.dumps(questions), encoding="utf-8")
    shutil.copy(ROOT / "docs" / "images" / "preview.png", target)

    page = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    # The page is not at the root of its address, so all paths have to be relative.
    page = replaced(page, '"/static/', '"static/')
    page = replaced(page, 'href="/"', 'href="./"')
    page = replaced(page, "<title>", HEAD + "<title>")
    # Module scripts run in order, so the server is there before the page asks for it.
    app = '<script type="module" src="static/app.js">'
    page = replaced(page, app, f'<script type="module" src="demo/server.js"></script>\n{app}')
    (target / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    build(ROOT / "_site")
    print("Built _site")
