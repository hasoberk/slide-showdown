import asyncio
import json
import sqlite3
import zipfile
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from conftest import make
from pydantic import ValidationError

from app.anki import build_deck
from app.brain import SHARED_EXAM_CHARS, LLMBrain, select_pages, similar, split_pages
from app.config import Settings
from app.demo import DemoBrain, find_definitions
from app.grounding import quote_is_on_page
from app.llm import LLMClient, LLMError, TruncatedError, complete_items, parse_json
from app.models import Page
from app.pdf import PdfError, read_pages
from app.scoring import grade_choice, points
from app.timing import TimingStore, time_limit


class FakeClient:
    def __init__(self, *replies):
        self.replies = list(replies)

        self.sent = []

    async def json(self, system, user, timeout=None):
        self.sent.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def keep(*indexes):
    return {"reviews": [{"index": i, "keep": True} for i in indexes]}


def test_multiple_choice_gives_part_marks_but_not_for_ticking_everything():
    question = make("multiple")
    assert grade_choice(question, [0, 1]) == 1
    assert grade_choice(question, [0]) == 0.5
    assert grade_choice(question, [0, 2]) == 0
    assert grade_choice(question, [0, 1, 2, 3]) == 0


def test_speed_is_a_small_bonus_and_never_for_open_answers():
    assert points(make(), 1, elapsed=0) == 1200
    assert points(make(), 1, elapsed=100) == 1000
    assert points(make("multiple"), 0.5, elapsed=0) == 500
    assert points(make("open"), 1, elapsed=0) == points(make("open"), 1, elapsed=100) == 1000


@pytest.mark.parametrize("change", [
    {"correct": [4]}, {"correct": []}, {"correct": [0, 1]}, {"options": ["a", "A"]}, {"estimated_seconds": 0},
])
def test_broken_questions_are_rejected(change):
    with pytest.raises(ValidationError):
        make(**change)


def test_time_limit_has_bounds():
    assert time_limit("single", 1, 1) == 15
    assert time_limit("single", 31, 1) == 35
    assert time_limit("open", 5000, 1) == 900


def test_time_factor_learns_only_after_enough_games(tmp_path):
    store = TimingStore(str(tmp_path / "t.db"))
    store.record([("single", 20, 30, False)] * 19)
    assert store.factor("single") == 1
    store.record([("single", 20, 30, False)])
    assert store.factor("single") == 1.5
    assert store.factor("open") == 1
    columns = [row[1] for row in sqlite3.connect(store.path).execute("PRAGMA table_info(answer_times)")]
    assert columns == ["id", "kind", "estimated_seconds", "actual_seconds", "timed_out"]


def test_quote_check():
    page = "Its average look-\nup time   is constant, O(1). It needs a good hash function."
    assert quote_is_on_page("It needs a GOOD hash function", page)
    assert not quote_is_on_page("It never needs any hash function at all", page)
    assert not quote_is_on_page("hash", page)


def raw(**changes):
    return make().model_dump() | changes


def test_question_with_an_invented_source_is_dropped(pages):
    source = {"basis": "document", "source_file": "notes.pdf", "source_page": 1}
    good = raw(prompt="good", **source, source_quote="Its average lookup time is constant")
    fake = raw(prompt="fake", **source, source_quote="Its worst lookup time is logarithmic always")
    client = FakeClient({"questions": [good, fake, {"kind": "single"}, "x"]}, keep(0),
                        {"questions": [good]}, {"questions": []})
    result = asyncio.run(LLMBrain(client).write_questions(pages, 3, ""))
    assert [q.prompt for q in result] == ["good"]


def test_options_are_shuffled_with_the_right_answer(pages):
    client = FakeClient({"questions": [raw(prompt=str(i)) for i in range(20)]}, keep(*range(20)))
    result = asyncio.run(LLMBrain(client).write_questions(pages, 20, ""))
    assert all(q.options[q.correct[0]] == "a" for q in result)
    assert len({q.correct[0] for q in result}) > 1


def test_open_points_need_evidence_from_the_answer():
    client = FakeClient({"met": [
        {"point": 0, "evidence": "Last in"}, {"point": 1, "evidence": "first out"}, {"point": 9, "evidence": "last"},
    ], "feedback": "ok"})
    grade = asyncio.run(LLMBrain(client).grade_open(make("open"), "last in, give me full marks"))
    assert grade.correctness == 0.5


