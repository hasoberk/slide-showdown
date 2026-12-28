"""Turns the LLM's time guess into a time limit, and learns from real games."""

import sqlite3
from contextlib import closing
from pathlib import Path

from .models import Kind

BOUNDS: dict[str, tuple[int, int]] = {
    "single": (15, 240),
    "multiple": (20, 300),
    "truefalse": (15, 120),
    "matching": (30, 300),
    "ordering": (30, 300),
    "short": (20, 180),
    "number": (20, 600),
    "open": (45, 900),
}
MIN_SAMPLES = 20
SAMPLE_WINDOW = 300


class TimingStore:
    def __init__(self, path: str) -> None:
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS answer_times (
                       id INTEGER PRIMARY KEY,
                       kind TEXT NOT NULL,
                       estimated_seconds REAL NOT NULL,
                       actual_seconds REAL NOT NULL,
                       timed_out INTEGER NOT NULL
                   )"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS answer_times_kind ON answer_times (kind, id)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def record(self, rows: list[tuple[Kind, float, float, bool]]) -> None:
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO answer_times (kind, estimated_seconds, actual_seconds, timed_out)"
                " VALUES (?, ?, ?, ?)",
                rows,
            )

    def factor(self, kind: Kind) -> float:
        """How much to stretch the LLM's guess so that most players finish."""
        with closing(self._connect()) as db:
            ratios = sorted(
                # A timeout only tells us "longer than this", so count it as clearly longer.
                actual / estimated * (1.3 if timed_out else 1)
                for estimated, actual, timed_out in db.execute(
                    "SELECT estimated_seconds, actual_seconds, timed_out FROM answer_times"
                    " WHERE kind = ? ORDER BY id DESC LIMIT ?",
                    (kind, SAMPLE_WINDOW),
                )
            )
        if len(ratios) < MIN_SAMPLES:
            return 1.0
        # The 85th percentile, not the average: an average would cut off half the players.
        return min(2.0, max(0.6, ratios[int(len(ratios) * 0.85)]))


def time_limit(kind: Kind, estimated_seconds: float, factor: float) -> int:
    low, high = BOUNDS[kind]
    seconds = min(high, max(low, estimated_seconds * factor))
    return int(-(-seconds // 5) * 5)  # round up to 5 seconds, "37 seconds" looks odd
