from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from database.deps import get_db
from models.user_model import User
from routers.dependencies import get_current_user
from schemas.sorting_guide_schema import (
    SortingGuideRead,
    SubmitAnswerRequest,
    SubmitAnswerResponse,
)
from services.sorting_guide_service import (
    AnswerNotFoundError,
    DailyLimitReachedError,
    NotCurrentQuestionError,
    QuestionAlreadyAnsweredError,
    QuestionNotFoundError,
    SortingGuideService,
)

router = APIRouter(prefix="/sorting-guide", tags=["sorting-guide"])


@router.get("", response_model=SortingGuideRead)
def get_sorting_guide(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SortingGuideRead:
    return SortingGuideService(db).get_state(current_user)


@router.post(
    "/questions/{question_id}/answer",
    response_model=SubmitAnswerResponse,
)
def answer_question(
    question_id: UUID,
    payload: SubmitAnswerRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SubmitAnswerResponse:
    try:
        return SortingGuideService(db).submit_answer(
            current_user, question_id, payload.answer_id
        )
    except QuestionNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cette question n'existe pas.",
        )
    except AnswerNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cette réponse ne correspond pas à la question.",
        )
    except QuestionAlreadyAnsweredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Vous avez déjà répondu à cette question.",
        )
    except NotCurrentQuestionError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cette question n'est pas encore disponible.",
        )
    except DailyLimitReachedError:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Vous avez déjà répondu au conseil du jour. Revenez demain !",
        )
