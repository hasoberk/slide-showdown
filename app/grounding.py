"""Checks that a quote the LLM gives really is on the page it names."""

import re
import unicodedata

from .models import Page, Question

MIN_WORDS = 4
MIN_OVERLAP = 0.8


def words(text: str) -> list[str]:
    return re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())


def _trigrams(tokens: list[str]) -> set[tuple[str, ...]]:
    return {tuple(tokens[i : i + 3]) for i in range(len(tokens) - 2)}


def quote_is_on_page(quote: str, page_text: str) -> bool:
    quoted = words(quote)
    if len(quoted) < MIN_WORDS:
        return False
    # Overlap of three-word runs, not an exact match: PDF text often has
    # broken words and lost line breaks that the LLM silently repairs.
    wanted = _trigrams(quoted)
    return len(wanted & _trigrams(words(page_text))) / len(wanted) >= MIN_OVERLAP


def is_grounded(question: Question, pages: list[Page]) -> bool:
    return any(
        page.file == question.source_file
        and page.number == question.source_page
        and quote_is_on_page(question.source_quote, page.text)
        for page in pages
    )
