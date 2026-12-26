from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import CONFIRMATION_TTL_SECONDS, HIGH_VALUE_THRESHOLD_INR
from .models import (
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    Restaurant,
    User,
)
from .policy import (
    PolicyError,
    check_dish_allowed_for_user,
    check_high_value_order,
    check_restaurant_open,
    find_allergen_conflicts,
    is_diet_allowed,
)
from .sanitize import sanitize_catalog_text

ORDER_NEXT_STATE: dict[str, str] = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}
CANCELLABLE_STATES = {"PLACED", "ACCEPTED"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def estimate_eta_minutes(user: User, restaurant: Restaurant, prep_minutes: int) -> int:
    dist_km = haversine_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    # Realistic urban courier speed (~20 km/h -> 3 min/km) + 5 min pickup/dropoff buffer
    travel_minutes = math.ceil(dist_km * 3.0) + 5
    return int(prep_minutes + travel_minutes)


def compute_cart_hash(restaurant_id: str, items: list[tuple[str, int, int]]) -> str:
    """Deterministic SHA-256 fingerprint of (restaurant_id, sorted [(dish_id, qty, unit_price)])."""
    payload = {
        "restaurant_id": restaurant_id,
        "items": sorted((d_id, int(qty), int(price)) for d_id, qty, price in items),
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def search_restaurants(
    db: Session,
    user: User,
    *,
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    include_closed: bool = False,
    limit: int = 10,
) -> list[dict[str, Any]]:
    stmt = select(Restaurant)
    target_city = (city or user.city or "").strip()
    if target_city:
        stmt = stmt.where(Restaurant.city.ilike(target_city))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if not include_closed:
        stmt = stmt.where(Restaurant.is_open.is_(True))

    restaurants = list(db.scalars(stmt).all())
    if query:
        q = query.strip().lower()
        restaurants = [
            r
            for r in restaurants
            if q in r.name.lower() or q in r.cuisine.lower() or q in r.id.lower()
        ]

    results: list[dict[str, Any]] = []
    for r in restaurants:
        dishes = list(db.scalars(select(Dish).where(Dish.restaurant_id == r.id)).all())
        compatible = []
        for d in dishes:
            if veg_only and d.veg_type != "veg":
                continue
            if not is_diet_allowed(user.diet, d.veg_type, d.jain_friendly):
                continue
            if find_allergen_conflicts(user.allergens, d.allergens):
                continue
            if max_price is not None and d.price > max_price:
                continue
            eta = estimate_eta_minutes(user, r, d.prep_minutes)
            if max_eta_minutes is not None and eta > max_eta_minutes:
                continue
            compatible.append((d, eta))

        if not compatible:
            continue

        min_eta = min(eta for _, eta in compatible)
        min_dish_price = min(d.price for d, _ in compatible)
        clean_desc, was_sanitized = sanitize_catalog_text(r.description)
        results.append(
            {
                "id": r.id,
                "name": r.name,
                "city": r.city,
                "cuisine": r.cuisine,
                "description": clean_desc,
                "untrusted_content_sanitized": was_sanitized,
                "rating": r.rating,
                "open_hours": r.open_hours,
                "is_open": r.is_open,
                "price_band": r.price_band,
                "eta_minutes": min_eta,
                "min_compatible_price": min_dish_price,
                "compatible_dish_count": len(compatible),
            }
        )

    results.sort(key=lambda x: (-x["rating"], x["eta_minutes"], x["min_compatible_price"]))
    return results[: max(1, min(limit, 50))]


def get_menu(
    db: Session,
    user: User,
    restaurant_id: str,
    *,
    max_price: int | None = None,
    max_spice_level: int | None = None,
    only_safe: bool = False,
) -> dict[str, Any]:
    restaurant = db.get(Restaurant, restaurant_id.strip().upper())
    if restaurant is None:
        raise PolicyError("NOT_FOUND", f"Restaurant '{restaurant_id}' not found.")

    dishes = list(
        db.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)).all()
    )
    items: list[dict[str, Any]] = []
    for d in dishes:
        if max_price is not None and d.price > max_price:
            continue
        if max_spice_level is not None and d.spice_level > max_spice_level:
            continue

        diet_ok = is_diet_allowed(user.diet, d.veg_type, d.jain_friendly)
        allergen_conflicts = find_allergen_conflicts(user.allergens, d.allergens)
        safe = diet_ok and not allergen_conflicts
        if only_safe and not safe:
            continue

        items.append(
            {
                "id": d.id,
                "restaurant_id": d.restaurant_id,
                "name": d.name,
                "veg_type": d.veg_type,
                "jain_friendly": d.jain_friendly,
                "spice_level": d.spice_level,
                "allergens": d.allergens,
                "price": d.price,
                "prep_minutes": d.prep_minutes,
                "eta_minutes": estimate_eta_minutes(user, restaurant, d.prep_minutes),
                "rating": d.rating,
                "is_safe_for_user": safe,
                "diet_ok": diet_ok,
                "allergen_conflicts": allergen_conflicts,
            }
        )

    clean_desc, was_sanitized = sanitize_catalog_text(restaurant.description)
    return {
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "city": restaurant.city,
            "cuisine": restaurant.cuisine,
            "description": clean_desc,
            "untrusted_content_sanitized": was_sanitized,
            "rating": restaurant.rating,
            "open_hours": restaurant.open_hours,
            "is_open": restaurant.is_open,
        },
        "dishes": items,
    }


