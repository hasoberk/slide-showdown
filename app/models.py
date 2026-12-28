from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field, StringConstraints, model_validator

Kind = Literal["single", "multiple", "truefalse", "short", "number", "open"]
KINDS: tuple[Kind, ...] = get_args(Kind)
ONE_OPTION = ("single", "truefalse")
TYPED = ("short", "number", "open")  # answered with the keyboard, not by picking an option
MAX_TOLERANCE = 0.05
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
    # Short answers: every wording that counts as right.
    accepted: list[Annotated[Option, StringConstraints(max_length=100)]] = Field(default_factory=list, max_length=10)
    # Number questions: the result, how far off an answer may be, and the unit shown next to the field.
    number: float | None = Field(default=None, allow_inf_nan=False)
    tolerance: float = Field(default=0, ge=0, allow_inf_nan=False)
    unit: str = Field(default="", max_length=20)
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
        # Fields of the other kinds would only confuse the page, so they are emptied.
        if self.kind != "open":
            self.rubric = []
        if self.kind != "short":
            self.accepted = []
        if self.kind != "number":
            self.number, self.tolerance, self.unit = None, 0, ""
        if self.kind in TYPED:
            self.options, self.correct, self.option_notes = [], [], []
            if self.kind == "open" and not self.rubric:
                raise ValueError("open questions need a rubric")
            if self.kind == "short" and not self.accepted:
                raise ValueError("short questions need an accepted answer")
            if self.kind == "number":
                if self.number is None:
                    raise ValueError("number questions need a number")
                if self.number:  # a wide tolerance would accept wrong results
                    self.tolerance = min(self.tolerance, abs(self.number) * MAX_TOLERANCE)
            return self
        if len(self.options) < 2 or len({o.casefold() for o in self.options}) != len(self.options):
            raise ValueError("choice questions need at least two different options")
        if len(self.option_notes) != len(self.options):
            self.option_notes = []  # a note on the wrong option would mislead, no note is fine
        self.correct = sorted(set(self.correct))
        if not self.correct or self.correct[0] < 0 or self.correct[-1] >= len(self.options):
            raise ValueError("correct must point at existing options")
        if self.kind in ONE_OPTION and len(self.correct) != 1:
            raise ValueError("this kind of question has exactly one correct option")
        if self.kind == "truefalse" and len(self.options) != 2:
            raise ValueError("true or false questions have two options")
        if self.kind == "multiple" and len(self.correct) == len(self.options):
            raise ValueError("multiple questions need at least one wrong option")
        return self


class Grade(BaseModel):
    """Correctness from 0 to 1. None means that it could not be graded."""

    correctness: float | None
    feedback: str = ""
    missing: list[str] = Field(default_factory=list)
