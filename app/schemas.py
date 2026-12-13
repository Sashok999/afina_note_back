from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

Kind = Literal["notes", "slides", "audio"]
Mode = Literal["sources", "extended"]
Text = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=6000, pattern=r"^[^\x00]+$"
    ),
]
Title = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=90, pattern=r"^[^\x00]+$"
    ),
]
Index = Annotated[int, Field(strict=True, ge=0, le=3)]


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class Account(BaseModel):
    email: str


class Rename(BaseModel):
    name: Title


class Progress(BaseModel):
    step: int = Field(strict=True, ge=0, le=4)
    answer: Index | None = None


class Ask(BaseModel):
    requestId: UUID
    question: Text = Field(max_length=1000)
    mode: Mode


class Analysis(BaseModel):
    title: Title
    summary: Text
    topics: list[Title] = Field(min_length=1, max_length=8)
    concepts: list[Text] = Field(min_length=1, max_length=20)


class Question(BaseModel):
    q: Text
    options: list[Text] = Field(min_length=4, max_length=4)
    topic: int = Field(strict=True, ge=0, le=7)


class Review(Question):
    correct: Index
    why: Text


def unique(items):
    return len({" ".join(s.casefold().split()).strip(" .?!") for s in items}) == len(
        items
    )


class GeneratedQuestion(BaseModel):
    q: Text
    answer: Text
    why: Text
    wrong: list[Text] = Field(min_length=3, max_length=3)
    topic: int = Field(strict=True, ge=0, le=7)


class Quiz(BaseModel):
    questions: list[GeneratedQuestion] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def check_questions(self):
        if not unique([q.q for q in self.questions]) or any(
            not unique([q.answer, *q.wrong]) for q in self.questions
        ):
            raise ValueError("Повтор вопроса или варианта")
        return self


class Section(BaseModel):
    title: Text
    text: Text
    points: list[Text] = Field(min_length=1, max_length=8)


class Outline(BaseModel):
    sections: list[Section] = Field(min_length=1, max_length=12)


class Lecture(BaseModel):
    script: list[Text] = Field(min_length=3, max_length=6)


class Reply(BaseModel):
    sources: Text
    extra: str = Field(default="", max_length=4000, pattern=r"^[^\x00]*$")

    @model_validator(mode="after")
    def check_content(self):
        for value in (self.sources, self.extra):
            if value and not any(c.isalnum() for c in value):
                raise ValueError("Нужен содержательный ответ словами, без многоточий.")
        return self


class Digest(BaseModel):
    summary: Text = Field(max_length=1800)


class Result(BaseModel):
    score: int
    weak: list[str]
    review: list[Review]


class State(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    state: Literal["queued", "processing", "ready", "error"]
    error: str | None


class ChatItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    question: str
    answer: str | None
    mode: Mode
    requestId: str = Field(validation_alias="request_id")


class Content(BaseModel):
    sections: list[Section] = []
    script: list[str] = []
    audioUrl: str | None = None


class Card(BaseModel):
    id: str
    processing: bool
    name: str
    created: int
    updated: int
    status: str


class Snapshot(Card):
    sources: list[str]
    analysis: Analysis | None
    questions: list[Question] | None
    answers: list[int]
    step: int
    result: Result | None
    materials: dict[Kind, Content]
    tasks: dict[str, State]
    messages: list[ChatItem]
    mode: Mode
