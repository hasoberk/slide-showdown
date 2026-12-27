from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

Kind = Literal["single", "multiple", "open"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Option = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


def printable(text: str) -> str:
    """Replaces lone surrogates, half characters that cannot be sent to a browser or an AI service."""
    return text.encode("utf-8", "replace").decode()


class Page(BaseModel):
    file: str
    number: int
    text: str
    is_exam: bool


class Question(BaseModel):
    kind: Kind
    prompt: Text
    options: list[Option] = Field(default_factory=list, max_length=8)
    correct: list[int] = Field(default_factory=list)
    model_answer: Text
    # Teaches the right answer from the source page. Shown to everybody after the question.
    explanation: str = Field(default="", max_length=1500)
    # Why each option is right or wrong, in the order of the options.
    option_notes: list[Annotated[str, StringConstraints(max_length=400)]] = Field(default_factory=list)
    # What an open answer has to mention. Each point is worth the same.
    rubric: list[Option] = Field(default_factory=list, max_length=6)
    # Where the answer comes from. "document" is re-checked against the PDF.
    basis: Literal["document", "model"] = "model"
    source_file: str = ""
    source_page: int = 0
    source_quote: str = Field(default="", max_length=600)
    estimated_seconds: float = Field(gt=0, le=3600)
    # Set by the server, never by the LLM.
    time_limit: float = 0

    @model_validator(mode="after")
    def check_shape(self) -> "Question":
        if self.kind == "open":
            if not self.rubric:
                raise ValueError("open questions need a rubric")
            self.options, self.correct, self.option_notes = [], [], []
            return self
        if len(self.options) < 2 or len({o.casefold() for o in self.options}) != len(self.options):
            raise ValueError("choice questions need at least two different options")
        if len(self.option_notes) != len(self.options):
            self.option_notes = []  # a note on the wrong option would mislead, no note is fine
        self.correct = sorted(set(self.correct))
        if not self.correct or self.correct[0] < 0 or self.correct[-1] >= len(self.options):
            raise ValueError("correct must point at existing options")
        if self.kind == "single" and len(self.correct) != 1:
            raise ValueError("single questions have exactly one correct option")
        if self.kind == "multiple" and len(self.correct) == len(self.options):
            raise ValueError("multiple questions need at least one wrong option")
        return self


class Grade(BaseModel):
    """Correctness from 0 to 1. None means that it could not be graded."""

    correctness: float | None
    feedback: str = ""
    missing: list[str] = Field(default_factory=list)
