"""Tries out the game without an API key.

It cannot judge what matters, so it only asks about things the PDF defines
("A stack is ...", "Stack: ...") and refuses PDFs without definitions.
"""

import random
import re
import textwrap
from collections.abc import Collection
from dataclasses import dataclass

from .brain import shuffled
from .grounding import words
from .llm import LLMError
from .models import KINDS, MAX_MATCH_CHARS, Grade, Kind, Page, Question

VERB = r"(?:is defined as|are defined as|refers to|consists of|is|are|means|si definisce|consiste in|è|sono)"
SENTENCE = re.compile(rf"^(?:(?:The|An?|Il|Lo|La|Gli|Le|Un|Una)\s+|L')?(?P<term>[^,;:()]{{3,45}}?)\s+{VERB}\s+(?P<text>.+)$")
LINE = re.compile(r"^\W*(?P<term>[A-ZÀ-Ý][^,;:.()?]{2,40})\s*:\s+(?P<text>[^:]+)$")
# "This is ..." or "Example: ..." defines nothing.
NOT_A_TERM = set(
    "this that these those it they we you he she there here what which who how why when where if and but so "
    "example examples note notes exercise question solution answer figure table page remark hint "
    "questo questa questi queste esempio nota esercizio soluzione risposta figura tabella che cosa come "
    "one two each all some most both another first second goal idea input output".split()
)


@dataclass(frozen=True)
class Definition:
    term: str
    text: str
    quote: str
    page: Page


def find_definitions(pages: list[Page]) -> list[Definition]:
    found: dict[str, Definition] = {}
    for page in pages:
        sentences = re.split(r"(?<=[.!?])\s+|\n\s*\n|[•▪●■]", page.text)
        candidates = [(SENTENCE, " ".join(s.split())) for s in sentences]
        candidates += [(LINE, " ".join(line.split())) for line in page.text.splitlines()]
        for pattern, quote in candidates:
            match = pattern.match(quote)
            if not match or quote.endswith("?") or len(quote) > 350:
                continue
            term, text = match["term"].strip(), match["text"].strip(" .")
            term_words = words(term)
            if not 1 <= len(term_words) <= 5 or NOT_A_TERM & set(term_words):
                continue
            if len(words(text)) < 5 or set(term_words) <= set(words(text)):
                continue  # too short, or it gives the term away
            found.setdefault(" ".join(term_words), Definition(term, text, quote, page))
    return list(found.values())


class DemoBrain:
    async def close(self) -> None:
        pass

    async def write_questions(
        self, pages: list[Page], count: int, language: str, kinds: Collection[Kind] = KINDS
    ) -> list[Question]:
        makers = [maker for kind, maker in (
            ("single", self._describe), ("truefalse", self._judge), ("multiple", self._pairs),
            ("matching", self._match), ("short", self._recall), ("single", self._name), ("open", self._explain),
        ) if kind in kinds]
        if not makers:
            raise LLMError("Demo mode cannot write number or ordering questions. Pick another type or set an AI key.")
        definitions = find_definitions(pages)
        if len(definitions) < 4:
            raise LLMError(
                "Demo mode only understands clear definitions and found too few in these PDFs. "
                "Set an AI key to get real exam questions."
            )
        random.shuffle(definitions)
        return [
            shuffled(makers[i % len(makers)](definition, random.sample([d for d in definitions if d != definition], 3)))
            for i, definition in enumerate(definitions[:count])
        ]

    @staticmethod
    def _question(d: Definition, **fields) -> Question:
        return Question(
            model_answer=f"{d.term}: {d.text}", explanation=f"The slide defines it like this: {d.quote}",
            basis="document", source_file=d.page.file, source_page=d.page.number,
            source_quote=d.quote, **fields)

    def _describe(self, d, others):
        return self._question(
            d, kind="single", estimated_seconds=35, prompt=f"Which description fits “{d.term}”?",
            options=[d.text, *(o.text for o in others)], correct=[0],
            option_notes=["This is the definition.", *(f"This describes “{o.term}”." for o in others)])

    def _name(self, d, others):
        return self._question(
            d, kind="single", estimated_seconds=25, prompt=f"What is described here?\n“{d.text}”",
            options=[d.term, *(o.term for o in others)], correct=[0],
            option_notes=["This is the right term.", *(f"{o.term}: {o.text}"[:400] for o in others)])

    def _judge(self, d, others):
        shown = random.choice([d, others[0]])
        return self._question(
            d, kind="truefalse", estimated_seconds=20, prompt=f"“{d.term}” means:\n{shown.text}",
            options=["True", "False"], correct=[0 if shown is d else 1],
            option_notes=["This is the definition."] * 2 if shown is d
            else [f"This describes “{shown.term}”."] * 2)

    def _match(self, d, others):
        def short(text):
            return textwrap.shorten(text.replace("$", ""), MAX_MATCH_CHARS, placeholder=" …")
        return self._question(
            d, kind="matching", estimated_seconds=60, prompt="Match each term with its definition.",
            items=[d.term, *(o.term for o in others[:2])], options=[short(o.text) for o in (d, *others)])

    def _recall(self, d, others):
        return self._question(
            d, kind="short", estimated_seconds=30, prompt=f"Which term is described here?\n“{d.text}”",
            accepted=[d.term])

    def _pairs(self, d, others):
        a, b, c = others
        return self._question(
            d, kind="multiple", estimated_seconds=60, prompt="Which of these definitions are right?",
            options=[f"{d.term}: {d.text}", f"{a.term}: {a.text}", f"{b.term}: {c.text}", f"{c.term}: {b.text}"],
            correct=[0, 1],
            option_notes=["Right.", "Right.", f"This describes “{c.term}”.", f"This describes “{b.term}”."])

    def _explain(self, d, others):
        keywords = sorted(dict.fromkeys(w for w in words(d.text) if len(w) > 4), key=len, reverse=True)
        return self._question(
            d, kind="open", estimated_seconds=75, prompt=f"Explain “{d.term}” in your own words.",
            rubric=keywords[:3] or words(d.text)[:3])

    async def grade_open(self, question: Question, answer: str) -> Grade:
        said = set(words(answer))
        missing = [point for point in question.rubric if point not in said]
        found = len(question.rubric) - len(missing)
        return Grade(correctness=found / len(question.rubric), missing=missing,
                     feedback=f"Demo grading only looks for key words: {found} of {len(question.rubric)} found.")
