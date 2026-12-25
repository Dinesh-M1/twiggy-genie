from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import CITY_CENTROIDS, TOKEN_TTL_HOURS
from .db import get_db
from .models import AuthToken, User
from .schemas import EvalTokenRequest, normalize_allergens

bearer_scheme = HTTPBearer(auto_error=False)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored_hash.split("$", 2)
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    salt = bytes.fromhex(salt_hex)
    expected = bytes.fromhex(digest_hex)
    actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, expected)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def city_coords(city: str) -> tuple[float, float]:
    normalized = city.strip().title()
    if normalized in CITY_CENTROIDS:
        return CITY_CENTROIDS[normalized]
    # Deterministic fallback to Bengaluru centroid if unknown city
    return CITY_CENTROIDS["Bengaluru"]


def issue_bearer_token(db: Session, user_id: str, ttl_hours: int = TOKEN_TTL_HOURS) -> str:
    raw_token = secrets.token_urlsafe(32)
    token_row = AuthToken(
        user_id=user_id,
        token_hash=hash_token(raw_token),
        expires_at=_utcnow() + timedelta(hours=ttl_hours),
    )
    db.add(token_row)
    db.commit()
    return raw_token


def resolve_user_from_token(db: Session, raw_token: str) -> User | None:
    if not raw_token:
        return None
    token_row = db.scalar(select(AuthToken).where(AuthToken.token_hash == hash_token(raw_token)))
    if not token_row:
        return None
    if _ensure_utc(token_row.expires_at) <= _utcnow():
        return None
    return db.get(User, token_row.user_id)


def create_eval_user_and_token(db: Session, payload: EvalTokenRequest) -> tuple[User, str]:
    user_id = str(uuid.uuid4())
    city = payload.city.strip().title()
    lat, lng = city_coords(city)
    allergens = normalize_allergens(payload.allergens)

    user = User(
        id=user_id,
        email=f"eval-{user_id}@twiggy.local",
        password_hash=hash_password(secrets.token_urlsafe(24)),
        name=f"Eval User ({city})",
        address=f"Central {city}",
        city=city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=allergens,
        default_budget=payload.budget,
        is_eval=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = issue_bearer_token(db, user.id)
    return user, token


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_REQUIRED", "message": "Missing Bearer token"},
        )
    user = resolve_user_from_token(db, credentials.credentials)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_INVALID", "message": "Invalid or expired Bearer token"},
        )
    return user
