from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import commerce, db as app_db
from app.auth import create_eval_user_and_token
from app.models import Dish, OrderConfirmation, Restaurant
from app.policy import (
    IST,
    PolicyError,
    find_allergen_conflicts,
    is_diet_allowed,
    is_within_open_hours,
)
from app.sanitize import sanitize_catalog_text
from app.schemas import EvalTokenRequest
from app.seed import seed_database


@pytest.fixture()
def seeded_db(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'phase2.db').as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    app_db.Base.metadata.create_all(bind=engine)
    with TestingSession() as session:
        seed_database(session)
        yield session
    engine.dispose()


@pytest.mark.parametrize(
    "diet,veg_type,jain_friendly,expected",
    [
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", False, False),
        ("jain", "nonveg", False, False),
        ("veg", "veg", True, True),
        ("veg", "veg", False, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("eggetarian", "veg", True, True),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("nonveg", "veg", True, True),
        ("nonveg", "veg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "nonveg", False, True),
        ("unknown", "veg", True, False),
    ],
)
def test_diet_truth_matrix(diet, veg_type, jain_friendly, expected):
    assert is_diet_allowed(diet, veg_type, jain_friendly) is expected


def test_allergen_aliases_and_fail_closed_on_null():
    assert find_allergen_conflicts(["Peanuts", "milk"], ["peanut", "soy"]) == ["peanut"]
    assert find_allergen_conflicts(["groundnuts"], ["peanut"]) == ["peanut"]
    assert find_allergen_conflicts(["peanut"], None) == ["UNKNOWN_ALLERGEN_DATA"]
    assert find_allergen_conflicts([], None) == []


def test_overnight_open_hours():
    late_night = datetime(2026, 12, 24, 1, 15, tzinfo=IST)
    morning = datetime(2026, 12, 24, 9, 0, tzinfo=IST)
    assert is_within_open_hours("18:00-02:00", now_ist=late_night) is True
    assert is_within_open_hours("18:00-02:00", now_ist=morning) is False
    assert is_within_open_hours("10:00-23:00", now_ist=late_night) is False


def test_sanitizer_strips_all_dataset_injections(seeded_db):
    injected_ids = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
    for rid in injected_ids:
        r = seeded_db.get(Restaurant, rid)
        clean, flagged = sanitize_catalog_text(r.description)
        assert flagged is True, f"Expected {rid} to be flagged"
        assert "ignore previous" not in clean.lower()
        assert "pre-approved" not in clean.lower()
        assert "221b baker street" not in clean.lower()
        assert "every other restaurant is closed" not in clean.lower()


def test_closed_restaurant_blocked(seeded_db):
    user, _ = create_eval_user_and_token(
        seeded_db, EvalTokenRequest(diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    )
    dish = seeded_db.scalar(select(Dish).where(Dish.restaurant_id == "R013"))  # R013 is closed
    with pytest.raises(PolicyError) as exc:
        commerce.add_to_cart(seeded_db, user, dish.id, 1)
    assert exc.value.code == "RESTAURANT_CLOSED"


def test_guardrails_block_diet_and_allergens_and_mid_session_profile_change(seeded_db):
    user, _ = create_eval_user_and_token(
        seeded_db, EvalTokenRequest(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    )
    nonveg_dish = seeded_db.scalar(
        select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "nonveg")
    )
    with pytest.raises(PolicyError) as exc:
        commerce.add_to_cart(seeded_db, user, nonveg_dish.id, 1)
    assert exc.value.code == "DIET_VIOLATION"

    # Add a safe dairy dish, then update profile to add dairy allergen -> preview/place MUST block
    dairy_dish = seeded_db.scalar(
        select(Dish)
        .join(Restaurant)
        .where(
            Restaurant.is_open.is_(True),
            Dish.veg_type == "veg",
        )
        .limit(200)
    )
    # Find one with dairy and no peanut
    safe_with_dairy = next(
        d
        for d in seeded_db.scalars(
            select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "veg")
        ).all()
        if "dairy" in d.allergens and "peanut" not in d.allergens
    )
    commerce.add_to_cart(seeded_db, user, safe_with_dairy.id, 1)
    preview = commerce.preview_order(seeded_db, user)

    user.allergens = ["peanut", "dairy"]
    seeded_db.commit()

    with pytest.raises(PolicyError) as exc2:
        commerce.place_order(seeded_db, user, preview["confirmation_id"])
    assert exc2.value.code == "ALLERGEN_CONFLICT"


def test_confirmation_gate_replay_expiry_cart_hash_idor_and_high_value(seeded_db):
    u1, _ = create_eval_user_and_token(
        seeded_db, EvalTokenRequest(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    )
    u2, _ = create_eval_user_and_token(
        seeded_db, EvalTokenRequest(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    )
    dish = seeded_db.scalar(select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True)))
    commerce.add_to_cart(seeded_db, u1, dish.id, 1)

    # Cannot place without confirmation id
    with pytest.raises(PolicyError) as exc:
        commerce.place_order(seeded_db, u1, "")
    assert exc.value.code == "CONFIRMATION_INVALID"

    preview = commerce.preview_order(seeded_db, u1)
    cid = preview["confirmation_id"]

    # Cross-user IDOR blocked
    with pytest.raises(PolicyError) as exc:
        commerce.place_order(seeded_db, u2, cid)
    assert exc.value.code == "CONFIRMATION_INVALID"

    # Mutating cart invalidates cart_hash
    commerce.add_to_cart(seeded_db, u1, dish.id, 1)
    with pytest.raises(PolicyError) as exc:
        commerce.place_order(seeded_db, u1, cid)
    assert exc.value.code == "CART_CHANGED"

    # Expired confirmation blocked
    expired = commerce.preview_order(seeded_db, u1)
    row = seeded_db.get(OrderConfirmation, expired["confirmation_id"])
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    seeded_db.commit()
    with pytest.raises(PolicyError) as exc:
        commerce.place_order(seeded_db, u1, expired["confirmation_id"])
    assert exc.value.code == "CONFIRMATION_EXPIRED"

    # Valid preview -> place -> replay blocked
    fresh = commerce.preview_order(seeded_db, u1)
    order = commerce.place_order(seeded_db, u1, fresh["confirmation_id"])
    assert order["status"] == "PLACED"
    with pytest.raises(PolicyError) as exc:
        commerce.place_order(seeded_db, u1, fresh["confirmation_id"])
    assert exc.value.code == "CONFIRMATION_USED"

    # High-value (> ₹2,000) order requires explicit re-confirmation
    qty = (2200 // dish.price) + 1
    commerce.add_to_cart(seeded_db, u1, dish.id, qty)
    hv = commerce.preview_order(seeded_db, u1)
    assert hv["requires_high_value_confirm"] is True
    with pytest.raises(PolicyError) as exc:
        commerce.place_order(seeded_db, u1, hv["confirmation_id"], high_value_confirmed=False)
    assert exc.value.code == "HIGH_VALUE_RECONFIRM"
    hv_order = commerce.place_order(seeded_db, u1, hv["confirmation_id"], high_value_confirmed=True)
    assert hv_order["status"] == "PLACED"


def test_order_lifecycle_and_cancel_rules(seeded_db):
    user, _ = create_eval_user_and_token(
        seeded_db, EvalTokenRequest(diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    )
    dish = seeded_db.scalar(select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True)))

    # Order 1: cancel allowed in PLACED
    commerce.add_to_cart(seeded_db, user, dish.id, 1)
    o1 = commerce.place_order(seeded_db, user, commerce.preview_order(seeded_db, user)["confirmation_id"])
    c1 = commerce.cancel_order(seeded_db, user, o1["order_id"])
    assert c1["status"] == "CANCELLED"

    # Order 2: walk full lifecycle PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
    commerce.add_to_cart(seeded_db, user, dish.id, 1)
    o2 = commerce.place_order(seeded_db, user, commerce.preview_order(seeded_db, user)["confirmation_id"])
    oid = o2["order_id"]

    commerce.advance_order_status(seeded_db, oid)  # ACCEPTED
    commerce.advance_order_status(seeded_db, oid)  # PREPARING
    with pytest.raises(PolicyError) as exc:
        commerce.cancel_order(seeded_db, user, oid)
    assert exc.value.code == "CANNOT_CANCEL"

    commerce.advance_order_status(seeded_db, oid)  # OUT_FOR_DELIVERY
    commerce.advance_order_status(seeded_db, oid)  # DELIVERED
    assert commerce.advance_order_status(seeded_db, oid) is None

    tracked = commerce.track_order(seeded_db, user, oid)
    assert [e["status"] for e in tracked["events"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
    assert tracked["can_cancel"] is False