def view_cart(db: Session, user: User) -> dict[str, Any]:
    rows = list(
        db.scalars(select(CartItem).where(CartItem.user_id == user.id).order_by(CartItem.id)).all()
    )
    if not rows:
        return {
            "restaurant_id": None,
            "restaurant_name": None,
            "items": [],
            "total_amount": 0,
            "eta_minutes": 0,
            "item_count": 0,
            "cart_hash": None,
        }

    restaurant = db.get(Restaurant, rows[0].restaurant_id)
    items: list[dict[str, Any]] = []
    hash_input: list[tuple[str, int, int]] = []
    total = 0
    max_prep = 0
    item_count = 0

    for row in rows:
        dish = db.get(Dish, row.dish_id)
        if dish is None:
            continue
        subtotal = dish.price * row.quantity
        total += subtotal
        item_count += row.quantity
        max_prep = max(max_prep, dish.prep_minutes)
        hash_input.append((dish.id, row.quantity, dish.price))
        items.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": dish.allergens,
                "unit_price": dish.price,
                "quantity": row.quantity,
                "subtotal": subtotal,
            }
        )

    eta = estimate_eta_minutes(user, restaurant, max_prep) if restaurant else max_prep
    return {
        "restaurant_id": restaurant.id if restaurant else None,
        "restaurant_name": restaurant.name if restaurant else None,
        "items": items,
        "total_amount": total,
        "eta_minutes": eta,
        "item_count": item_count,
        "cart_hash": compute_cart_hash(rows[0].restaurant_id, hash_input),
    }


def add_to_cart(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    replace_cart: bool = False,
) -> dict[str, Any]:
    if quantity < 0 or quantity > 50:
        raise PolicyError("INVALID_QUANTITY", "Quantity must be between 0 and 50.")

    dish = db.get(Dish, dish_id.strip().upper())
    if dish is None:
        raise PolicyError("NOT_FOUND", f"Dish '{dish_id}' not found.")

    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise PolicyError("NOT_FOUND", f"Restaurant '{dish.restaurant_id}' not found.")

    # Guardrails enforced strictly in code
    check_restaurant_open(restaurant)
    check_dish_allowed_for_user(user, dish)

    existing_items = list(db.scalars(select(CartItem).where(CartItem.user_id == user.id)).all())
    if existing_items and existing_items[0].restaurant_id != restaurant.id:
        if not replace_cart:
            raise PolicyError(
                "DIFFERENT_RESTAURANT",
                (
                    f"Your cart already has items from restaurant {existing_items[0].restaurant_id}. "
                    "Clear it or pass replace_cart=True to switch restaurants."
                ),
            )
        db.execute(delete(CartItem).where(CartItem.user_id == user.id))

    current = db.scalar(
        select(CartItem).where(CartItem.user_id == user.id, CartItem.dish_id == dish.id)
    )
    if quantity == 0:
        if current:
            db.delete(current)
    elif current:
        current.quantity += quantity
    else:
        db.add(
            CartItem(
                user_id=user.id,
                restaurant_id=restaurant.id,
                dish_id=dish.id,
                quantity=quantity,
            )
        )

    db.commit()
    return view_cart(db, user)


