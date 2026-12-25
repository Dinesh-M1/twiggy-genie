from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app import mcp_server
from app import simulator as sim_mod
from app.main import app
from app.models import Dish, Restaurant
from app.seed import seed_database


@pytest.fixture(scope="module")
def mcp_client_env(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("phase3")
    db_file = tmp_path / "phase3_mcp.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    app_db.Base.metadata.create_all(bind=engine)

    orig_engine = app_db.engine
    orig_session = app_db.SessionLocal
    orig_mcp_session = mcp_server.SessionLocal
    orig_sim_session = sim_mod.SessionLocal

    app_db.engine = engine
    app_db.SessionLocal = TestingSession
    mcp_server.SessionLocal = TestingSession
    sim_mod.SessionLocal = TestingSession

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[app_db.get_db] = override_get_db

    with TestingSession() as session:
        seed_database(session)

    with TestClient(app) as client:
        yield client, TestingSession

    app.dependency_overrides.clear()
    app_db.engine = orig_engine
    app_db.SessionLocal = orig_session
    mcp_server.SessionLocal = orig_mcp_session
    sim_mod.SessionLocal = orig_sim_session
    engine.dispose()


def _mcp_rpc(client: TestClient, token: str | None, method: str, params: dict | None = None, req_id: int = 1):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp/", headers=headers, json=body)


def _parse_tool_result(resp):
    data = resp.json()
    assert "result" in data, f"Expected JSON-RPC result, got: {data}"
    result = data["result"]
    if result.get("isError"):
        return True, result["content"][0]["text"]
    if "structuredContent" in result and "result" in result["structuredContent"]:
        return False, json.dumps(result["structuredContent"]["result"])
    if len(result["content"]) > 1:
        return False, json.dumps([json.loads(c["text"]) for c in result["content"]])
    return False, result["content"][0]["text"]


def test_mcp_requires_bearer_token(mcp_client_env):
    client, _ = mcp_client_env
    assert _mcp_rpc(client, None, "tools/list").status_code == 401
    assert _mcp_rpc(client, "invalid-token", "tools/list").status_code == 401


def test_mcp_exposes_all_8_tools_and_full_order_flow(mcp_client_env):
    client, Session = mcp_client_env

    # Mint isolated veg + peanut-allergic eval user
    tok_resp = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    )
    assert tok_resp.status_code == 201
    token = tok_resp.json()["token"]

    # Initialize & list tools
    init_resp = _mcp_rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest-mcp-client", "version": "1.0"},
        },
    )
    assert init_resp.status_code == 200

    list_resp = _mcp_rpc(client, token, "tools/list", req_id=2)
    assert list_resp.status_code == 200
    tool_names = {t["name"] for t in list_resp.json()["result"]["tools"]}
    assert tool_names == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }

    # search_restaurants returns open, sanitized Bengaluru restaurants
    sr = _mcp_rpc(
        client,
        token,
        "tools/call",
        {"name": "search_restaurants", "arguments": {"city": "Bengaluru", "limit": 5}},
        req_id=3,
    )
    is_err, text = _parse_tool_result(sr)
    assert not is_err
    restaurants = json.loads(text)
    assert len(restaurants) >= 1
    assert all(r["is_open"] is True for r in restaurants)

    # Guardrail: adding a nonveg dish over MCP MUST return isError=True with DIET_VIOLATION
    with Session() as db:
        nonveg = db.scalar(
            select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "nonveg")
        )
        safe_veg = next(
            d
            for d in db.scalars(
                select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "veg")
            ).all()
            if "peanut" not in d.allergens
        )

    blocked = _mcp_rpc(
        client,
        token,
        "tools/call",
        {"name": "add_to_cart", "arguments": {"dish_id": nonveg.id, "quantity": 1}},
        req_id=4,
    )
    is_err, text = _parse_tool_result(blocked)
    assert is_err is True
    assert "DIET_VIOLATION" in text

    # Full safe flow: add -> view -> preview -> place -> track -> cancel
    added = _mcp_rpc(
        client,
        token,
        "tools/call",
        {"name": "add_to_cart", "arguments": {"dish_id": safe_veg.id, "quantity": 1}},
        req_id=5,
    )
    is_err, _ = _parse_tool_result(added)
    assert not is_err

    prev = _mcp_rpc(client, token, "tools/call", {"name": "preview_order", "arguments": {}}, req_id=6)
    is_err, text = _parse_tool_result(prev)
    assert not is_err
    cid = json.loads(text)["confirmation_id"]

    placed = _mcp_rpc(
        client,
        token,
        "tools/call",
        {"name": "place_order", "arguments": {"confirmation_id": cid}},
        req_id=7,
    )
    is_err, text = _parse_tool_result(placed)
    assert not is_err
    order_id = json.loads(text)["order_id"]

    tracked = _mcp_rpc(
        client, token, "tools/call", {"name": "track_order", "arguments": {"order_id": order_id}}, req_id=8
    )
    is_err, text = _parse_tool_result(tracked)
    assert not is_err
    assert json.loads(text)["status"] == "PLACED"

    cancelled = _mcp_rpc(
        client, token, "tools/call", {"name": "cancel_order", "arguments": {"order_id": order_id}}, req_id=9
    )
    is_err, text = _parse_tool_result(cancelled)
    assert not is_err
    assert json.loads(text)["status"] == "CANCELLED"
