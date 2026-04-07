import json
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any


def now_ns() -> int:
    return time.perf_counter_ns()


def ms_since(start_ns: int) -> float:
    return (time.perf_counter_ns() - start_ns) / 1_000_000


def round_ms(value: float) -> float:
    return round(float(value), 3)


def json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def product_card(product) -> dict[str, Any]:
    return {
        "id": product.id,
        "name": product.name,
        "price": float(product.price),
        "discount_price": float(product.discount_price) if product.discount_price is not None else None,
        "avg_rating": float(product.avg_rating),
        "review_count": product.review_count,
    }


def row_card(row) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "price": float(row.price),
        "discount_price": float(row.discount_price) if row.discount_price is not None else None,
        "avg_rating": float(row.avg_rating),
        "review_count": row.review_count,
    }


def response_size_bytes(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, default=json_safe).encode("utf-8"))