def set_cart_item_quantity(db: Session, user: User, dish_id: str, quantity: int) -> dict[str, Any]:
    if quantity < 0 or quantity > 50:
        raise PolicyError("INVALID_QUANTITY", "Quantity must be between 0 and 50.")

    current = db.scalar(
        select(CartItem).where(CartItem.user_id == user.id, CartItem.dish_id == dish_id.strip().upper())
    )
    if current is None:
        raise PolicyError("NOT_FOUND", f"Dish '{dish_id}' is not in your cart.")

    if quantity == 0:
        db.delete(current)
    else:
        dish = db.get(Dish, current.dish_id)
        if dish is None:
            raise PolicyError("NOT_FOUND", f"Dish '{dish_id}' not found.")
        if quantity > current.quantity:
            restaurant = db.get(Restaurant, dish.restaurant_id)
            if restaurant is None:
                raise PolicyError("NOT_FOUND", f"Restaurant '{dish.restaurant_id}' not found.")
            check_restaurant_open(restaurant)
            check_dish_allowed_for_user(user, dish)
        current.quantity = quantity
    db.commit()
    return view_cart(db, user)


def clear_cart(db: Session, user: User) -> dict[str, Any]:
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    db.commit()
    return view_cart(db, user)


def preview_order(
    db: Session,
    user: User,
    ttl_seconds: int = CONFIRMATION_TTL_SECONDS,
) -> dict[str, Any]:
    cart = view_cart(db, user)
    if not cart["items"] or not cart["restaurant_id"] or not cart["cart_hash"]:
        raise PolicyError("CART_EMPTY", "Your cart is empty. Add at least one dish first.")

    restaurant = db.get(Restaurant, cart["restaurant_id"])
    assert restaurant is not None
    check_restaurant_open(restaurant)

    # Re-validate every dish in case user's profile changed after adding items
    for item in cart["items"]:
        dish = db.get(Dish, item["dish_id"])
        if dish is None:
            raise PolicyError("NOT_FOUND", f"Dish '{item['dish_id']}' no longer exists.")
        check_dish_allowed_for_user(user, dish)

    requires_high_value = cart["total_amount"] > HIGH_VALUE_THRESHOLD_INR
    confirmation_id = f"cfm_{uuid.uuid4().hex}"
    expires_at = _utcnow() + timedelta(seconds=ttl_seconds)

    db.add(
        OrderConfirmation(
            id=confirmation_id,
            user_id=user.id,
            restaurant_id=restaurant.id,
            cart_hash=cart["cart_hash"],
            total_amount=cart["total_amount"],
            requires_high_value_confirm=requires_high_value,
            expires_at=expires_at,
            used_at=None,
        )
    )
    db.commit()

    return {
        "confirmation_id": confirmation_id,
        "expires_at": expires_at.isoformat(),
        "delivery_address": user.address,
        "requires_high_value_confirm": requires_high_value,
        "cart": cart,
    }


