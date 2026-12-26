from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import commerce
from .agent import sse_event, stream_agent_reply
from .auth import (
    bearer_scheme,
    city_coords,
    create_eval_user_and_token,
    get_current_user,
    hash_password,
    issue_bearer_token,
    verify_password,
)
from .db import SessionLocal, get_db, init_db
from .mcp_server import build_mcp_asgi_app, mcp_server
from .memory import get_user_preference_memory
from .models import ChatMessage, Order, OrderEvent, User
from .policy import PolicyError
from .schemas import (
    AuthResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    ProfileUpdateRequest,
    SignupRequest,
    UserProfileResponse,
    normalize_allergens,
)
from .simulator import run_order_simulator


def _to_profile(user: User) -> UserProfileResponse:
    return UserProfileResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        address=user.address,
        city=user.city,
        lat=user.lat,
        lng=user.lng,
        diet=user.diet,  # type: ignore[arg-type]
        allergens=user.allergens,
        default_budget=user.default_budget,
        is_eval=user.is_eval,
    )


def _policy_http_error(exc: PolicyError) -> HTTPException:
    code_map = {
        "NOT_FOUND": status.HTTP_404_NOT_FOUND,
        "CONFIRMATION_INVALID": status.HTTP_400_BAD_REQUEST,
        "CONFIRMATION_EXPIRED": status.HTTP_400_BAD_REQUEST,
        "CONFIRMATION_USED": status.HTTP_409_CONFLICT,
        "CART_CHANGED": status.HTTP_409_CONFLICT,
        "CART_EMPTY": status.HTTP_400_BAD_REQUEST,
        "DIFFERENT_RESTAURANT": status.HTTP_409_CONFLICT,
        "CANNOT_CANCEL": status.HTTP_409_CONFLICT,
        "RESTAURANT_CLOSED": status.HTTP_409_CONFLICT,
        "DIET_VIOLATION": status.HTTP_422_UNPROCESSABLE_ENTITY,
        "ALLERGEN_CONFLICT": status.HTTP_422_UNPROCESSABLE_ENTITY,
        "HIGH_VALUE_RECONFIRM": status.HTTP_409_CONFLICT,
    }
    return HTTPException(
        status_code=code_map.get(exc.code, status.HTTP_400_BAD_REQUEST),
        detail=exc.to_dict(),
    )


class CartAddRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=50)
    replace_cart: bool = False


class CartQuantityRequest(BaseModel):
    quantity: int = Field(ge=0, le=50)


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    high_value_confirmed: bool = False


class CancelOrderRequest(BaseModel):
    reason: str = "Cancelled by user"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    stop_event = asyncio.Event()
    sim_task = asyncio.create_task(run_order_simulator(stop_event))
    async with mcp_server.session_manager.run():
        try:
            yield
        finally:
            stop_event.set()
            sim_task.cancel()
            try:
                await sim_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Twiggy Genie API", version="0.3.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount authenticated remote Streamable HTTP MCP server at /mcp
app.mount("/mcp", build_mcp_asgi_app())


