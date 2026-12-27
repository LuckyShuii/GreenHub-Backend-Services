import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from models.question_model import Question
from models.user_model import User
from repositories.sorting_guide_repository import AnsweredQuestion, SortingGuideRepository
from schemas.sorting_guide_schema import (
    AnsweredQuestionRead,
    GuideAnswerRead,
    GuideQuestionRead,
    SortingGuideRead,
    SubmitAnswerResponse,
)


class QuestionNotFoundError(Exception):
    """La question demandee n'existe pas."""


class AnswerNotFoundError(Exception):
    """La reponse ne fait pas partie des choix de la question."""


class QuestionAlreadyAnsweredError(Exception):
    """L'utilisateur a deja repondu a cette question."""


class DailyLimitReachedError(Exception):
    """Une question a deja ete repondue aujourd'hui."""


class NotCurrentQuestionError(Exception):
    """La question n'est pas la prochaine du parcours de l'utilisateur."""


def department_from_postal_code(postal_code: str | None) -> int | None:
    if postal_code is None or len(postal_code) != 5 or not postal_code.isdigit():
        return None
    # Outre-mer : le departement tient sur trois chiffres (971, 974, 988...).
    prefix_length = 3 if postal_code.startswith(("97", "98")) else 2
    return int(postal_code[:prefix_length])


@dataclass(frozen=True)
class _Progress:
    department: int | None
    answered: list[AnsweredQuestion]
    pending: list[Question]
    today: date
    answered_today: bool

    @property
    def current(self) -> Question | None:
        if self.answered_today or not self.pending:
            return None
        return self.pending[0]


class SortingGuideService:
    def __init__(self, db: Session):
        self._repository = SortingGuideRepository(db)

    def get_state(self, user: User) -> SortingGuideRead:
        return self._to_state(self._progress(user))

    def submit_answer(
        self, user: User, question_id: uuid.UUID, answer_id: uuid.UUID
    ) -> SubmitAnswerResponse:
        self._repository.lock_user(user.id)
        question = self._repository.get_question(question_id)
        if question is None:
            raise QuestionNotFoundError()
        answer = next((a for a in question.answers if a.id == answer_id), None)
        if answer is None:
            raise AnswerNotFoundError()

        progress = self._progress(user)
        if any(item.question.id == question.id for item in progress.answered):
            raise QuestionAlreadyAnsweredError()
        if progress.answered_today:
            raise DailyLimitReachedError()
        current = progress.current
        if current is None or current.id != question.id:
            raise NotCurrentQuestionError()

        correct_answer = next((a for a in question.answers if a.is_correct), answer)
        self._repository.record_answer(user.id, answer)
        return SubmitAnswerResponse(
            is_correct=answer.is_correct,
            correct_answer_id=correct_answer.id,
            points_awarded=answer.points if answer.is_correct else 0,
            state=self.get_state(user),
        )

    def _progress(self, user: User) -> _Progress:
        department = department_from_postal_code(user.postal_code)
        answered = self._repository.list_answered(user.id)
        answered_ids = {item.question.id for item in answered}
        today = self._repository.today()
        last_answer_day = self._repository.last_answer_day(user.id)
        return _Progress(
            department=department,
            answered=answered,
            pending=[
                question
                for question in self._repository.list_available(department)
                if question.id not in answered_ids
            ],
            today=today,
            answered_today=last_answer_day is not None and last_answer_day >= today,
        )

    def _to_state(self, progress: _Progress) -> SortingGuideRead:
        current = progress.current
        waiting = progress.answered_today and bool(progress.pending)
        return SortingGuideRead(
            department=progress.department,
            answered=[
                _to_answered(item, number)
                for number, item in enumerate(progress.answered, start=1)
            ],
            current=(
                None
                if current is None
                else GuideQuestionRead(
                    id=current.id,
                    number=len(progress.answered) + 1,
                    question=current.question,
                    answers=[GuideAnswerRead(id=a.id, body=a.body) for a in current.answers],
                )
            ),
            next_available_on=progress.today + timedelta(days=1) if waiting else None,
            remaining=len(progress.pending),
        )


def _to_answered(item: AnsweredQuestion, number: int) -> AnsweredQuestionRead:
    comment = item.answer.comment or next(
        (a.comment for a in item.question.answers if a.comment), None
    )
    return AnsweredQuestionRead(
        id=item.question.id,
        number=number,
        question=item.question.question,
        comment=comment,
        is_correct=item.answer.is_correct,
    )
