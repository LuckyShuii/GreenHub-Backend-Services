from datetime import date
from uuid import UUID

from pydantic import BaseModel


class GuideAnswerRead(BaseModel):
    id: UUID
    body: str


class GuideQuestionRead(BaseModel):
    """Question ouverte : la bonne reponse n'est jamais exposee avant la soumission."""

    id: UUID
    number: int
    question: str
    answers: list[GuideAnswerRead]


class AnsweredQuestionRead(BaseModel):
    id: UUID
    number: int
    question: str
    comment: str | None
    is_correct: bool


class SortingGuideRead(BaseModel):
    department: int | None
    answered: list[AnsweredQuestionRead]
    current: GuideQuestionRead | None
    next_available_on: date | None
    remaining: int


class SubmitAnswerRequest(BaseModel):
    answer_id: UUID


class SubmitAnswerResponse(BaseModel):
    is_correct: bool
    correct_answer_id: UUID
    points_awarded: int
    state: SortingGuideRead
