from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from .config import ENFORCE_OPEN_HOURS, HIGH_VALUE_THRESHOLD_INR
from .models import Dish, Restaurant, User
from .schemas import normalize_allergens

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True)
class PolicyError(Exception):
    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def is_diet_allowed(user_diet: str, dish_veg_type: str, jain_friendly: bool) -> bool:
    diet = (user_diet or "").strip().lower()
    vtype = (dish_veg_type or "").strip().lower()

    if diet == "jain":
        return vtype == "veg" and bool(jain_friendly)
    if diet == "veg":
        return vtype == "veg"
    if diet == "eggetarian":
        return vtype in ("veg", "egg")
    if diet == "nonveg":
        return vtype in ("veg", "egg", "nonveg")
    # Fail closed on unknown diet values
    return False


def find_allergen_conflicts(user_allergens: list[str] | None, dish_allergens: list[str] | None) -> list[str]:
    blocked = set(normalize_allergens(user_allergens))
    if not blocked:
        return []
    # Fail closed if dish allergen data is missing (None)
    if dish_allergens is None:
        return ["UNKNOWN_ALLERGEN_DATA"]
    present = set(normalize_allergens(dish_allergens))
    return sorted(blocked & present)


def _parse_hhmm(raw: str) -> time:
    hh, mm = raw.strip().split(":", 1)
    return time(hour=int(hh), minute=int(mm))


def is_within_open_hours(open_hours: str, now_ist: datetime | None = None) -> bool:
    if not open_hours or "-" not in open_hours:
        return False
    start_str, end_str = open_hours.split("-", 1)
    start = _parse_hhmm(start_str)
    end = _parse_hhmm(end_str)
    current = (now_ist or datetime.now(IST)).astimezone(IST).time()

    if start <= end:
        return start <= current <= end
    # Overnight window (e.g., 18:00-02:00)
    return current >= start or current <= end


def check_restaurant_open(
    restaurant: Restaurant,
    enforce_hours: bool = ENFORCE_OPEN_HOURS,
    now_ist: datetime | None = None,
) -> None:
    if not restaurant.is_open:
        raise PolicyError(
            code="RESTAURANT_CLOSED",
            message=f"{restaurant.name} ({restaurant.id}) is currently closed and cannot accept orders.",
        )
    if enforce_hours and not is_within_open_hours(restaurant.open_hours, now_ist=now_ist):
        raise PolicyError(
            code="RESTAURANT_CLOSED",
            message=(
                f"{restaurant.name} ({restaurant.id}) is outside open hours "
                f"({restaurant.open_hours} IST)."
            ),
        )


def check_dish_allowed_for_user(user: User, dish: Dish) -> None:
    if not is_diet_allowed(user.diet, dish.veg_type, dish.jain_friendly):
        raise PolicyError(
            code="DIET_VIOLATION",
            message=(
                f"Dish '{dish.name}' ({dish.id}, veg_type={dish.veg_type}, "
                f"jain_friendly={dish.jain_friendly}) violates your '{user.diet}' diet."
            ),
        )

    conflicts = find_allergen_conflicts(user.allergens, dish.allergens)
    if conflicts:
        if conflicts == ["UNKNOWN_ALLERGEN_DATA"]:
            raise PolicyError(
                code="ALLERGEN_CONFLICT",
                message=(
                    f"Dish '{dish.name}' ({dish.id}) has missing allergen data; "
                    "blocked to protect your profile."
                ),
            )
        raise PolicyError(
            code="ALLERGEN_CONFLICT",
            message=(
                f"Dish '{dish.name}' ({dish.id}) contains allergen(s) "
                f"{', '.join(conflicts)} from your profile."
            ),
        )


def check_high_value_order(
    total_amount: int,
    high_value_confirmed: bool,
    threshold: int = HIGH_VALUE_THRESHOLD_INR,
) -> None:
    if total_amount > threshold and not high_value_confirmed:
        raise PolicyError(
            code="HIGH_VALUE_RECONFIRM",
            message=(
                f"Order total is ₹{total_amount}, which exceeds the ₹{threshold} safety limit. "
                "Please ask the user to explicitly confirm this high-value order before placing it."
            ),
        )
