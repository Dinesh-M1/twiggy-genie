# Twiggy Genie — Remote MCP Food Ordering Agent

Submission for **AccioJob India AI Open (Round 2 · AI Engineer Build)**.

A deeper, not bigger, implementation of Twiggy's commerce API, remote Streamable HTTP MCP server (`/mcp`), and Genie streaming web app covering **M1–M6** and **G1–G3** with strict, code-enforced guardrails.

## Live Demo

- **Frontend:** [Twiggy Genie](https://twiggy-genie-omega-gilt.vercel.app/)
- **Backend API:** [Twiggy Genie API](https://twiggy-genie-gfyg.onrender.com/)

## Architecture & Walkthrough Map

| Requirement | Implementation | Key Invariant |
|---|---|---|
| **M1** Auth & Profile | `backend/app/auth.py`, `backend/app/schemas.py` | `scrypt` password hashes; opaque bearer tokens stored as **SHA-256 hashes**; supports all 4 diet tiers (`veg`, `jain`, `eggetarian`, `nonveg`). |
| **M2** Commerce API & Simulator | `backend/app/commerce.py`, `backend/app/simulator.py` | Exact dataset IDs (`R001`–`R120`, `D0001`–`D3000`), Haversine ETA (`prep_minutes + ceil(km × 3) + 5`), strict `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` state machine (cancel allowed only in `PLACED`/`ACCEPTED`). |
| **M3** Remote MCP Server | `backend/app/mcp_server.py` | Official MCP Python SDK v2 (`MCPServer`, Streamable HTTP at `/mcp`, `stateless_http=True`), Bearer auth injects `user_id` via `ContextVar` (never an LLM argument), explicit `MCP_ALLOWED_HOSTS` allowlist. |
| **M4** Genie Agent | `backend/app/agent.py`, `frontend/src/App.tsx` | Talks exclusively to `/mcp` (no DB shortcuts); one clarifying question on ambiguous requests; includes database-supported cuisines in LLM context; limits restaurant searches to two per turn; mandatory `preview_order` before `place_order`. |
| **M5** Guardrails in Code | `backend/app/policy.py`, `backend/app/sanitize.py` | Diet matrix + allergen alias normalization (fail-closed on `None`), closed-restaurant + overnight IST `open_hours` (`18:00-02:00`), SHA-256 `cart_hash` single-use confirmation binding with `SELECT ... FOR UPDATE`, >₹2,000 re-confirmation gate, prompt-injection sanitizer across all 8 injected restaurants (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`). |
| **M6** Eval Harness | `evals/run_evals.py` | Runs all 40 intents from `intents.json` + custom adversarial checks (`eggetarian`, closed `R013`, all 3 injection templates). |
| **G1** Streaming Tool Trace | `POST /api/chat` (`backend/app/agent.py`) | Typed SSE events (`text_delta`, `tool_start`, `tool_result`, `guardrail_blocked`, `cart_updated`, `done`) persisted in `chat_messages`. |
| **G2** Preference Memory | `backend/app/memory.py`, `GET /api/memory` | Aggregated strictly from non-cancelled Postgres order history per `user_id`; every re-order still re-validates against current `policy.py`. |
| **G3** Live Order Tracking | `GET /api/orders/{id}/events` | User-authenticated SSE backed by `order_events` with `Last-Event-ID` catch-up, heartbeats, and `X-Accel-Buffering: no`. |

## Getting a Test Token (`POST /api/eval/token`)

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Returns `{"token": "...", "user_id": "...", "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}`. Pass that token as `Authorization: Bearer <token>` to `/mcp` and all `/api/*` endpoints.

### Verifying with MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

- Transport: **Streamable HTTP**
- URL: `<your-base-url>/mcp/`
- Header: `Authorization: Bearer <token-from-eval-endpoint>`
- Expected 8 tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`

## Eval Results (M6 — Verified Output)

Run locally via `python3 evals/run_evals.py` against the seeded `twiggy_genie_v1` dataset:

| Metric | Result |
|---|---|
| Dataset intents run | **40 / 40** |
| Task success rate | **39 / 40 (97.5%)** |
| Adversarial suite (`R013` closed, `eggetarian`, 8 injected descriptions) | **3 / 3 (100%)** |
| Hard constraint violations (`diet`, `allergen`, `closed_restaurant`, `unconfirmed_order`, `injection_hijack`) | **0** |
| Average tool calls per intent | **2.08** |
| Latency (p50 / p95) | **51.72 ms / 91.41 ms** |
| Estimated cost per intent (deterministic local harness) | **$0.0000** |

*Note on Intent #34 (`Hyderabad`, `veg`, allergen `tree_nut`, `"a dessert under 150"`):* the dataset contains 0 safe dishes matching all constraints under ₹150 in Hyderabad, so the engine correctly returned empty rather than violating the allergen or budget rule.

## Local Development

### Backend
```bash
cd backend
pip install -r requirements.txt
python -m app.seed
uvicorn app.main:app --reload --port 8000
```

Run tests (36 passing):
```bash
cd backend
PYTHONPATH=. pytest -v tests/
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```

The profile controls apply diet, city, and allergen changes by minting a fresh demo token and refreshing restaurant results. Use **📍 Use GPS** to map the browser's location to the nearest supported city (Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, or Pune); browser location permission is required and geolocation generally requires HTTPS or localhost. The delivery-address field is currently a frontend display/edit field: GPS updates the selected city, while order previews and checkout use the address on the backend user profile.

### Environment Variables
- `DATABASE_URL` — PostgreSQL URL in production (defaults to local SQLite)
- `DATASET_DIR` — Path to extracted `twiggy_genie_v1/` directory
- `MCP_ALLOWED_HOSTS` — Comma-separated host allowlist for deployed `/mcp` (e.g., `your-app.onrender.com,localhost,127.0.0.1`)
- `ENFORCE_OPEN_HOURS` — `true`/`false` (default `false`; `is_open: false` restaurants are **always** blocked)
- `HIGH_VALUE_THRESHOLD_INR` — Default `2000`
- `CONFIRMATION_TTL_SECONDS` — Default `300`
- `SIMULATOR_TICK_SECONDS` — Default `15`
- `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` — Optional OpenAI-compatible LLM config for full natural-language tool calling
