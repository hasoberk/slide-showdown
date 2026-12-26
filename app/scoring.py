"""Points. Being right matters far more than being fast."""

from .models import Question

FULL_POINTS = 1000
SPEED_BONUS = 200


def grade_choice(question: Question, picked: list[int]) -> float:
    right = set(question.correct)
    chosen = set(picked)
    if question.kind == "single":
        return float(chosen == right)
    # Each wrong pick cancels a right one, so ticking every box earns little.
    return max(0, len(chosen & right) - len(chosen - right)) / len(right)


def points(question: Question, correctness: float, elapsed: float) -> int:
    total = FULL_POINTS * correctness
    # No bonus for open answers: it would reward fast typing, not knowledge.
    if question.kind != "open" and correctness == 1:
        total += SPEED_BONUS * max(0.0, 1 - elapsed / question.time_limit)
    return round(total)
