"""Question types that are graded without an AI: true or false, short answers and numbers."""

import asyncio

import pytest
from conftest import make
from pydantic import ValidationError
from test_game import last, settle, start
from test_rules import DEFINITIONS, FakeClient, keep, raw

from app.answers import read_number
from app.brain import LLMBrain
from app.demo import DemoBrain
from app.llm import LLMError
from app.models import KINDS, Page
from app.rooms import GameError
from app.scoring import grade, points


@pytest.mark.parametrize("text, right", [
    ("stack", True), ("  The STACK. ", True), ("“stack”", True), ("last-in, first-out", True),
    ("last in, first out", True), ("YIĞIN", True), ("yigin", True),
    ("stacks", False), ("queue", False), ("the", False), (".", False), ("stack or queue", False),
])
def test_short_answers_ignore_only_the_way_of_writing(text, right):
    question = make("short", accepted=["Stack", "Last-in, first-out", "yığın"])
    assert grade(question, [], text) == right


@pytest.mark.parametrize("accepted, text", [("C++", "C"), ("C#", "C++"), (";", ":"), (";", "."), ("f'", "f")])
def test_signs_make_a_difference(accepted, text):
    question = make("short", accepted=[accepted])
    assert grade(question, [], accepted) == 1 and grade(question, [], text) == 0


@pytest.mark.parametrize("text, unit, values", [
    ("75", "", {75}), ("-3", "", {-3}), ("−3", "", {-3}), ("+2", "", {2}), (".5", "", {.5}),
    ("3,14", "", {3.14}), ("3.14", "", {3.14}), ("1,234", "", {1.234, 1234}), ("0.125", "", {.125}),
    ("1.234,5", "", {1234.5}), ("1,234.5", "", {1234.5}), ("1,234,567", "", {1234567}), ("12 000", "", {12000}),
    ("1.5e3", "", {1500}), ("1.5 x 10^3", "", {1500}), ("2·10^-2", "", {.02}), ("10^3", "", {1000}),
    ("3/4", "", {.75}), ("75 km/h", "km/h", {75}), ("75km/h", "km/h", {75}), ("20 %", "%", {20}),
    ("", "", set()), ("abc", "", set()), ("1/0", "", set()), ("3 1/2", "", set()), ("10²", "", set()),
    ("1.2.3", "", set()), ("nan", "", set()), ("inf", "", set()), ("9e999", "", set()), ("1e300/1e-300", "", set()),
    ("5 MW", "mW", set()), ("5 m", "km", set()), ("3*104", "", set()),
])
def test_numbers_are_read_the_way_people_write_them(text, unit, values):
    assert read_number(text, unit) == values


def test_a_number_may_be_off_by_the_tolerance():
    question = make("number", number=3.14, tolerance=0.01)
    assert [grade(question, [], text) for text in ("3.14", "3,15", "3.13", "3.16", "-3.14")] == [1, 1, 1, 0, 0]
    assert grade(make("number", number=0.3), [], "0.30") == 1
    assert make("number", number=100, tolerance=60).tolerance == 5  # a careless AI cannot accept half of all results


@pytest.mark.parametrize("kind, change", [
    ("short", {"accepted": []}), ("number", {"number": None}), ("number", {"number": float("nan")}),
    ("number", {"tolerance": -1}), ("truefalse", {"options": ["a", "b", "c"]}), ("truefalse", {"correct": [0, 1]}),
])
def test_broken_questions_of_the_new_types_are_rejected(kind, change):
    with pytest.raises(ValidationError):
        make(kind, **change)


def test_typed_answers_get_no_speed_bonus():
    assert points(make("short"), 1, 0) == points(make("number"), 1, 0) == 1000
    assert points(make("truefalse"), 1, 0) == 1200


def test_the_answer_to_a_typed_question_stays_secret(tmp_path):
    async def run():
        questions = [make("short", accepted=["zebra"]), make("number", number=4242, tolerance=7, unit="km")]
        room, (ada, bob) = await start(tmp_path, questions)
        await room.answer(ada, 0, None, "Zebra")
        assert "zebra" not in str(last(bob)) and "accepted" not in str(last(bob))
        await room.answer(bob, 0, None, "horse")
        await settle()
        assert last(bob)["reveal"]["accepted"] == ["zebra"]
        await room.next(ada, 0)
        view = last(bob)
        assert view["question"]["unit"] == "km"
        assert "4242" not in str(view) and "tolerance" not in str(view)
        with pytest.raises(GameError, match="number in km"):
            await room.answer(bob, 1, None, "far away")
        assert 1 not in bob.answers  # a slip may be corrected
        await room.answer(bob, 1, None, "4240 km")
        await room.answer(ada, 1, None, "1")
        await settle()
        assert bob.answers[1].correctness == 1 and ada.answers[1].correctness == 0
        await room.appeal(ada)
        assert not ada.answers[1].appealed
    asyncio.run(run())


def test_a_short_answer_can_be_appealed(tmp_path):
    async def run():
        room, (ada, bob) = await start(tmp_path, [make("short")])
        await room.answer(ada, 0, None, "a pile")
        await room.answer(bob, 0, None, "stack")
        await settle()
        assert ada.score == 0
        await room.appeal(ada)
        await room.vote(bob, ada.id, True)
        assert ada.score == 1000
    asyncio.run(run())


def test_only_the_chosen_types_are_used(pages):
    replies = {"questions": [raw(prompt="wanted", kind="truefalse", options=["Vero", "Falso"], correct=[1]),
                             raw(prompt="not wanted")]}
    client = FakeClient(replies, keep(0, 1), {"questions": []}, {"questions": []})
    [question] = asyncio.run(LLMBrain(client).write_questions(pages, 2, "pdf", {"number", "truefalse"}))
    assert question.prompt == "wanted" and question.options == ["Vero", "Falso"]  # not shuffled
    assert "Allowed types: truefalse, number.\n" in client.sent[0]


@pytest.mark.parametrize("kind", [kind for kind in KINDS if kind not in ("number", "ordering")])
def test_demo_mode_follows_the_chosen_types(kind):
    page = Page(file="n.pdf", number=1, is_exam=False, text=DEFINITIONS)
    questions = asyncio.run(DemoBrain().write_questions([page], 4, "pdf", {kind}))
    assert {q.kind for q in questions} == {kind}
    if kind == "short":
        assert all(grade(q, [], q.accepted[0]) == 1 for q in questions)


@pytest.mark.parametrize("kind", ["number", "ordering"])
def test_demo_mode_says_what_it_cannot_write(kind):
    with pytest.raises(LLMError, match=kind):
        asyncio.run(DemoBrain().write_questions([], 4, "pdf", {kind}))


def test_a_short_game_says_so(tmp_path):
    async def run():
        room, _ = await start(tmp_path, [make()])
        assert not room.warnings
        await room.prepare([], 5, "")
        assert "Only 1 of 5" in room.warnings[0]
    asyncio.run(run())
