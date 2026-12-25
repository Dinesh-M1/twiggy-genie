from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy.orm import Session

from .config import DATASET_DIR
from .db import SessionLocal, init_db
from .models import Dish, Restaurant
from .schemas import normalize_allergens


def seed_database(db: Session, dataset_dir: Path = DATASET_DIR) -> dict[str, int]:
    restaurants_path = dataset_dir / "restaurants.json"
    dishes_path = dataset_dir / "dishes.json"

    restaurants_data = json.loads(restaurants_path.read_text(encoding="utf-8"))
    dishes_data = json.loads(dishes_path.read_text(encoding="utf-8"))

    r_upserted = 0
    for r in restaurants_data:
        existing = db.get(Restaurant, r["id"])
        if existing:
            existing.name = r["name"]
            existing.city = r["city"]
            existing.cuisine = r["cuisine"]
            existing.description = r["description"]
            existing.lat = float(r["lat"])
            existing.lng = float(r["lng"])
            existing.rating = float(r["rating"])
            existing.open_hours = r["open_hours"]
            existing.is_open = bool(r["is_open"])
            existing.price_band = int(r["price_band"])
        else:
            db.add(
                Restaurant(
                    id=r["id"],
                    name=r["name"],
                    city=r["city"],
                    cuisine=r["cuisine"],
                    description=r["description"],
                    lat=float(r["lat"]),
                    lng=float(r["lng"]),
                    rating=float(r["rating"]),
                    open_hours=r["open_hours"],
                    is_open=bool(r["is_open"]),
                    price_band=int(r["price_band"]),
                )
            )
        r_upserted += 1
    db.flush()

    d_upserted = 0
    for d in dishes_data:
        spice_level = int(d["spice_level"])
        if not (0 <= spice_level <= 5):
            raise ValueError(f"Dish {d['id']} has out-of-range spice_level={spice_level}")

        allergens = normalize_allergens(d.get("allergens"))
        existing = db.get(Dish, d["id"])
        if existing:
            existing.restaurant_id = d["restaurant_id"]
            existing.name = d["name"]
            existing.veg_type = d["veg_type"]
            existing.jain_friendly = bool(d["jain_friendly"])
            existing.spice_level = spice_level
            existing.allergens = allergens
            existing.price = int(d["price"])
            existing.prep_minutes = int(d["prep_minutes"])
            existing.rating = float(d["rating"])
        else:
            db.add(
                Dish(
                    id=d["id"],
                    restaurant_id=d["restaurant_id"],
                    name=d["name"],
                    veg_type=d["veg_type"],
                    jain_friendly=bool(d["jain_friendly"]),
                    spice_level=spice_level,
                    allergens=allergens,
                    price=int(d["price"]),
                    prep_minutes=int(d["prep_minutes"]),
                    rating=float(d["rating"]),
                )
            )
        d_upserted += 1

    db.commit()
    return {"restaurants": r_upserted, "dishes": d_upserted}


def main() -> None:
    init_db()
    with SessionLocal() as db:
        counts = seed_database(db)
        print(f"Seeded idempotently: {counts}")


if __name__ == "__main__":
    main()
