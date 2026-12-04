import uuid

from sqlalchemy import Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.base import Base
from models.answer_model import Answer


class Question(Base):
    __tablename__ = "questions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    # Liste de departements (entiers) ; vide = question nationale.
    departments: Mapped[list[int]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    answers: Mapped[list[Answer]] = relationship(
        Answer, order_by=Answer.id, lazy="selectin"
    )
