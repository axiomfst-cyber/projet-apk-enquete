import os
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-never-use-in-production-123456789")
os.environ.setdefault("ADMIN_BOOTSTRAP_TOKEN", "test-admin-secret-never-use-in-production-123456789")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import Base, Enumerator, SessionLocal, User, _hash_password, app, get_db


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with TestingSession() as db:
        for code in ("E1", "E2"):
            user = User(code=code, role="enumerator", password_hash=_hash_password("mot-de-passe-test-123"), active=True)
            db.add(user)
            db.flush()
            db.add(Enumerator(code=code, user_id=user.id))
        db.add(User(code="COORDINATEUR", role="coordinator", password_hash=_hash_password("mot-de-passe-coord-123"), active=True))
        db.commit()

    def override_db():
        with TestingSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def token_for(client, code="E1", password="mot-de-passe-test-123"):
    response = client.post("/api/auth/login", json={"code": code, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def survey(uid="local-uid-1", identifier="E1-001", updated="2026-01-01T12:00:00Z", version=None, status="terminee"):
    item = {"uid": uid, "id": identifier, "status": status, "createdAt": "2026-01-01T11:00:00Z",
            "updatedAt": updated, "completedAt": updated if status == "terminee" else None,
            "answers": {"q1": "Oui", "q2": "Libreville", "q3": "Akanda", "q4": "Locataire actuellement", "q10": 200000},
            "gps": {"lat": 0.4162, "lng": 9.4673, "acc": 12.5}, "segment": "Locataire", "enqNom": ""}
    if version is not None:
        item["server_version"] = version
    return item