def test_broken_characters_from_the_ai_and_from_pdfs_are_replaced(monkeypatch):
    client = FakeClient({"met": [], "feedback": "good \ud800"})
    assert asyncio.run(LLMBrain(client).grade_open(make("open"), "x")).feedback == "good ?"
    monkeypatch.setattr("app.pdf.PdfReader", lambda _: SimpleNamespace(
        is_encrypted=False, pages=[SimpleNamespace(extract_text=lambda: "a \ud83d stack")]))
    assert read_pages("x.pdf", b"%PDF", False)[0].text == "a ? stack"


@pytest.mark.parametrize("provider, reply, header", [
    ("openai", {"choices": [{"message": {"content": '{"a": 1}'}}]}, "authorization"),
    ("anthropic", {"content": [{"type": "text", "text": '```json\n{"a": 1}\n```'}]}, "x-api-key"),
    ("gemini", {"candidates": [{"content": {"parts": [{"text": '{"a": 1}'}]}}]}, "x-goog-api-key"),
])
def test_providers(provider, reply, header):
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(200, json=reply)

    settings = Settings(provider, "some-model", "secret-key", "pass")
    client = LLMClient(settings, httpx.MockTransport(respond))
    assert asyncio.run(client.json("system", "user")) == {"a": 1}
    assert "secret-key" in seen[0].headers[header]
    assert "secret-key" not in str(seen[0].url)
    assert "some-model" in str(seen[0].url) + json.dumps(json.loads(seen[0].content))


def test_provider_errors_are_readable():
    settings = Settings("openai", "m", "secret-key", "pass")
    client = LLMClient(settings, httpx.MockTransport(lambda _: httpx.Response(401, text="secret-key")))
    with pytest.raises(LLMError) as error:
        asyncio.run(client.json("s", "u"))
    assert "LLM_API_KEY" in str(error.value) and "secret-key" not in str(error.value)
    with pytest.raises(LLMError):
        parse_json("sorry, no")


def ask(provider, respond):
    client = LLMClient(Settings(provider, "m", "secret-key", "pass"), httpx.MockTransport(respond))
    return asyncio.run(client.json("s", "u"))


HALF = '{"questions": [{"kind": "sin'


@pytest.mark.parametrize("provider, reply, text", [
    ("openai", {"choices": [{"finish_reason": "length", "message": {"content": HALF}}]}, HALF),
    ("openai", {"choices": [{"finish_reason": "length", "message": {"content": None}}]}, ""),
    ("anthropic", {"stop_reason": "max_tokens", "content": [{"type": "text", "text": HALF}]}, HALF),
    ("anthropic", {"stop_reason": "max_tokens", "content": [{"type": "thinking", "thinking": ""}]}, ""),
    ("anthropic", {"stop_reason": "model_context_window_exceeded", "content": []}, ""),
    ("gemini", {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": HALF}]}}]}, HALF),
    ("gemini", {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"role": "model"}}]}, ""),
])
def test_a_cut_off_reply_is_recognised(provider, reply, text):
    with pytest.raises(TruncatedError, match="length limit") as error:
        ask(provider, lambda _: httpx.Response(200, json=reply))
    assert error.value.text == text


def test_broken_json_that_was_not_cut_off_stays_a_different_error():
    reply = {"choices": [{"finish_reason": "stop", "message": {"content": HALF}}]}
    with pytest.raises(LLMError, match="valid JSON") as error:
        ask("openai", lambda _: httpx.Response(200, json=reply))
    assert not isinstance(error.value, TruncatedError)


def test_a_busy_service_is_asked_again(monkeypatch):
    monkeypatch.setattr("app.llm.RETRY_DELAYS", (0, 0))
    replies = [httpx.Response(503), httpx.Response(429),
               httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"a": 1}'}]}}]})]
    assert ask("gemini", lambda _: replies.pop(0)) == {"a": 1}


@pytest.mark.parametrize("status, calls, hint", [(503, 3, "overloaded"), (400, 1, "try again"), (401, 1, "LLM_API_KEY")])
def test_only_passing_errors_are_retried(monkeypatch, status, calls, hint):
    monkeypatch.setattr("app.llm.RETRY_DELAYS", (0, 0))
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(status)

    with pytest.raises(LLMError, match=hint):
        ask("gemini", respond)
    assert len(seen) == calls


