"""Regles du guide de tri, sans base de donnees."""

from datetime import date
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from database.deps import get_db
from main import app
from models.answer_model import Answer
from models.question_model import Question
from models.user_model import User
from repositories.sorting_guide_repository import AnsweredQuestion
from routers import dependencies as dependencies_module
from routers import sorting_guide_router as router_module
from services import sorting_guide_service as service_module
from services.sorting_guide_service import (
    AnswerNotFoundError,
    DailyLimitReachedError,
    NotCurrentQuestionError,
    QuestionAlreadyAnsweredError,
    QuestionNotFoundError,
    SortingGuideService,
    department_from_postal_code,
)
from utils.security import create_access_token

pytestmark = pytest.mark.unit

TODAY = date(2026, 11, 1)
USER = User(id=UUID("00000000-0000-0000-0000-000000000001"), postal_code="75011")


def _question(numero: int, comment: str | None = "Conseil — corps") -> Question:
    question_id = uuid4()
    answers = [
        Answer(
            id=uuid4(),
            question_id=question_id,
            body=f"Choix {i}",
            comment=comment,
            is_correct=i == 1,
            points=10 if i == 1 else 0,
        )
        for i in range(3)
    ]
    return Question(id=question_id, question=f"Question {numero}", answers=answers)


class FauxDepot:
    def __init__(self, questions: list[Question]):
        self.questions = questions
        self.answered: list[AnsweredQuestion] = []
        self.last_day: date | None = None
        self.departments: list[int | None] = []
        self.locked = False

    def today(self) -> date:
        return TODAY

    def lock_user(self, user_id: UUID) -> None:
        self.locked = True

    def get_question(self, question_id: UUID) -> Question | None:
        return next((q for q in self.questions if q.id == question_id), None)

    def list_answered(self, user_id: UUID) -> list[AnsweredQuestion]:
        return list(self.answered)

    def list_available(self, department: int | None) -> list[Question]:
        self.departments.append(department)
        return list(self.questions)

    def last_answer_day(self, user_id: UUID) -> date | None:
        return self.last_day

    def record_answer(self, user_id: UUID, answer: Answer) -> None:
        question = self.get_question(answer.question_id)
        self.answered.append(AnsweredQuestion(question=question, answer=answer))
        self.last_day = TODAY


@pytest.fixture
def depot(monkeypatch: pytest.MonkeyPatch) -> FauxDepot:
    faux = FauxDepot([_question(1), _question(2)])
    monkeypatch.setattr(service_module, "SortingGuideRepository", lambda db: faux)
    return faux


@pytest.mark.parametrize(
    ("postal_code", "attendu"),
    [
        ("75011", 75),
        ("06000", 6),
        ("97400", 974),
        ("98800", 988),
        (None, None),
        ("7501", None),
        ("75A11", None),
    ],
)
def test_departement_depuis_le_code_postal(postal_code: str | None, attendu: int | None):
    assert department_from_postal_code(postal_code) == attendu


def test_etat_initial_propose_la_premiere_question(depot: FauxDepot):
    etat = SortingGuideService(None).get_state(USER)

    assert depot.departments == [75]
    assert etat.answered == []
    assert etat.current.id == depot.questions[0].id
    assert etat.current.number == 1
    assert etat.remaining == 2
    assert etat.next_available_on is None


def test_reponse_enregistree_puis_plafond_du_jour(depot: FauxDepot):
    question = depot.questions[0]
    mauvaise = question.answers[0]

    resultat = SortingGuideService(None).submit_answer(USER, question.id, mauvaise.id)

    assert depot.locked
    assert resultat.is_correct is False
    assert resultat.correct_answer_id == question.answers[1].id
    assert resultat.points_awarded == 0
    assert resultat.state.current is None
    assert resultat.state.next_available_on == date(2026, 11, 2)
    assert resultat.state.answered[0].comment == "Conseil — corps"
    assert resultat.state.answered[0].number == 1


def test_bonne_reponse_rapporte_les_points(depot: FauxDepot):
    question = depot.questions[0]

    resultat = SortingGuideService(None).submit_answer(USER, question.id, question.answers[1].id)

    assert resultat.is_correct is True
    assert resultat.points_awarded == 10


