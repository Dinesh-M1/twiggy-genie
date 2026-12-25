from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

# Configure an isolated SQLite DB before importing app modules
os.environ["DATABASE_URL"] = "sqlite:///./test_phase1.db"

from app import auth, db as app_db
from app.main import app
from app.models import AuthToken, Dish, Restaurant, User
from app.seed import seed_database


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "phase1.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    app_db.Base.metadata.create_all(bind=engine)

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[app_db.get_db] = override_get_db
    with TestingSession() as session:
        yield session
    app.dependency_overrides.clear()
    engine.dispose()


def test_seed_is_idempotent_and_preserves_ids(db_session):
    first = seed_database(db_session)
    second = seed_database(db_session)

    assert first == {"restaurants": 120, "dishes": 3000}
    assert second == {"restaurants": 120, "dishes": 3000}
    assert db_session.scalar(select(func.count()).select_from(Restaurant)) == 120
    assert db_session.scalar(select(func.count()).select_from(Dish)) == 3000

    assert db_session.get(Restaurant, "R001") is not None
    assert db_session.get(Dish, "D0001") is not None
    closed_count = db_session.scalar(select(func.count()).select_from(Restaurant).where(Restaurant.is_open.is_(False)))
    assert closed_count == 9
    zero_spice = db_session.scalar(select(func.count()).select_from(Dish).where(Dish.spice_level == 0))
    assert zero_spice == 430


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_token_supports_all_four_diets_and_normalizes_allergens(db_session, diet):
    client = TestClient(app)
    resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": ["Peanuts", "groundnuts", "Milk"], "city": "Bengaluru", "budget": 450},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["diet"] == diet
    assert data["allergens"] == ["dairy", "peanut"]
    assert data["budget"] == 450

    # Raw token must never be stored in plaintext
    token_row = db_session.scalar(select(AuthToken).where(AuthToken.user_id == data["user_id"]))
    assert token_row is not None
    assert token_row.token_hash != data["token"]
    assert token_row.token_hash == auth.hash_token(data["token"])

    # Bearer token resolves to the exact isolated user
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {data['token']}"})
    assert me.status_code == 200
    assert me.json()["id"] == data["user_id"]
    assert me.json()["is_eval"] is True


def test_eval_token_rejects_invalid_diet(db_session):
    client = TestClient(app)
    resp = client.post("/api/eval/token", json={"diet": "keto", "allergens": [], "city": "Delhi", "budget": 500})
    assert resp.status_code == 422


def test_signup_login_profile_update_and_auth_guards(db_session):
    client = TestClient(app)
    r = client.post(
        "/api/auth/signup",
        json={
            "email": "dinesh@example.com",
            "password": "strongpassword1",
            "name": "Dinesh",
            "address": "Indiranagar, Bengaluru",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["soy"],
            "default_budget": 600,
        },
    )
    assert r.status_code == 201
    token = r.json()["token"]

    # Duplicate signup fails
    dup = client.post(
        "/api/auth/signup",
        json={"email": "dinesh@example.com", "password": "strongpassword1"},
    )
    assert dup.status_code == 409

    # Wrong password rejected
    bad = client.post("/api/auth/login", json={"email": "dinesh@example.com", "password": "wrong"})
    assert bad.status_code == 401

    # Valid login works
    good = client.post("/api/auth/login", json={"email": "dinesh@example.com", "password": "strongpassword1"})
    assert good.status_code == 200

    # Profile patch works & normalizes allergens
    patched = client.patch(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
        json={"diet": "jain", "allergens": ["peanuts", "lactose"]},
    )
    assert patched.status_code == 200
    assert patched.json()["diet"] == "jain"
    assert patched.json()["allergens"] == ["dairy", "peanut"]

    # Missing / bad bearer token rejected
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer fake"}).status_code == 401

    # Expired token rejected
    tok_row = db_session.scalar(select(AuthToken).where(AuthToken.token_hash == auth.hash_token(token)))
    tok_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
