import html
import re
import zlib
from io import BytesIO

import genanki

from .models import Question

# Anki matches note types by id, so this must stay the same between exports.
CARD_MODEL = genanki.Model(
    1735214400,
    "Slide Showdown",
    fields=[{"name": "Question"}, {"name": "Answer"}, {"name": "Source"}],
    templates=[{
        "name": "Card",
        "qfmt": "{{Question}}",
        "afmt": "{{FrontSide}}<hr id=answer>{{Answer}}<p style='font-size:14px'>{{Source}}</p>",
    }],
    css=".card{font-family:sans-serif;font-size:20px;text-align:left;padding:16px}",
)


def _field(text: str) -> str:
    # Anki shows formulas between \( \), the questions use $ $.
    return re.sub(r"\$([^$\n]+)\$", r"\\(\1\\)", html.escape(text)).replace("\n", "<br>")


def _list(texts: list[str], tag: str = "ul") -> str:
    return f"<{tag}>" + "".join(f"<li>{_field(text)}</li>" for text in texts) + f"</{tag}>"


def build_deck(name: str, questions: list[Question]) -> bytes:
    deck = genanki.Deck(zlib.crc32(name.encode()) + 1, name)
    for question in questions:
        front, back = _field(question.prompt), _field(question.model_answer)
        if question.explanation:
            back += f"<br><br>{_field(question.explanation)}"
        if question.kind in ("matching", "ordering"):
            right = [question.options[i] for i in question.correct]
            if question.items:
                front += _list(question.items)
                back = _list([f"{item} → {option}" for item, option in zip(question.items, right)]) + back
            else:
                back = _list(right, "ol") + back
            front += _list(question.options)
        elif question.options:
            front += _list(question.options)
            right = ", ".join(_field(question.options[i]) for i in question.correct)
            back = f"<b>{right}</b><br>{back}"
        source = f"{question.source_file}, page {question.source_page}" if question.source_file else ""
        deck.add_note(genanki.Note(model=CARD_MODEL, fields=[front, back, html.escape(source)]))
    buffer = BytesIO()
    genanki.Package(deck).write_to_file(buffer)
    return buffer.getvalue()
