"""Matching and putting in order."""

import asyncio
import sqlite3
import zipfile
from io import BytesIO

import pytest
from conftest import make
from pydantic import ValidationError
from test_game import last, settle, start
from test_rules import FakeClient, keep, raw

from app.anki import build_deck
from app.brain import LLMBrain, shuffled
from app.rooms import GameError
from app.scoring import grade


def test_every_right_match_counts():
    question = make("matching")
    assert grade(question, [0, 1, 2], "") == 1
    assert grade(question, [0, 2, 1], "") == pytest.approx(1 / 3)
    assert grade(question, [0, -1, -1], "") == pytest.approx(1 / 3)
    assert grade(question, [3, 3, 3], "") == 0


def test_one_step_in_the_wrong_place_does_not_spoil_the_order():
    question = make("ordering")
    assert grade(question, [0, 1, 2, 3], "") == 1
    assert grade(question, [1, 0, 2, 3], "") == pytest.approx(2 / 3)
    assert grade(question, [1, 2, 3, 0], "") == 0  # half of the pairs are right, like in a random order
    assert grade(question, [3, 2, 1, 0], "") == 0


@pytest.mark.parametrize("kind", ["matching", "ordering"])
def test_mixing_keeps_the_solution_and_never_shows_it(kind):
    question = make(kind)
    solution = [question.options[i] for i in question.correct]
    orders = set()
    for _ in range(200):
        mixed = shuffled(question)
        assert [mixed.options[i] for i in mixed.correct] == solution
        assert grade(mixed, mixed.correct, "") == 1
        orders.add(tuple(mixed.options))
    assert len(orders) > 5
    if kind == "ordering":
        assert tuple(solution) not in orders


@pytest.mark.parametrize("kind, change", [
    ("matching", {"items": ["one", "two"]}), ("matching", {"items": ["one", "One", "two"]}),
    ("matching", {"options": ["1", "2"]}), ("matching", {"options": ["1", "2", "$x$"]}),
    ("matching", {"options": ["1", "2", "3" * 81]}), ("ordering", {"options": ["a", "b"]}),
    ("ordering", {"options": ["a", "b", "A"]}),
])
def test_broken_questions_are_rejected(kind, change):
    with pytest.raises(ValidationError):
        make(kind, **change)


@pytest.mark.parametrize("kind, picked", [
    ("matching", [0, 1]), ("matching", [0, 1, 4]), ("matching", [0, 1, -2]), ("matching", [-1, -1, -1]),
    ("matching", [0, 1, True]), ("ordering", [0, 1, 2]), ("ordering", [0, 1, 2, 2]), ("ordering", [0, 1, 2, -1]),
    ("ordering", None), ("ordering", [0, 1, 2, 3, 3]),
])
def test_nonsense_is_refused(tmp_path, kind, picked):
    async def run():
        room, (ada, _) = await start(tmp_path, [make(kind)])
        with pytest.raises(GameError):
            await room.answer(ada, 0, picked, None)
        assert not ada.answers
    asyncio.run(run())


@pytest.mark.parametrize("kind", ["matching", "ordering"])
def test_a_round_keeps_the_solution_secret(tmp_path, kind):
    async def run():
        question = shuffled(make(kind))
        room, (ada, bob) = await start(tmp_path, [question])
        await room.answer(ada, 0, question.correct, None)
        view = last(bob)
        assert view["question"]["options"] == question.options and view["question"]["items"] == question.items
        assert "correct" not in str(view)
        await room.answer(bob, 0, question.correct[::-1], None)
        await settle()
        assert last(bob)["reveal"]["correct"] == question.correct
        assert last(ada)["mine"]["picked"] == question.correct  # the order survives, it is not sorted
        assert ada.answers[0].correctness == 1 and bob.answers[0].correctness < 1
    asyncio.run(run())


def test_the_ai_sends_them_solved_and_they_are_mixed(pages):
    order = raw(kind="ordering", options=["wash", "rinse", "dry"], correct=[2])
    client = FakeClient({"questions": [order]}, keep(0))
    [question] = asyncio.run(LLMBrain(client).write_questions(pages, 1, "pdf"))
    assert [question.options[i] for i in question.correct] == ["wash", "rinse", "dry"]
    assert question.options != ["wash", "rinse", "dry"]
    assert f'"correct": {question.correct}' in client.sent[1]  # the reviewer sees the mixed one


def test_anki_cards_show_the_solution(tmp_path):
    deck = build_deck("Test", [shuffled(make("matching")), shuffled(make("ordering"))])
    (tmp_path / "c.db").write_bytes(zipfile.ZipFile(BytesIO(deck)).read("collection.anki2"))
    cards = [row[0].split("\x1f") for row in sqlite3.connect(tmp_path / "c.db").execute("SELECT flds FROM notes")]
    match, order = sorted(cards, key=lambda card: "ordering" in card[0])
    assert "<li>two</li>" in match[0] and "→" not in match[0] and "<li>two → 2</li>" in match[1]
    assert "<ol><li>first</li><li>second</li><li>third</li>" in order[1]
