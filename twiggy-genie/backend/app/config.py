from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DATABASE_URL: str = os.getenv(
    "DATABASE_URL",
    f"sqlite:///{(BASE_DIR / 'twiggy_genie.db').as_posix()}",
)

DATASET_DIR: Path = Path(
    os.getenv(
        "DATASET_DIR",
        str(
            next(
                (
                    candidate
                    for candidate in (
                        (BASE_DIR.parent.parent / "dataset" / "twiggy_genie_v1"),
                        (BASE_DIR.parent / "dataset" / "twiggy_genie_v1"),
                        (Path.cwd() / "dataset" / "twiggy_genie_v1"),
                        (BASE_DIR / "dataset" / "twiggy_genie_v1"),
                    )
                    if (candidate / "restaurants.json").is_file()
                ),
                BASE_DIR.parent.parent / "dataset" / "twiggy_genie_v1",
            )
        ),
    )
)

TOKEN_TTL_HOURS: int = int(os.getenv("TOKEN_TTL_HOURS", "24"))
CONFIRMATION_TTL_SECONDS: int = int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
HIGH_VALUE_THRESHOLD_INR: int = int(os.getenv("HIGH_VALUE_THRESHOLD_INR", "2000"))
SIMULATOR_TICK_SECONDS: int = int(os.getenv("SIMULATOR_TICK_SECONDS", "15"))

# Dataset contains 9 restaurants with is_open=False (always blocked).
# Set ENFORCE_OPEN_HOURS=true to also enforce open_hours windows against current IST clock.
ENFORCE_OPEN_HOURS: bool = os.getenv("ENFORCE_OPEN_HOURS", "false").lower() == "true"

# Default city centroids computed from twiggy_genie_v1 restaurants.json bounds
CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.97146, 77.58770),
    "Chennai": (13.08131, 80.28217),
    "Delhi": (28.61817, 77.20768),
    "Hyderabad": (17.39148, 78.48703),
    "Mumbai": (19.07072, 72.87960),
    "Pune": (18.52122, 73.86615),
}
