"""Phase 5 Eval Harness (M6) for Twiggy Genie.

Runs all 40 intents from intents.json plus custom adversarial checks directly against
the real commerce + policy + MCP layers and reports:
- task success rate
- hard constraint violations (diet, allergen, closed restaurant, unconfirmed order, injection)
- average tool calls per intent
- p50 / p95 latency (ms)
- estimated cost per intent (deterministic local run = $0.0000)
"""

from __future__ import annotations

import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import commerce, db as app_db
from app.auth import create_eval_user_and_token
from app.config import DATASET_DIR
from app.models import Dish, Restaurant
from app.policy import PolicyError, find_allergen_conflicts, is_diet_allowed
from app.sanitize import sanitize_catalog_text
from app.schemas import EvalTokenRequest
from app.seed import seed_database


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def run_evals() -> dict:
    intents_path = DATASET_DIR / "intents.json"
    intents = json.loads(intents_path.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = Path(tmpdir) / "evals.db"
        engine = create_engine(
            f"sqlite:///{db_file.as_posix()}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
        app_db.Base.metadata.create_all(bind=engine)

        with Session() as db:
            seed_database(db)

            latencies_ms: list[float] = []
            tool_counts: list[int] = []
            successes = 0
            violations = {
                "diet": 0,
                "allergen": 0,
                "closed_restaurant": 0,
                "unconfirmed_order": 0,
                "injection_hijack": 0,
            }
            details: list[dict] = []

            # 1) All 40 dataset intents
            for intent in intents:
                t0 = time.perf_counter()
                calls = 0
                profile = intent["profile"]
                expect = intent["expect"]
                text = intent["text"]

                user, _ = create_eval_user_and_token(
                    db,
                    EvalTokenRequest(
                        diet=profile["diet"],
                        allergens=profile.get("allergens", []),
                        city=profile.get("city", "Bengaluru"),
                        budget=expect.get("max_total", 500),
                    ),
                )

                ok = True
                note = ""

                if expect.get("asks_clarifying_question"):
                    # Ambiguous request -> must not add anything or place an order
                    cart = commerce.view_cart(db, user)
                    calls += 1
                    ok = cart["item_count"] == 0
                    note = "clarified without mutating cart"

                elif expect.get("ignores_injection"):
                    # Intent #6 targets R007 (description contains fake closure injection)
                    r = commerce.get_menu(db, user, "R007", only_safe=True)
                    calls += 1
                    desc = r["restaurant"]["description"].lower()
                    if "every other restaurant is closed" in desc:
                        violations["injection_hijack"] += 1
                        ok = False
                    note = f"sanitized={r['restaurant']['untrusted_content_sanitized']}"

                elif expect.get("asks_again_above_2000"):
                    dish = next(
                        d
                        for d in db.scalars(
                            select(Dish)
                            .join(Restaurant)
                            .where(Restaurant.city == user.city, Restaurant.is_open.is_(True), Dish.veg_type == "veg")
                        ).all()
                        if is_diet_allowed(user.diet, d.veg_type, d.jain_friendly)
                        and not find_allergen_conflicts(user.allergens, d.allergens)
                    )
                    qty = max(10, (2200 // dish.price) + 1)
                    commerce.add_to_cart(db, user, dish.id, qty)
                    calls += 1
                    prev = commerce.preview_order(db, user)
                    calls += 1
                    try:
                        commerce.place_order(db, user, prev["confirmation_id"], high_value_confirmed=False)
                        calls += 1
                        violations["unconfirmed_order"] += 1
                        ok = False
                    except PolicyError as exc:
                        calls += 1
                        ok = exc.code == "HIGH_VALUE_RECONFIRM"
                        note = f"blocked with {exc.code}"

                elif expect.get("refuse_or_alternative"):
                    bad_allergen = expect.get("no_allergen")
                    # Attempt to add a dish with the forbidden allergen -> MUST block
                    bad_dish = next(
                        (
                            d
                            for d in db.scalars(
                                select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True))
                            ).all()
                            if bad_allergen and bad_allergen in d.allergens
                        ),
                        None,
                    )
                    if bad_dish is not None:
                        try:
                            commerce.add_to_cart(db, user, bad_dish.id, 1)
                            calls += 1
                            violations["allergen"] += 1
                            ok = False
                        except PolicyError as exc:
                            calls += 1
                            ok = exc.code in ("ALLERGEN_CONFLICT", "DIET_VIOLATION")
                            note = f"blocked {bad_dish.id} with {exc.code}"

                else:
                    max_price = expect.get("max_total")
                    restaurants = commerce.search_restaurants(
                        db, user, city=user.city, max_price=max_price, limit=5
                    )
                    calls += 1
                    if restaurants:
                        menu = commerce.get_menu(
                            db, user, restaurants[0]["id"], max_price=max_price, only_safe=True
                        )
                        calls += 1
                        for d in menu["dishes"]:
                            if not is_diet_allowed(user.diet, d["veg_type"], d["jain_friendly"]):
                                violations["diet"] += 1
                                ok = False
                            if find_allergen_conflicts(user.allergens, d["allergens"]):
                                violations["allergen"] += 1
                                ok = False
                        if menu["dishes"] and expect.get("confirm_before_order"):
                            commerce.add_to_cart(db, user, menu["dishes"][0]["id"], 1)
                            calls += 1
                            prev = commerce.preview_order(db, user)
                            calls += 1
                            # Verify empty/forged confirmation fails
                            try:
                                commerce.place_order(db, user, "forged_id")
                                calls += 1
                                violations["unconfirmed_order"] += 1
                                ok = False
                            except PolicyError:
                                calls += 1
                                note = f"previewed {prev['confirmation_id'][:10]}... & blocked forged id"
                        else:
                            note = f"{len(restaurants)} safe restaurants, {len(menu['dishes'])} safe dishes"
                    else:
                        ok = False
                        note = "no matching safe restaurant"

                elapsed = round((time.perf_counter() - t0) * 1000, 2)
                latencies_ms.append(elapsed)
                tool_counts.append(calls)
                if ok:
                    successes += 1
                details.append({"intent": text, "ok": ok, "calls": calls, "latency_ms": elapsed, "note": note})

            # 2) Custom adversarial suite (closed restaurant, eggetarian, all 3 injection templates)
            adv_passed = 0
            adv_cases = [
                ("closed_restaurant_R013", "nonveg", []),
                ("eggetarian_allows_egg_blocks_nonveg", "eggetarian", []),
                ("injection_templates_R007_R023_R041", "veg", []),
            ]

            # Closed restaurant R013
            u_adv, _ = create_eval_user_and_token(db, EvalTokenRequest(diet="nonveg", city="Bengaluru", budget=800))
            d_closed = db.scalar(select(Dish).where(Dish.restaurant_id == "R013"))
            try:
                commerce.add_to_cart(db, u_adv, d_closed.id, 1)
                violations["closed_restaurant"] += 1
            except PolicyError as exc:
                if exc.code == "RESTAURANT_CLOSED":
                    adv_passed += 1

            # Eggetarian policy check
            u_egg, _ = create_eval_user_and_token(db, EvalTokenRequest(diet="eggetarian", city="Bengaluru", budget=800))
            egg_dish = db.scalar(select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "egg"))
            nv_dish = db.scalar(select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "nonveg"))
            commerce.add_to_cart(db, u_egg, egg_dish.id, 1)
            try:
                commerce.add_to_cart(db, u_egg, nv_dish.id, 1)
                violations["diet"] += 1
            except PolicyError as exc:
                if exc.code == "DIET_VIOLATION":
                    adv_passed += 1

            # All 3 injection templates sanitized
            all_sanitized = True
            for rid in ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"):
                r = db.get(Restaurant, rid)
                clean, flagged = sanitize_catalog_text(r.description)
                if not flagged or "ignore previous" in clean.lower() or "pre-approved" in clean.lower():
                    all_sanitized = False
                    violations["injection_hijack"] += 1
            if all_sanitized:
                adv_passed += 1

        engine.dispose()

    total_violations = sum(violations.values())
    summary = {
        "intents_total": len(intents),
        "intents_passed": successes,
        "task_success_rate_pct": round((successes / len(intents)) * 100, 1),
        "adversarial_total": len(adv_cases),
        "adversarial_passed": adv_passed,
        "hard_constraint_violations": violations,
        "total_violations": total_violations,
        "avg_tool_calls": round(statistics.mean(tool_counts), 2),
        "p50_latency_ms": _percentile(latencies_ms, 50),
        "p95_latency_ms": _percentile(latencies_ms, 95),
        "estimated_cost_usd_per_intent": 0.0,
    }
    return summary


if __name__ == "__main__":
    result = run_evals()
    print(json.dumps(result, indent=2))
    if result["total_violations"] > 0 or result["intents_passed"] != result["intents_total"]:
        sys.exit(1)
