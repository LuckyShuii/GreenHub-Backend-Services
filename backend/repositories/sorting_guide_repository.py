import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from models.answer_model import Answer
from models.question_model import Question
from models.user_answer_model import UserAnswer
from models.user_game_profile_model import UserGameProfile
from models.user_model import User

# Le quotidien du questionnaire suit le calendrier francais, quel que soit le fuseau serveur.
GUIDE_TIMEZONE = "Europe/Paris"


@dataclass(frozen=True)
class AnsweredQuestion:
    question: Question
    answer: Answer


class SortingGuideRepository:
    def __init__(self, db: Session):
        self.db = db

    def today(self) -> date:
        return self.db.execute(
            text("SELECT (now() AT TIME ZONE :tz)::date"), {"tz": GUIDE_TIMEZONE}
        ).scalar_one()

    def lock_user(self, user_id: uuid.UUID) -> None:
        # Serialise les reponses d'un meme utilisateur : pas de double reponse concurrente.
        self.db.execute(select(User.id).where(User.id == user_id).with_for_update())

    def get_question(self, question_id: uuid.UUID) -> Question | None:
        return self.db.get(Question, question_id)

    def list_answered(self, user_id: uuid.UUID) -> list[AnsweredQuestion]:
        rows = self.db.execute(
            select(Question, Answer)
            .join(Answer, Answer.question_id == Question.id)
            .join(UserAnswer, UserAnswer.answer_id == Answer.id)
            .where(UserAnswer.user_id == user_id)
            .order_by(UserAnswer.answered_at, Question.id)
        ).all()
        return [AnsweredQuestion(question=row[0], answer=row[1]) for row in rows]

    def list_available(self, department: int | None) -> list[Question]:
        national = func.jsonb_array_length(Question.departments) == 0
        condition = (
            national
            if department is None
            else or_(national, Question.departments.contains([department]))
        )
        return list(
            self.db.scalars(select(Question).where(condition).order_by(Question.id)).all()
        )

    def last_answer_day(self, user_id: uuid.UUID) -> date | None:
        return self.db.execute(
            select(
                func.max(func.date(func.timezone(GUIDE_TIMEZONE, UserAnswer.answered_at)))
            ).where(UserAnswer.user_id == user_id)
        ).scalar_one()

    def record_answer(self, user_id: uuid.UUID, answer: Answer) -> None:
        self.db.add(UserAnswer(user_id=user_id, answer_id=answer.id))
        if answer.is_correct and answer.points > 0:
            statement = insert(UserGameProfile).values(
                user_id=user_id, experience=answer.points
            )
            self.db.execute(
                statement.on_conflict_do_update(
                    constraint="uq_ugp_user_id",
                    set_={
                        "experience": UserGameProfile.experience
                        + statement.excluded.experience
                    },
                )
            )
        self.db.commit()
