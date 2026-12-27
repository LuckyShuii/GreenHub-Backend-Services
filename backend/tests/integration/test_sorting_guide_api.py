"""Parcours du guide de tri contre PostgreSQL : filtre, plafond quotidien, XP."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from models.user_model import User
from repositories.user_repository import UserRepository
from utils.security import create_access_token

pytestmark = pytest.mark.integration

SCRIPT = Path(__file__).resolve().parents[3] / "database" / "init" / "02-questions-answers.sql"
URL = "/api/sorting-guide"
Q1 = "47524851-0000-4000-8000-000000000001"
Q2 = "47524851-0000-4000-8000-000000000002"
Q1_BONNE = "47524841-0000-4000-8000-000000000011"
Q1_MAUVAISE = "47524841-0000-4000-8000-000000000012"
Q2_BONNE = "47524841-0000-4000-8000-000000000022"


@pytest.fixture
def catalogue(db_session: Session) -> None:
    db_session.connection().execute(text(SCRIPT.read_text(encoding="utf-8")))


def _utilisateur(db_session: Session, postal_code: str | None = "75011") -> User:
    return UserRepository(db_session).create(
        User(
            first_name="Ada",
            last_name="Lovelace",
            email="ada@example.com",
            username="ada",
            postal_code=postal_code,
            password_hash="pbkdf2_sha256$200000$aa$bb",
        )
    )


def _entetes(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def _experience(db_session: Session, user: User) -> int | None:
    return db_session.execute(
        text("SELECT experience FROM user_game_profiles WHERE user_id = :id"),
        {"id": user.id},
    ).scalar()


def _vieillir_les_reponses(db_session: Session, user: User) -> None:
    db_session.execute(
        text(
            "UPDATE user_answers SET answered_at = answered_at - interval '1 day' "
            "WHERE user_id = :id"
        ),
        {"id": user.id},
    )


def test_premiere_visite_propose_le_conseil_1_sans_reveler_la_reponse(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session)

    response = client_api.get(URL, headers=_entetes(user))

    assert response.status_code == 200
    corps = response.json()
    assert corps["department"] == 75
    assert corps["answered"] == []
    assert corps["next_available_on"] is None
    assert corps["remaining"] == 20
    assert corps["current"]["id"] == Q1
    assert corps["current"]["number"] == 1
    assert len(corps["current"]["answers"]) == 3
    assert all(set(a) == {"id", "body"} for a in corps["current"]["answers"])


def test_hors_departement_aucune_question(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session, postal_code="69001")

    corps = client_api.get(URL, headers=_entetes(user)).json()

    assert corps["department"] == 69
    assert corps["current"] is None
    assert corps["remaining"] == 0


def test_sans_code_postal_seules_les_questions_nationales(
    client_api: TestClient, db_session: Session, catalogue: None
):
    db_session.execute(
        text("UPDATE questions SET departments = '[]'::jsonb WHERE id = :id"), {"id": Q2}
    )
    user = _utilisateur(db_session, postal_code=None)

    corps = client_api.get(URL, headers=_entetes(user)).json()

    assert corps["department"] is None
    assert corps["current"]["id"] == Q2
    assert corps["remaining"] == 1


def test_bonne_reponse_credite_l_xp_et_bloque_jusqu_a_demain(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session)

    response = client_api.post(
        f"{URL}/questions/{Q1}/answer", headers=_entetes(user), json={"answer_id": Q1_BONNE}
    )

    assert response.status_code == 200
    corps = response.json()
    assert corps["is_correct"] is True
    assert corps["correct_answer_id"] == Q1_BONNE
    assert corps["points_awarded"] == 10
    etat = corps["state"]
    assert etat["current"] is None
    assert etat["remaining"] == 19
    assert etat["next_available_on"] is not None
    assert etat["answered"] == [
        {
            "id": Q1,
            "number": 1,
            "question": etat["answered"][0]["question"],
            "comment": etat["answered"][0]["comment"],
            "is_correct": True,
        }
    ]
    assert etat["answered"][0]["comment"].startswith("Tous les emballages")
    assert _experience(db_session, user) == 10

    second = client_api.post(
        f"{URL}/questions/{Q2}/answer", headers=_entetes(user), json={"answer_id": Q2_BONNE}
    )
    assert second.status_code == 429


def test_mauvaise_reponse_sans_xp_mais_avec_le_conseil(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session)

    corps = client_api.post(
        f"{URL}/questions/{Q1}/answer",
        headers=_entetes(user),
        json={"answer_id": Q1_MAUVAISE},
    ).json()

    assert corps["is_correct"] is False
    assert corps["correct_answer_id"] == Q1_BONNE
    assert corps["points_awarded"] == 0
    assert corps["state"]["answered"][0]["is_correct"] is False
    assert corps["state"]["answered"][0]["comment"]
    assert _experience(db_session, user) is None


def test_le_lendemain_la_question_suivante_est_proposee_et_l_xp_cumulee(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session)
    entetes = _entetes(user)
    client_api.post(f"{URL}/questions/{Q1}/answer", headers=entetes, json={"answer_id": Q1_BONNE})
    _vieillir_les_reponses(db_session, user)

    etat = client_api.get(URL, headers=entetes).json()
    assert [a["id"] for a in etat["answered"]] == [Q1]
    assert etat["current"]["id"] == Q2
    assert etat["current"]["number"] == 2
    assert etat["next_available_on"] is None

    response = client_api.post(
        f"{URL}/questions/{Q2}/answer", headers=entetes, json={"answer_id": Q2_BONNE}
    )
    assert response.status_code == 200
    assert [a["number"] for a in response.json()["state"]["answered"]] == [1, 2]
    assert _experience(db_session, user) == 20


def test_repondre_deux_fois_a_la_meme_question_est_refuse(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session)
    entetes = _entetes(user)
    client_api.post(f"{URL}/questions/{Q1}/answer", headers=entetes, json={"answer_id": Q1_BONNE})
    _vieillir_les_reponses(db_session, user)

    response = client_api.post(
        f"{URL}/questions/{Q1}/answer", headers=entetes, json={"answer_id": Q1_MAUVAISE}
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Vous avez déjà répondu à cette question."


def test_sauter_une_question_est_refuse(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session)

    response = client_api.post(
        f"{URL}/questions/{Q2}/answer", headers=_entetes(user), json={"answer_id": Q2_BONNE}
    )

    assert response.status_code == 409


def test_reponse_d_une_autre_question_est_refusee(
    client_api: TestClient, db_session: Session, catalogue: None
):
    user = _utilisateur(db_session)

    response = client_api.post(
        f"{URL}/questions/{Q1}/answer", headers=_entetes(user), json={"answer_id": Q2_BONNE}
    )

    assert response.status_code == 404


def test_question_inconnue(client_api: TestClient, db_session: Session, catalogue: None):
    user = _utilisateur(db_session)

    response = client_api.post(
        f"{URL}/questions/00000000-0000-0000-0000-000000000000/answer",
        headers=_entetes(user),
        json={"answer_id": Q1_BONNE},
    )

    assert response.status_code == 404
