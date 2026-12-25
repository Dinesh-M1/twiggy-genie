from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from .commerce import ORDER_NEXT_STATE, advance_order_status
from .config import SIMULATOR_TICK_SECONDS
from .db import SessionLocal
from .models import Order

logger = logging.getLogger(__name__)


def tick_active_orders_once() -> int:
    """Advance every non-terminal order by one state step. Returns count advanced."""
    active_states = list(ORDER_NEXT_STATE.keys())
    with SessionLocal() as db:
        order_ids = list(
            db.scalars(select(Order.id).where(Order.status.in_(active_states))).all()
        )
        advanced = 0
        for oid in order_ids:
            if advance_order_status(db, oid) is not None:
                advanced += 1
        return advanced


async def run_order_simulator(stop_event: asyncio.Event, interval_seconds: int = SIMULATOR_TICK_SECONDS) -> None:
    while not stop_event.is_set():
        try:
            count = await asyncio.to_thread(tick_active_orders_once)
            if count:
                logger.info("Order simulator advanced %d order(s)", count)
        except Exception:
            logger.exception("Order simulator tick failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            pass
