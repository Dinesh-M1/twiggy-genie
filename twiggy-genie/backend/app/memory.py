from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Dish, Order, OrderItem, Restaurant, User


def get_user_preference_memory(db: Session, user: User) -> dict[str, Any]:
    """Summarize a user's past non-cancelled orders directly from Postgres (G2).

    Note: Memory is strictly advisory context. Re-ordering any suggested "usual"
    dish MUST still pass policy.py, open-hours checks, and preview_order confirmation.
    """
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.user_id == user.id, Order.status != "CANCELLED")
            .order_by(Order.created_at.desc())
        ).all()
    )
    if not orders:
        return {
            "order_count": 0,
            "top_restaurants": [],
            "usual_dishes": [],
            "avg_order_total": None,
            "preferred_max_spice": None,
            "suggestion_prompt": None,
        }

    restaurant_counts: Counter[str] = Counter()
    restaurant_names: dict[str, str] = {}
    dish_counts: Counter[tuple[str, str, str]] = Counter()
    spice_levels: list[int] = []
    totals: list[int] = []

    for order in orders:
        totals.append(order.total_amount)
        rest = db.get(Restaurant, order.restaurant_id)
        rest_name = rest.name if rest else order.restaurant_id
        restaurant_counts[order.restaurant_id] += 1
        restaurant_names[order.restaurant_id] = rest_name

        items = list(db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all())
        for item in items:
            dish_counts[(item.dish_id, item.dish_name, order.restaurant_id)] += item.quantity
            dish = db.get(Dish, item.dish_id)
            if dish is not None:
                spice_levels.append(dish.spice_level)

    top_restaurants = [
        {"restaurant_id": rid, "name": restaurant_names[rid], "order_count": cnt}
        for rid, cnt in restaurant_counts.most_common(3)
    ]
    usual_dishes = [
        {
            "dish_id": did,
            "name": dname,
            "restaurant_id": rid,
            "restaurant_name": restaurant_names.get(rid, rid),
            "times_ordered": qty,
        }
        for (did, dname, rid), qty in dish_counts.most_common(5)
    ]

    avg_total = round(sum(totals) / len(totals))
    preferred_spice = round(sum(spice_levels) / len(spice_levels)) if spice_levels else None

    suggestion = None
    if top_restaurants and usual_dishes:
        top_r = top_restaurants[0]
        top_d = usual_dishes[0]
        suggestion = f"Your usual {top_d['name']} from {top_r['name']}?"

    return {
        "order_count": len(orders),
        "top_restaurants": top_restaurants,
        "usual_dishes": usual_dishes,
        "avg_order_total": avg_total,
        "preferred_max_spice": preferred_spice,
        "suggestion_prompt": suggestion,
    }
