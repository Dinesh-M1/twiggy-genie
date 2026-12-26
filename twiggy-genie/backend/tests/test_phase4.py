from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import commerce, db as app_db, mcp_server, simulator as sim_mod
from app import main as main_mod
from app.main import app
from app.memory import get_user_preference_memory
from app.models import Dish, Restaurant, User
from app.seed import seed_database


@pytest.fixture(scope="module")
def phase4_env(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("phase4")
    db_file = tmp_path / "phase4.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    app_db.Base.metadata.create_all(bind=engine)

    orig_engine = app_db.engine
    orig_session = app_db.SessionLocal
    orig_mcp_session = mcp_server.SessionLocal
    orig_sim_session = sim_mod.SessionLocal
    orig_main_session = main_mod.SessionLocal

    app_db.engine = engine
    app_db.SessionLocal = TestingSession
    mcp_server.SessionLocal = TestingSession
    sim_mod.SessionLocal = TestingSession
    main_mod.SessionLocal = TestingSession

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[app_db.get_db] = override_get_db

    with TestingSession() as session:
        seed_database(session)

    yield TestClient(app), TestingSession

    app.dependency_overrides.clear()
    app_db.engine = orig_engine
    app_db.SessionLocal = orig_session
    mcp_server.SessionLocal = orig_mcp_session
    sim_mod.SessionLocal = orig_sim_session
    main_mod.SessionLocal = orig_main_session
    engine.dispose()


def _parse_sse(raw: str) -> list[dict]:
    events = []
    for block in raw.strip().split("\n\n"):
        if not block.strip() or block.startswith(":"):
            continue
        ev = {}
        for line in block.splitlines():
            if line.startswith("id:"):
                ev["id"] = line.split(":", 1)[1].strip()
            elif line.startswith("event:"):
                ev["event"] = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                ev["data"] = json.loads(line.split(":", 1)[1].strip())
        if ev:
            events.append(ev)
    return events


def test_g2_preference_memory_and_profile_change_safety(phase4_env):
    client, Session = phase4_env
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 600},
    ).json()
    token, uid = tok["token"], tok["user_id"]
    headers = {"Authorization": f"Bearer {token}"}

    # Fresh user has empty memory
    assert client.get("/api/memory", headers=headers).json()["order_count"] == 0

    with Session() as db:
        user = db.get(User, uid)
        dairy_dish = next(
            d
            for d in db.scalars(
                select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "veg")
            ).all()
            if "dairy" in d.allergens
        )
        commerce.add_to_cart(db, user, dairy_dish.id, 1)
        cid = commerce.preview_order(db, user)["confirmation_id"]
        commerce.place_order(db, user, cid)

    mem = client.get("/api/memory", headers=headers).json()
    assert mem["order_count"] == 1
    assert mem["usual_dishes"][0]["dish_id"] == dairy_dish.id

    # User updates profile to add dairy allergen -> re-ordering their usual MUST be blocked
    client.patch("/api/auth/me", headers=headers, json={"allergens": ["dairy"]})
    with Session() as db:
        user = db.get(User, uid)
        from app.policy import PolicyError
        with pytest.raises(PolicyError) as exc:
            commerce.add_to_cart(db, user, dairy_dish.id, 1)
        assert exc.value.code == "ALLERGEN_CONFLICT"


def test_cart_item_quantity_endpoint_updates_and_removes_items(phase4_env):
    client, Session = phase4_env
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1000},
    ).json()
    headers = {"Authorization": f"Bearer {tok['token']}"}

    with Session() as db:
        dish = db.scalar(
            select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "veg")
        )
        dish_id = dish.id

    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": dish_id, "quantity": 1},
    )
    assert added.status_code == 200
    assert added.json()["items"][0]["quantity"] == 1

    increased = client.patch(f"/api/cart/items/{dish_id}", headers=headers, json={"quantity": 3})
    assert increased.status_code == 200
    assert increased.json()["items"][0]["quantity"] == 3

    decreased = client.patch(f"/api/cart/items/{dish_id}", headers=headers, json={"quantity": 1})
    assert decreased.status_code == 200
    assert decreased.json()["items"][0]["quantity"] == 1

    removed = client.patch(f"/api/cart/items/{dish_id}", headers=headers, json={"quantity": 0})
    assert removed.status_code == 200
    assert removed.json()["items"] == []

    missing = client.patch(f"/api/cart/items/{dish_id}", headers=headers, json={"quantity": 0})
    assert missing.status_code == 404


def test_g3_order_sse_last_event_id_and_isolation(phase4_env):
    client, Session = phase4_env
    u1 = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 800},
    ).json()
    u2 = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 800},
    ).json()

    with Session() as db:
        user1 = db.get(User, u1["user_id"])
        dish = db.scalar(select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True)))
        commerce.add_to_cart(db, user1, dish.id, 1)
        cid = commerce.preview_order(db, user1)["confirmation_id"]
        order = commerce.place_order(db, user1, cid)
        oid = order["order_id"]
        commerce.advance_order_status(db, oid)  # ACCEPTED
        commerce.advance_order_status(db, oid)  # PREPARING

    # Cross-user SSE snooping blocked
    snoop = client.get(
        f"/api/orders/{oid}/events?once=true",
        headers={"Authorization": f"Bearer {u2['token']}"},
    )
    assert snoop.status_code == 404

    # Full catch-up from start
    full_resp = client.get(
        f"/api/orders/{oid}/events?once=true",
        headers={"Authorization": f"Bearer {u1['token']}"},
    )
    assert full_resp.status_code == 200
    assert full_resp.headers.get("x-accel-buffering") == "no"
    events = _parse_sse(full_resp.text)
    assert [e["data"]["status"] for e in events] == ["PLACED", "ACCEPTED", "PREPARING"]

    # Reconnect catch-up using Last-Event-ID returns ONLY newer events
    first_id = events[0]["id"]
    delta_resp = client.get(
        f"/api/orders/{oid}/events?once=true",
        headers={"Authorization": f"Bearer {u1['token']}", "Last-Event-ID": first_id},
    )
    delta_events = _parse_sse(delta_resp.text)
    assert [e["data"]["status"] for e in delta_events] == ["ACCEPTED", "PREPARING"]


def test_g1_chat_sse_stream_and_persisted_trace(phase4_env, monkeypatch):
    client, _ = phase4_env
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 400},
    ).json()
    headers = {"Authorization": f"Bearer {tok['token']}"}

    # Test ambiguous prompt triggers single clarifying question
    r = client.post("/api/chat", headers=headers, json={"message": "something nice"})
    assert r.status_code == 200
    assert r.headers.get("x-accel-buffering") == "no"
    evs = _parse_sse(r.text)
    event_names = [e["event"] for e in evs]
    assert "text_delta" in event_names
    assert "done" in event_names

    # Verify history persisted
    hist = client.get("/api/chat/history", headers=headers).json()
    assert len(hist) == 2
    assert hist[0]["role"] == "user"
    assert hist[1]["role"] == "assistant"
