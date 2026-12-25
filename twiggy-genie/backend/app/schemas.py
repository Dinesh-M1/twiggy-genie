from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]
VegType = Literal["veg", "egg", "nonveg"]
OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]

ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "nuts": "tree_nut",
    "nut": "tree_nut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "soy": "soy",
    "soya": "soy",
    "egg": "egg",
    "eggs": "egg",
    "shellfish": "shellfish",
    "shrimp": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "crab": "shellfish",
}


def normalize_allergens(allergens: list[str] | None) -> list[str]:
    if not allergens:
        return []
    seen: list[str] = []
    for raw in allergens:
        cleaned = raw.strip().lower()
        if not cleaned:
            continue
        canonical = ALLERGEN_ALIASES.get(cleaned, cleaned.replace(" ", "_"))
        if canonical not in seen:
            seen.append(canonical)
    return sorted(seen)


class EvalTokenRequest(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = Field(default=500, ge=50, le=50000)


class EvalTokenResponse(BaseModel):
    token: str
    user_id: str
    diet: DietType
    allergens: list[str]
    city: str
    budget: int


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    name: str = Field(default="Guest", min_length=1, max_length=120)
    address: str = Field(default="Central Area", min_length=2, max_length=500)
    city: str = "Bengaluru"
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, ge=50, le=50000)


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, min_length=2, max_length=500)
    city: str | None = None
    diet: DietType | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, ge=50, le=50000)


class UserProfileResponse(BaseModel):
    id: str
    email: str
    name: str
    address: str
    city: str
    lat: float
    lng: float
    diet: DietType
    allergens: list[str]
    default_budget: int
    is_eval: bool


class AuthResponse(BaseModel):
    token: str
    user: UserProfileResponse