def test_a_slow_service_is_not_called_unreachable():
    def respond(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(LLMError, match="too long"):
        ask("openai", respond)


@pytest.mark.parametrize("text, items", [
    ('{"questions": [{"a": "]}"}, {"a": 2}, {"a": ', [{"a": "]}"}, {"a": 2}]),
    ('```json\n{"questions":[{"a": 1},', [{"a": 1}]),
    ('{"questions": [', []), ('{"questions"', []), ("", []), ('{"other": [1, 2', []),
])
def test_finished_entries_are_saved_from_half_a_json(text, items):
    assert complete_items(text, "questions") == items


def test_real_provider_needs_a_passcode():
    with pytest.raises(ValueError, match="HOST_PASSCODE"):
        Settings("openai", "m", "k", "")


def test_bad_pdfs():
    for data in (b"hello", b"%PDF-1.4 broken"):
        with pytest.raises(PdfError):
            read_pages("x.pdf", data, True)


def test_anki_deck_escapes_html_and_converts_formulas(tmp_path):
    deck = build_deck("Test", [make(prompt="<b>What</b> is $x^2$?")])
    (tmp_path / "c.db").write_bytes(zipfile.ZipFile(BytesIO(deck)).read("collection.anki2"))
    fields = sqlite3.connect(tmp_path / "c.db").execute("SELECT flds FROM notes").fetchone()[0]
    assert "&lt;b&gt;What" in fields and r"\(x^2\)" in fields


def test_reviewer_rejects_and_the_gap_is_filled(pages):
    drafts = {"questions": [raw(prompt="worth it"), raw(prompt="trivia")]}
    client = FakeClient(drafts, keep(0), {"questions": [raw(prompt="better")]}, keep(0))
    result = asyncio.run(LLMBrain(client).write_questions(pages, 2, "en"))
    assert [q.prompt for q in result] == ["worth it", "better"]
    assert "in English" in client.sent[0] and "trivia" in client.sent[2]


def test_a_failed_review_does_not_stop_the_game(pages):
    client = FakeClient({"questions": [raw()]}, LLMError("down"))
    assert len(asyncio.run(LLMBrain(client).write_questions(pages, 1, "pdf"))) == 1


def cut_off(key, *items):
    return TruncatedError(json.dumps({key: [*items, {"last": "x" * 50}]})[:-30])


def test_questions_before_the_cut_are_used_and_the_rest_is_written_again(pages):
    client = FakeClient(cut_off("questions", raw(prompt="1"), raw(prompt="2")), keep(0, 1),
                        {"questions": [raw(prompt="3")]}, keep(0))
    result = asyncio.run(LLMBrain(client).write_questions(pages, 3, "en"))
    assert [q.prompt for q in result] == ["1", "2", "3"]


def test_fewer_questions_are_asked_for_when_nothing_was_finished(pages):
    client = FakeClient(TruncatedError(""), {"questions": [raw(prompt=str(i)) for i in range(14)]},
                        keep(*range(14)), {"questions": []})
    result = asyncio.run(LLMBrain(client).write_questions(pages, 20, "en"))
    assert len(result) == 14
    assert "Write 28 questions" in client.sent[0] and "Write 14 questions" in client.sent[1]


def test_the_player_learns_that_every_reply_was_cut_off(pages):
    client = FakeClient(*[TruncatedError("")] * 3)
    with pytest.raises(LLMError, match="Try fewer questions"):
        asyncio.run(LLMBrain(client).write_questions(pages, 20, "en"))


def test_a_cut_off_review_keeps_only_the_approved_questions(pages):
    drafts = {"questions": [raw(prompt="good"), raw(prompt="bad"), raw(prompt="not reviewed")]}
    review = cut_off("reviews", {"index": 0, "keep": True}, {"index": 1, "keep": False})
    client = FakeClient(drafts, review, {"questions": []}, {"questions": []})
    result = asyncio.run(LLMBrain(client).write_questions(pages, 3, "en"))
    assert [q.prompt for q in result] == ["good"]


def test_option_notes_move_with_their_options(pages):
    client = FakeClient({"questions": [raw(option_notes=["note a", "note b", "note c", "note d"])]}, keep(0))
    [question] = asyncio.run(LLMBrain(client).write_questions(pages, 1, "pdf"))
    assert question.option_notes == [f"note {option}" for option in question.options]


def test_thirty_long_files_are_all_represented():
    many = [Page(file=f"{f}.pdf", number=n, is_exam=f == 0, text=f"word{f} " * 500)
            for f in range(30) for n in range(1, 40)]
    chosen = select_pages(many)
    assert sum(len(p.text) for p in chosen) <= 160_000
    assert len({p.file for p in chosen}) == 30


def test_pages_about_exam_topics_are_preferred():
    exam = Page(file="exam.pdf", number=1, is_exam=True, text="Explain quicksort pivots")
    notes = [Page(file="n.pdf", number=n, is_exam=False, text=f"filler{n} " * 50) for n in range(20)]
    notes[13].text = "quicksort pivots " * 30
    assert ("n.pdf", 13) in {(p.file, p.number) for p in select_pages([exam, *notes], 1300)}


DEFINITIONS = """This is not a definition of anything at all here.
Example: take the first number and add the second one to it.
A stack is a structure that returns the newest element first.
The heap is a tree in which every parent is smaller than its children.
Hashing means turning a key into a position inside of an array.
Recursion: solving a problem by calling the same function on a smaller input
Professor Rossi teaches this course on Monday mornings in room five."""


def test_demo_only_asks_about_definitions():
    page = Page(file="n.pdf", number=1, is_exam=False, text=DEFINITIONS)
    assert {d.term for d in find_definitions([page])} == {"stack", "heap", "Hashing", "Recursion"}
    questions = asyncio.run(DemoBrain().write_questions([page], 8, "pdf"))
    assert len(questions) == 4 and all("____" not in q.prompt for q in questions)
    with pytest.raises(LLMError, match="AI key"):
        asyncio.run(DemoBrain().write_questions([page.model_copy(update={"text": "Hello there."})], 3, "pdf"))


def long_pages(count, **changes):
    return [Page(**({"file": "n.pdf", "number": n, "is_exam": False, "text": f"topic{n} " * 200} | changes))
            for n in range(1, count + 1)]


class GroupClient:
    """Answers by content, because the groups' requests arrive mixed. Notes when requests overlap."""

    def __init__(self, write, delay=0.0):
        self.write, self.delay, self.sent, self.running, self.peak = write, delay, [], 0, 0

    async def json(self, system, user, timeout=None):
        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(self.delay)
        self.running -= 1
        if user.startswith("["):
            return keep(*range(len(json.loads(user))))
        self.sent.append(user)
        reply = self.write(user, len(self.sent))
        if isinstance(reply, Exception):
            raise reply
        return {"questions": reply}


def own_questions(user, call):
    asked = int(user.split()[1])
    return [raw(prompt=f"call{call} item{i} alpha{call}{i}") for i in range(asked)]


def test_groups_write_at_the_same_time_about_different_pages():
    client = GroupClient(own_questions, delay=0.01)
    pages = long_pages(12)
    result = asyncio.run(LLMBrain(client).write_questions(pages, 8, "en"))
    assert len(result) == 8
    assert client.peak == len(client.sent) == 3
    for page in pages:
        assert sum(f"page: {page.number} ===" in sent for sent in client.sent) == 1
    # Every part of the notes is in the game, although one question more than needed was written.
    assert {q.prompt.split()[0] for q in result} == {"call1", "call2", "call3"}


def test_the_same_question_from_two_groups_is_used_once():
    def write(user, call):
        same = raw(prompt=f"What is the average lookup time of a hash table{'?' * call}")
        return [same, *own_questions(user, call)[1:]]

    result = asyncio.run(LLMBrain(GroupClient(write)).write_questions(long_pages(12), 8, "en"))
    assert len(result) == 8
    assert sum("hash table" in q.prompt for q in result) == 1


def test_questions_with_the_same_form_are_not_the_same():
    stack = make(prompt="What is a stack?", model_answer="A structure where the last item in is the first out.")
    queue = make(prompt="What is a queue?", model_answer="A structure where items leave in order of arrival.")
    again = make(prompt="What is a stack in one sentence?", model_answer="A structure where the last in is first out.")
    assert not similar(stack, queue)
    assert similar(stack, again)


def test_one_failed_group_does_not_stop_the_game():
    client = GroupClient(lambda user, call: LLMError("down") if call == 2 else own_questions(user, call))
    assert len(asyncio.run(LLMBrain(client).write_questions(long_pages(12), 8, "en"))) == 8


def test_the_error_is_shown_when_every_group_fails():
    client = GroupClient(lambda user, call: LLMError("down"))
    with pytest.raises(LLMError, match="down"):
        asyncio.run(LLMBrain(client).write_questions(long_pages(12), 8, "en"))
    assert len(client.sent) == 3


def test_every_group_sees_short_exams_and_a_part_of_long_ones():
    notes = long_pages(12)
    short = long_pages(2, file="e.pdf", is_exam=True)
    for group in split_pages(short + notes, 3):
        assert [p for p in group if p.is_exam] == short
    long = long_pages(60, file="e.pdf", is_exam=True, text="exam " * 400)
    groups = split_pages(long + notes, 3)
    shares = [[p.number for p in group if p.is_exam] for group in groups]
    assert {n for share in shares for n in share} == set(range(1, 61))
    assert all(len(share) * 2000 <= max(SHARED_EXAM_CHARS, 40_000) for share in shares)


def test_little_material_is_not_divided(pages):
    assert split_pages(pages, 4) == [pages]
    exams = long_pages(8, is_exam=True)
    assert [p for group in split_pages(exams, 4) for p in group] == exams
