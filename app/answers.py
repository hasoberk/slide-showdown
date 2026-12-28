"""Compares short typed answers and numbers with the right one, without an AI."""

import math
import re
import unicodedata

from .models import Question

ARTICLES = r"(?:the|an?)\s+"
# A comma or a point can be the decimal mark. An exponent may be typed as e3 or as ·10^3.
NUMBER = r"[+-]?(?:\d[\d.,]*|[.,]\d+)(?:e[+-]?\d{1,3})?"


def simplified(text: str) -> str:
    """The same for "The Last-In" and "last in". Signs such as + stay, because C is not C++."""
    text = unicodedata.normalize("NFKD", text.casefold()).replace("ı", "i")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"(?<=[^\W\d_])[-‐‑–](?=[^\W\d_])", " ", text)  # a hyphen between letters
    text = " ".join(text.split())
    # An answer can be a sign itself, such as ";". Then nothing is taken off.
    text = text.strip(" .;:,\"“”«»`") or text
    return re.sub(rf"^{ARTICLES}(?=\S)", "", text)


def is_accepted(question: Question, text: str) -> bool:
    return simplified(text) in {simplified(answer) for answer in question.accepted}


def _plain(text: str) -> set[float]:
    """Every number that these digits can stand for: 1,234 is 1234 or 1.234, depending on the country."""
    if not re.fullmatch(NUMBER, text):
        return set()
    digits, _, exponent = text.partition("e")
    marks = re.sub(r"[^.,]", "", digits)
    readings = set()
    if len(marks) == 0:
        readings.add(digits)
    elif len(marks) == 1:
        readings.add(digits.replace(",", "."))
    elif marks[-1] not in marks[:-1]:  # 1.234,5: the last mark is the decimal one
        whole, _, rest = digits.rpartition(marks[-1])
        if re.fullmatch(r"[+-]?\d{1,3}([.,]\d{3})+", whole) and len(set(marks[:-1])) == 1:
            readings.add(re.sub(r"[.,]", "", whole) + "." + rest)
    if marks and len(set(marks)) == 1 and re.fullmatch(r"[+-]?[1-9]\d{0,2}([.,]\d{3})+", digits):
        readings.add(re.sub(r"[.,]", "", digits))
    return {float(f"{reading}e{exponent or 0}") for reading in readings}


def read_number(text: str, unit: str = "") -> set[float]:
    """The numbers that a player can mean, or nothing if it is not a number in this unit."""
    text = " ".join(text.replace("−", "-").replace("–", "-").replace("$", "").split())
    unit = " ".join(unit.split())
    if unit and text.endswith(unit):  # in the same case, because mW is not MW
        text = text[: -len(unit)].strip()
    text = re.sub(r"(?<=\d)[ '’](?=\d{3}(?!\d))", "", text)  # 12 000
    if re.search(r"\d \d", text):  # 3 1/2 would become 31/2
        return set()
    text = re.sub(r"[x×·*]10\^([+-]?\d)", r"e\1", text.replace(" ", "").casefold())
    text = re.sub(r"^([+-]?)10\^([+-]?\d)", r"\g<1>1e\2", text)
    top, slash, bottom = text.partition("/")
    values = _plain(top)
    if slash:
        values = {a / b for a in values for b in _plain(bottom) if b}
    return {value for value in values if math.isfinite(value)}


def is_right_number(question: Question, text: str) -> bool:
    # The small extra is for the way computers store numbers such as 0.1 + 0.2.
    allowed = question.tolerance + abs(question.number) * 1e-9
    return any(abs(value - question.number) <= allowed for value in read_number(text, question.unit))
