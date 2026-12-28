import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.models import Page, Question  # noqa: E402


@pytest.fixture
def pages():
    # Written for these tests, not taken from a real course.
    return [
        Page(file="notes.pdf", number=1, is_exam=False,
             text="A hash table stores pairs. Its average lookup time is constant, O(1)."),
        Page(file="exam.pdf", number=2, is_exam=True, text="Explain why a stack is called LIFO."),
    ]


def make(kind="single", **changes):
    data = {
        "kind": kind, "prompt": f"A {kind} question", "model_answer": "Because.",
        "estimated_seconds": 30, "time_limit": 100,
    }
    if kind == "open":
        data["rubric"] = ["last in", "first out"]
    elif kind == "short":
        data["accepted"] = ["stack"]
    elif kind == "number":
        data["number"] = 75
    elif kind == "matching":
        data |= {"items": ["one", "two", "three"], "options": ["1", "2", "3", "4"]}
    elif kind == "ordering":
        data["options"] = ["first", "second", "third", "fourth"]
    elif kind == "truefalse":
        data |= {"options": ["True", "False"], "correct": [1]}
    else:
        data |= {"options": ["a", "b", "c", "d"], "correct": [0] if kind == "single" else [0, 1]}
    return Question(**(data | changes))