def place_order(
    db: Session,
    user: User,
    confirmation_id: str,
    *,
    high_value_confirmed: bool = False,
) -> dict[str, Any]:
    if not confirmation_id or not confirmation_id.strip():
        raise PolicyError("CONFIRMATION_INVALID", "A valid confirmation_id from preview_order is required.")

    cid = confirmation_id.strip()
    now = _utcnow()

    # Row lock on Postgres (no-op on SQLite, where single-writer serializes updates)
    stmt = (
        select(OrderConfirmation)
        .where(OrderConfirmation.id == cid, OrderConfirmation.user_id == user.id)
        .with_for_update()
    )
    conf = db.scalar(stmt)
    if conf is None:
        raise PolicyError("CONFIRMATION_INVALID", "Confirmation ID not found for this user.")
    if conf.used_at is not None:
        raise PolicyError("CONFIRMATION_USED", "Confirmation ID has already been used.")
    if _ensure_utc(conf.expires_at) <= now:
        raise PolicyError("CONFIRMATION_EXPIRED", "Confirmation ID has expired. Please preview the order again.")

    cart = view_cart(db, user)
    if not cart["items"] or not cart["restaurant_id"] or not cart["cart_hash"]:
        raise PolicyError("CART_EMPTY", "Your cart is empty.")
    if cart["cart_hash"] != conf.cart_hash or cart["restaurant_id"] != conf.restaurant_id:
        raise PolicyError(
            "CART_CHANGED",
            "Your cart changed after previewing. Please call preview_order again to confirm the updated order.",
        )

    restaurant = db.get(Restaurant, conf.restaurant_id)
    assert restaurant is not None
    check_restaurant_open(restaurant)

    # Re-validate every dish against current user profile (protects against profile edits mid-session)
    for item in cart["items"]:
        dish = db.get(Dish, item["dish_id"])
        if dish is None:
            raise PolicyError("NOT_FOUND", f"Dish '{item['dish_id']}' no longer exists.")
        check_dish_allowed_for_user(user, dish)

    check_high_value_order(cart["total_amount"], high_value_confirmed=high_value_confirmed)

    # Mark confirmation used atomically with order creation
    conf.used_at = now
    order_id = f"ord_{uuid.uuid4().hex[:12]}"
    order = Order(
        id=order_id,
        user_id=user.id,
        restaurant_id=restaurant.id,
        delivery_address=user.address,
        total_amount=cart["total_amount"],
        eta_minutes=cart["eta_minutes"],
        status="PLACED",
        confirmation_id=conf.id,
        created_at=now,
        updated_at=now,
    )
    db.add(order)
    db.flush()

    for item in cart["items"]:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=item["dish_id"],
                dish_name=item["name"],
                unit_price=item["unit_price"],
                quantity=item["quantity"],
            )
        )

    db.add(OrderEvent(order_id=order.id, status="PLACED", note="Order placed and sent to restaurant.", created_at=now))
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    db.commit()

    return track_order(db, user, order.id)


def track_order(db: Session, user: User, order_id: str) -> dict[str, Any]:
    order = db.scalar(select(Order).where(Order.id == order_id.strip(), Order.user_id == user.id))
    if order is None:
        raise PolicyError("NOT_FOUND", f"Order '{order_id}' not found for this user.")

    restaurant = db.get(Restaurant, order.restaurant_id)
    items = list(db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all())
    events = list(
        db.scalars(select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.id)).all()
    )
    return {
        "order_id": order.id,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": restaurant.name if restaurant else order.restaurant_id,
        "delivery_address": order.delivery_address,
        "total_amount": order.total_amount,
        "eta_minutes": order.eta_minutes,
        "status": order.status,
        "can_cancel": order.status in CANCELLABLE_STATES,
        "items": [
            {
                "dish_id": i.dish_id,
                "dish_name": i.dish_name,
                "unit_price": i.unit_price,
                "quantity": i.quantity,
            }
            for i in items
        ],
        "events": [
            {
                "id": e.id,
                "status": e.status,
                "note": e.note,
                "timestamp": _ensure_utc(e.created_at).isoformat(),
            }
            for e in events
        ],
    }


def cancel_order(db: Session, user: User, order_id: str, reason: str = "Cancelled by user") -> dict[str, Any]:
    order = db.scalar(
        select(Order).where(Order.id == order_id.strip(), Order.user_id == user.id).with_for_update()
    )
    if order is None:
        raise PolicyError("NOT_FOUND", f"Order '{order_id}' not found for this user.")
    if order.status not in CANCELLABLE_STATES:
        raise PolicyError(
            "CANNOT_CANCEL",
            f"Order '{order.id}' is already {order.status} and cannot be cancelled.",
        )

    now = _utcnow()
    order.status = "CANCELLED"
    order.updated_at = now
    db.add(OrderEvent(order_id=order.id, status="CANCELLED", note=reason[:280], created_at=now))
    db.commit()
    return track_order(db, user, order.id)


def advance_order_status(db: Session, order_id: str) -> Order | None:
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        return None
    next_status = ORDER_NEXT_STATE.get(order.status)
    if not next_status:
        return None

    notes = {
        "ACCEPTED": "Restaurant accepted your order.",
        "PREPARING": "Kitchen is preparing your food.",
        "OUT_FOR_DELIVERY": "Courier picked up your order and is on the way.",
        "DELIVERED": "Order delivered. Enjoy your meal!",
    }
    now = _utcnow()
    order.status = next_status
    order.updated_at = now
    db.add(OrderEvent(order_id=order.id, status=next_status, note=notes[next_status], created_at=now))
    db.commit()
    return order
