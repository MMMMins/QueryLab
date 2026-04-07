import contextvars
import time
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.config import (
    DATABASE_URL, QUERYLAB_MODE, POOL_SIZE,
    POOL_MAX_OVERFLOW, POOL_RECYCLE, POOL_PRE_PING, POOL_TIMEOUT,
)

engine = create_async_engine(
    DATABASE_URL,
    echo=(QUERYLAB_MODE == "debug"),
    pool_size=POOL_SIZE,
    max_overflow=POOL_MAX_OVERFLOW,
    pool_recycle=POOL_RECYCLE,
    pool_pre_ping=POOL_PRE_PING,
    pool_timeout=POOL_TIMEOUT,
)

async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

_pool_metrics: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "querylab_pool_metrics", default=None
)


def begin_pool_metrics():
    """Start per-request pool timing instrumentation for benchmark endpoints."""
    metrics: dict[str, Any] = {
        "pool_wait_ms": 0.0,
        "connection_hold_ms": 0.0,
        "checkout_count": 0,
        "_requested_at_ns": None,
        "_checkout_at_ns": None,
    }
    token = _pool_metrics.set(metrics)
    return token, metrics


def mark_pool_request() -> None:
    """Mark the point where the current task starts waiting for a DB connection."""
    metrics = _pool_metrics.get()
    if metrics is not None:
        metrics["_requested_at_ns"] = time.perf_counter_ns()


def snapshot_pool_metrics(metrics: dict[str, Any] | None) -> dict[str, float | int]:
    if not metrics:
        return {"pool_wait_ms": 0.0, "connection_hold_ms": 0.0, "checkout_count": 0}
    return {
        "pool_wait_ms": round(float(metrics.get("pool_wait_ms", 0.0)), 3),
        "connection_hold_ms": round(float(metrics.get("connection_hold_ms", 0.0)), 3),
        "checkout_count": int(metrics.get("checkout_count", 0)),
    }


def end_pool_metrics(token) -> None:
    _pool_metrics.reset(token)


@event.listens_for(engine.sync_engine, "checkout")
def _record_pool_checkout(dbapi_connection, connection_record, connection_proxy):
    metrics = _pool_metrics.get()
    if metrics is None:
        return
    now = time.perf_counter_ns()
    requested_at = metrics.get("_requested_at_ns") or now
    metrics["pool_wait_ms"] += (now - requested_at) / 1_000_000
    metrics["_checkout_at_ns"] = now
    metrics["checkout_count"] += 1


@event.listens_for(engine.sync_engine, "checkin")
def _record_pool_checkin(dbapi_connection, connection_record):
    metrics = _pool_metrics.get()
    if metrics is None:
        return
    checkout_at = metrics.get("_checkout_at_ns")
    if checkout_at is None:
        return
    now = time.perf_counter_ns()
    metrics["connection_hold_ms"] += (now - checkout_at) / 1_000_000
    metrics["_checkout_at_ns"] = None


async def get_db():
    async with async_session() as session:
        yield session