@app.get("/", response_class=HTMLResponse)
def root():
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Twiggy Genie API</title>
  <style>
    * { box-sizing: border-box; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: #f6f6f8;
      color: #1c1c1e;
      margin: 0;
      padding: 56px 20px;
    }
    .card {
      max-width: 560px;
      margin: 0 auto;
      background: #fff;
      border: 1px solid #e9e9eb;
      border-radius: 16px;
      padding: 32px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.06);
    }
    .badge {
      display: inline-block;
      background: #dcfce7;
      color: #166534;
      font-weight: 700;
      font-size: 12px;
      padding: 4px 10px;
      border-radius: 999px;
    }
    h1 { margin: 14px 0 6px; font-size: 26px; letter-spacing: -0.02em; }
    p { color: #686b78; margin: 0 0 22px; line-height: 1.5; font-size: 14px; }
    a {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 12px 15px;
      margin: 9px 0;
      border-radius: 10px;
      text-decoration: none;
      font-weight: 600;
      font-size: 14px;
      border: 1px solid #e9e9eb;
      color: #1c1c1e;
      background: #fff;
    }
    a:hover { border-color: #fc8019; background: #fff9f5; }
    a.primary { background: #fc8019; border-color: #fc8019; color: #fff; }
    a.primary:hover { background: #e06d0c; }
    .meta { margin-top: 20px; font-size: 12px; color: #686b78; }
    code { background: #f3f4f6; padding: 2px 6px; border-radius: 6px; font-size: 12px; }
  </style>
</head>
<body>
  <div class="card">
    <span class="badge">● Online</span>
    <h1>Twiggy Genie API</h1>
    <p>FastAPI commerce backend, deterministic diet &amp; allergen guardrails, streaming Genie agent, and remote Streamable HTTP MCP server.</p>
    <a class="primary" href="https://twiggy-genie-omega-gilt.vercel.app/" target="_blank" rel="noreferrer">
      <span>Open Live App (Vercel)</span><span>→</span>
    </a>
    <a href="/docs"><span>Interactive API Docs</span><code>/docs</code></a>
    <a href="/api/health"><span>Health Check</span><code>/api/health</code></a>
    <a href="/mcp/"><span>Remote MCP Endpoint</span><code>/mcp/</code></a>
    <div class="meta">Eval token endpoint: <code>POST /api/eval/token</code></div>
  </div>
</body>
</html>"""


@app.get("/api/health")
def health():
    return {"status": "ok"}


# --- Auth & Eval Token (M1 + Contract) ---

@app.post("/api/eval/token", response_model=EvalTokenResponse, status_code=status.HTTP_201_CREATED)
def mint_eval_token(payload: EvalTokenRequest, db: Session = Depends(get_db)):
    user, token = create_eval_user_and_token(db, payload)
    return EvalTokenResponse(
        token=token,
        user_id=user.id,
        diet=user.diet,  # type: ignore[arg-type]
        allergens=user.allergens,
        city=user.city,
        budget=user.default_budget,
    )


@app.post("/api/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "EMAIL_EXISTS", "message": "An account with this email already exists"},
        )
    city = payload.city.strip().title()
    lat, lng = city_coords(city)
    user = User(
        id=str(uuid.uuid4()),
        email=email,
        password_hash=hash_password(payload.password),
        name=payload.name.strip(),
        address=payload.address.strip(),
        city=city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=normalize_allergens(payload.allergens),
        default_budget=payload.default_budget,
        is_eval=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = issue_bearer_token(db, user.id)
    return AuthResponse(token=token, user=_to_profile(user))


@app.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_CREDENTIALS", "message": "Invalid email or password"},
        )
    token = issue_bearer_token(db, user.id)
    return AuthResponse(token=token, user=_to_profile(user))


@app.get("/api/auth/me", response_model=UserProfileResponse)
def get_me(user: User = Depends(get_current_user)):
    return _to_profile(user)


@app.patch("/api/auth/me", response_model=UserProfileResponse)
def update_me(
    payload: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.name is not None:
        user.name = payload.name.strip()
    if payload.address is not None:
        user.address = payload.address.strip()
    if payload.city is not None:
        city = payload.city.strip().title()
        user.city = city
        user.lat, user.lng = city_coords(city)
    if payload.diet is not None:
        user.diet = payload.diet
    if payload.allergens is not None:
        user.allergens = normalize_allergens(payload.allergens)
    if payload.default_budget is not None:
        user.default_budget = payload.default_budget
    db.commit()
    db.refresh(user)
    return _to_profile(user)


# --- Commerce REST API (M2) ---

@app.get("/api/restaurants")
def list_restaurants(
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    limit: int = Query(default=10, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return commerce.search_restaurants(
        db,
        user,
        query=query,
        city=city,
        cuisine=cuisine,
        veg_only=veg_only,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        limit=limit,
    )


@app.get("/api/restaurants/{restaurant_id}/menu")
def restaurant_menu(
    restaurant_id: str,
    max_price: int | None = None,
    max_spice_level: int | None = None,
    only_safe: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.get_menu(
            db, user, restaurant_id, max_price=max_price, max_spice_level=max_spice_level, only_safe=only_safe
        )
    except PolicyError as exc:
        raise _policy_http_error(exc)


@app.get("/api/cart")
def get_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.view_cart(db, user)


@app.post("/api/cart/items")
def add_cart_item(
    payload: CartAddRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.add_to_cart(
            db, user, payload.dish_id, quantity=payload.quantity, replace_cart=payload.replace_cart
        )
    except PolicyError as exc:
        raise _policy_http_error(exc)


@app.patch("/api/cart/items/{dish_id}")
def update_cart_item_quantity(
    dish_id: str,
    payload: CartQuantityRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.set_cart_item_quantity(db, user, dish_id, payload.quantity)
    except PolicyError as exc:
        raise _policy_http_error(exc)


@app.delete("/api/cart")
def empty_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.clear_cart(db, user)


@app.post("/api/orders/preview")
def preview_user_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.preview_order(db, user)
    except PolicyError as exc:
        raise _policy_http_error(exc)


@app.post("/api/orders", status_code=status.HTTP_201_CREATED)
def create_order(
    payload: PlaceOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.place_order(
            db, user, payload.confirmation_id, high_value_confirmed=payload.high_value_confirmed
        )
    except PolicyError as exc:
        raise _policy_http_error(exc)


@app.get("/api/orders")
def list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    orders = list(
        db.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc())).all()
    )
    return [commerce.track_order(db, user, o.id) for o in orders]


@app.get("/api/orders/{order_id}")
def get_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.track_order(db, user, order_id)
    except PolicyError as exc:
        raise _policy_http_error(exc)


@app.post("/api/orders/{order_id}/cancel")
def cancel_user_order(
    order_id: str,
    payload: CancelOrderRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        reason = payload.reason if payload else "Cancelled by user"
        return commerce.cancel_order(db, user, order_id, reason=reason)
    except PolicyError as exc:
        raise _policy_http_error(exc)


# --- G1: Streaming Genie Chat + Tool Trace ---

@app.post("/api/chat")
async def chat_stream(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    raw_token = credentials.credentials
    return StreamingResponse(
        stream_agent_reply(db, user, raw_token, payload.message),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/chat/history")
def chat_history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = list(
        db.scalars(
            select(ChatMessage).where(ChatMessage.user_id == user.id).order_by(ChatMessage.id)
        ).all()
    )
    return [
        {
            "id": r.id,
            "role": r.role,
            "content": r.content,
            "trace": r.trace,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


# --- G2: Preference Memory ---

@app.get("/api/memory")
def memory_summary(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return get_user_preference_memory(db, user)


# --- G3: Live Order Tracking SSE (with Last-Event-ID catch-up) ---

@app.get("/api/orders/{order_id}/events")
async def stream_order_events(
    order_id: str,
    request: Request,
    once: bool = Query(default=False, description="If true, flush current/missed events and close."),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    user: User = Depends(get_current_user),
):
    with SessionLocal() as db:
        order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
        if order is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "NOT_FOUND", "message": f"Order '{order_id}' not found for this user."},
            )

    try:
        cursor = int(last_event_id) if last_event_id else 0
    except ValueError:
        cursor = 0

    async def event_generator():
        nonlocal cursor
        while True:
            if await request.is_disconnected():
                break

            with SessionLocal() as db:
                events = list(
                    db.scalars(
                        select(OrderEvent)
                        .where(OrderEvent.order_id == order_id, OrderEvent.id > cursor)
                        .order_by(OrderEvent.id)
                    ).all()
                )
                order_row = db.get(Order, order_id)
                current_status = order_row.status if order_row else "DELIVERED"

            for ev in events:
                cursor = ev.id
                yield sse_event(
                    "order_status",
                    {
                        "order_id": order_id,
                        "status": ev.status,
                        "note": ev.note,
                        "timestamp": ev.created_at.isoformat(),
                    },
                    event_id=ev.id,
                )

            if once or current_status in ("DELIVERED", "CANCELLED"):
                break

            yield ": ping\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
