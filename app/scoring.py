"""Points. Being right matters far more than being fast."""

from itertools import combinations

from .answers import is_accepted, is_right_number
from .models import ONE_OPTION, TYPED, Question

FULL_POINTS = 1000
SPEED_BONUS = 200


def grade(question: Question, picked: list[int], text: str) -> float:
    """Everything except open answers, which need the AI."""
    if question.kind == "short":
        return float(is_accepted(question, text))
    if question.kind == "number":
        return float(is_right_number(question, text))
    if question.kind == "matching":
        return sum(a == b for a, b in zip(picked, question.correct)) / len(question.correct)
    if question.kind == "ordering":
        return grade_order(question, picked)
    return grade_choice(question, picked)


def grade_order(question: Question, picked: list[int]) -> float:
    """Counts pairs of steps, so that one step in the wrong place does not make all the others wrong.

    A random order has half of the pairs right, so half of them is worth nothing.
    """
    place = {option: position for position, option in enumerate(question.correct)}
    pairs = [place[a] < place[b] for a, b in combinations(picked, 2)]
    return max(0.0, 2 * sum(pairs) / len(pairs) - 1)


def grade_choice(question: Question, picked: list[int]) -> float:
    right = set(question.correct)
    chosen = set(picked)
    if question.kind in ONE_OPTION:
        return float(chosen == right)
    # Each wrong pick cancels a right one, so ticking every box earns little.
    return max(0, len(chosen & right) - len(chosen - right)) / len(right)


def points(question: Question, correctness: float, elapsed: float) -> int:
    total = FULL_POINTS * correctness
    # No bonus for typed answers: it would reward fast typing, not knowledge.
    if question.kind not in TYPED and correctness == 1:
        total += SPEED_BONUS * max(0.0, 1 - elapsed / question.time_limit)
    return round(total)