def test_plus_de_date_d_attente_quand_tout_est_repondu(depot: FauxDepot):
    depot.questions = depot.questions[:1]
    question = depot.questions[0]

    resultat = SortingGuideService(None).submit_answer(USER, question.id, question.answers[1].id)

    assert resultat.state.remaining == 0
    assert resultat.state.next_available_on is None


def test_commentaire_de_secours_si_la_reponse_n_en_a_pas(depot: FauxDepot):
    question = depot.questions[0]
    question.answers[0].comment = None

    resultat = SortingGuideService(None).submit_answer(USER, question.id, question.answers[0].id)

    assert resultat.state.answered[0].comment == "Conseil — corps"


@pytest.mark.parametrize(
    ("preparer", "erreur"),
    [
        (lambda d: (uuid4(), d.questions[0].answers[0].id), QuestionNotFoundError),
        (lambda d: (d.questions[0].id, uuid4()), AnswerNotFoundError),
        (lambda d: (d.questions[1].id, d.questions[1].answers[0].id), NotCurrentQuestionError),
    ],
)
def test_soumissions_invalides(depot: FauxDepot, preparer, erreur):
    question_id, answer_id = preparer(depot)

    with pytest.raises(erreur):
        SortingGuideService(None).submit_answer(USER, question_id, answer_id)


def test_question_deja_repondue(depot: FauxDepot):
    question = depot.questions[0]
    depot.answered.append(AnsweredQuestion(question=question, answer=question.answers[0]))

    with pytest.raises(QuestionAlreadyAnsweredError):
        SortingGuideService(None).submit_answer(USER, question.id, question.answers[1].id)


def test_plafond_quotidien(depot: FauxDepot):
    question = depot.questions[0]
    depot.last_day = TODAY

    with pytest.raises(DailyLimitReachedError):
        SortingGuideService(None).submit_answer(USER, question.id, question.answers[1].id)


# --- Router -----------------------------------------------------------------


@pytest.fixture
def entetes(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    app.dependency_overrides[get_db] = lambda: None

    class FauxUserRepository:
        def __init__(self, db):
            pass

        def get(self, user_id: UUID) -> User | None:
            return USER if user_id == USER.id else None

    monkeypatch.setattr(dependencies_module, "UserRepository", FauxUserRepository)
    yield {"Authorization": f"Bearer {create_access_token(USER.id)}"}
    app.dependency_overrides.clear()


def _faux_service(monkeypatch: pytest.MonkeyPatch, **methodes) -> None:
    monkeypatch.setattr(
        router_module, "SortingGuideService", lambda db: SimpleNamespace(**methodes)
    )


def test_get_exige_une_authentification(client: TestClient):
    assert client.get("/api/sorting-guide").status_code == 401


def test_get_renvoie_l_etat(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, entetes: dict[str, str]
):
    _faux_service(
        monkeypatch,
        get_state=lambda user: {
            "department": 75,
            "answered": [],
            "current": None,
            "next_available_on": None,
            "remaining": 0,
        },
    )

    response = client.get("/api/sorting-guide", headers=entetes)

    assert response.status_code == 200
    assert response.json()["department"] == 75


@pytest.mark.parametrize(
    ("erreur", "statut"),
    [
        (QuestionNotFoundError, 404),
        (AnswerNotFoundError, 404),
        (QuestionAlreadyAnsweredError, 409),
        (NotCurrentQuestionError, 409),
        (DailyLimitReachedError, 429),
    ],
)
def test_post_traduit_les_erreurs_metier(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    entetes: dict[str, str],
    erreur: type[Exception],
    statut: int,
):
    def lever(*args):
        raise erreur()

    _faux_service(monkeypatch, submit_answer=lever)

    response = client.post(
        f"/api/sorting-guide/questions/{uuid4()}/answer",
        headers=entetes,
        json={"answer_id": str(uuid4())},
    )

    assert response.status_code == statut
    assert response.json()["detail"]


def test_post_refuse_un_corps_invalide(client: TestClient, entetes: dict[str, str]):
    response = client.post(
        f"/api/sorting-guide/questions/{uuid4()}/answer",
        headers=entetes,
        json={"answer_id": "pas-un-uuid"},
    )

    assert response.status_code == 422
