"""
10개의 실험 엔드포인트 - 베이스라인(기본) 구현체.
각 엔드포인트는 시간 측정을 위해 elapsed_ms를 반환한다.
"""

import asyncio
import json
import re
import time
import random
from decimal import Decimal
from fastapi import APIRouter, Depends, Query, HTTPException, Response
from sqlalchemy import select, func
from sqlalchemy.orm import joinedload
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import (
    async_session, begin_pool_metrics, end_pool_metrics, get_db,
    mark_pool_request, snapshot_pool_metrics, POOL_SIZE, POOL_MAX_OVERFLOW,
)
from app.models import Product, Category, Brand, Seller, Review
from app.api.experiment_helpers import (
    json_safe, ms_since, now_ns, product_card, response_size_bytes, round_ms,
)

router = APIRouter(prefix="/api/experiments", tags=["experiments"])


# ---------------------------------------------------------------------------
# 실험 1: 대량 삽입 (베이스라인 = 단일 행 루프)
# ---------------------------------------------------------------------------

@router.post("/bulk")
async def bulk_insert_baseline(
    count: int = Query(default=1000, ge=1, le=100000),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    for i in range(count):
        product = Product(
            name=f"bulk_test_{i}",
            price=Decimal(str(round(random.uniform(1000, 50000), 2))),
            stock=random.randint(1, 100),
            status="ACTIVE",
            category_id=1,
            brand_id=1,
            seller_id=1,
            avg_rating=Decimal("0.00"),
            review_count=0,
            sales_count=0,
            version=0,
        )
        db.add(product)
        await db.flush()

    await db.commit()
    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "bulk_insert",
        "mode": "baseline",
        "count": count,
        "elapsed_ms": round(elapsed_ms, 3),
        "throughput_rows_per_sec": round(count / (elapsed_ms / 1000), 1) if elapsed_ms > 0 else 0,
    }


# ---------------------------------------------------------------------------
# 실험 2: 관계 로딩 (베이스라인 = 지연 로딩 → N+1)
# ---------------------------------------------------------------------------

@router.get("/relations")
async def relation_loading_baseline(
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    # 지연 로딩: 상품을 가져온 후 관계를 하나씩 접근 (N+1)
    result = await db.execute(
        select(Product).limit(limit)
    )
    products = result.scalars().all()

    items = []
    query_count = 1
    for p in products:
        # 각 접근마다 별도 쿼리가 발생 (N+1)
        cat_result = await db.execute(select(Category).where(Category.id == p.category_id))
        cat = cat_result.scalar_one_or_none()

        brand_result = await db.execute(select(Brand).where(Brand.id == p.brand_id))
        brand = brand_result.scalar_one_or_none()

        reviews_result = await db.execute(
            select(Review).where(Review.product_id == p.id).limit(5)
        )
        reviews = reviews_result.scalars().all()

        query_count += 3  # 상품당 카테고리 + 브랜드 + 리뷰

        items.append({
            "id": p.id,
            "name": p.name,
            "price": float(p.price),
            "category": cat.name if cat else None,
            "brand": brand.name if brand else None,
            "review_count": len(reviews),
        })

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "relation_loading",
        "mode": "baseline",
        "product_count": len(items),
        "query_count": query_count,
        "elapsed_ms": round(elapsed_ms, 3),
        "data": items,
    }


# ---------------------------------------------------------------------------
# 실험 3: 페이지네이션 (베이스라인 = OFFSET/LIMIT)
# ---------------------------------------------------------------------------

@router.get("/pagination")
async def pagination_baseline(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    offset = (page - 1) * size
    result = await db.execute(
        select(Product)
        .order_by(Product.id)
        .offset(offset)
        .limit(size)
    )
    products = result.scalars().all()

    count_result = await db.execute(select(func.count(Product.id)))
    total = count_result.scalar()

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "pagination",
        "mode": "baseline",
        "page": page,
        "size": size,
        "total": total,
        "returned": len(products),
        "elapsed_ms": round(elapsed_ms, 3),
        "data": [{"id": p.id, "name": p.name, "price": float(p.price)} for p in products],
    }


# ---------------------------------------------------------------------------
# 실험 4: 복합 검색 (베이스라인 = 단순 WHERE)
# ---------------------------------------------------------------------------

@router.get("/search")
async def search_baseline(
    keyword: str | None = Query(default=None),
    category_id: int | None = Query(default=None),
    min_price: float | None = Query(default=None),
    max_price: float | None = Query(default=None),
    min_rating: float | None = Query(default=None),
    seller_region_id: int | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    # 기본: 단순 LIKE 조건으로 쿼리 구성, 인덱스 최적화 없음
    stmt = select(Product).where(Product.status == "ACTIVE")

    if keyword:
        # LIKE '%keyword%' — 앞뒤 와일드카드라 인덱스 사용 불가, 풀 스캔
        safe_keyword = re.sub(r"([%_\\])", r"\\\1", keyword)
        stmt = stmt.where(Product.name.like(f"%{safe_keyword}%"))
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if min_price is not None:
        stmt = stmt.where(Product.price >= min_price)
    if max_price is not None:
        stmt = stmt.where(Product.price <= max_price)
    if min_rating is not None:
        stmt = stmt.where(Product.avg_rating >= min_rating)
    if seller_region_id is not None:
        stmt = stmt.join(Seller, Product.seller_id == Seller.id).where(
            Seller.region_id == seller_region_id
        )

    stmt = stmt.limit(limit)
    result = await db.execute(stmt)
    products = result.scalars().all()

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "complex_search",
        "mode": "baseline",
        "filters": {
            "keyword": keyword,
            "category_id": category_id,
            "min_price": min_price,
            "max_price": max_price,
            "min_rating": min_rating,
            "seller_region_id": seller_region_id,
        },
        "returned": len(products),
        "elapsed_ms": round(elapsed_ms, 3),
        "data": [{"id": p.id, "name": p.name, "price": float(p.price)} for p in products],
    }


# ---------------------------------------------------------------------------
# 실험 5: 집계 (베이스라인 = 단순 GROUP BY)
# ---------------------------------------------------------------------------

@router.get("/aggregation")
async def aggregation_baseline(
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    # 기본 GROUP BY — WHERE 없이 전체 테이블 스캔
    result = await db.execute(
        select(
            Product.category_id,
            func.count(Product.id).label("product_count"),
            func.avg(Product.price).label("avg_price"),
            func.max(Product.price).label("max_price"),
            func.min(Product.price).label("min_price"),
        )
        .group_by(Product.category_id)
        .order_by(func.count(Product.id).desc())
        .limit(20)
    )
    rows = result.all()

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "aggregation",
        "mode": "baseline",
        "category_count": len(rows),
        "elapsed_ms": round(elapsed_ms, 3),
        "data": [
            {
                "category_id": r.category_id,
                "product_count": r.product_count,
                "avg_price": round(float(r.avg_price), 2) if r.avg_price else 0,
                "max_price": float(r.max_price) if r.max_price else 0,
                "min_price": float(r.min_price) if r.min_price else 0,
            }
            for r in rows
        ],
    }


# ---------------------------------------------------------------------------
# 실험 6: 동시성 (베이스라인 = 잠금 없음, 갱신 손실 가능)
# ---------------------------------------------------------------------------

@router.post("/concurrency")
async def concurrency_baseline(
    product_id: int = Query(default=1),
    quantity: int = Query(default=1, ge=1),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    # 잠금 없음 - 경쟁 조건 발생 가능
    result = await db.execute(
        select(Product).where(Product.id == product_id)
    )
    product = result.scalar_one_or_none()

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    if product.stock < quantity:
        elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
        return {
            "experiment": "concurrency",
            "mode": "baseline",
            "success": False,
            "reason": "insufficient_stock",
            "elapsed_ms": round(elapsed_ms, 3),
        }

    # 잠금 없이 직접 업데이트 (갱신 손실 문제)
    product.stock -= quantity
    product.sales_count += quantity
    await db.commit()

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "concurrency",
        "mode": "baseline",
        "success": True,
        "remaining_stock": product.stock,
        "elapsed_ms": round(elapsed_ms, 3),
    }


# ---------------------------------------------------------------------------
# 벤치마크 유틸: 재고 리셋 (동시성 부하 테스트 전 호출)
# ---------------------------------------------------------------------------

@router.get("/concurrency/stock")
async def get_stock(
    product_id: int = Query(default=1),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Product).where(Product.id == product_id)
    )
    product = result.scalar_one_or_none()

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    return {"product_id": product_id, "stock": product.stock, "version": product.version}


@router.put("/concurrency/reset-stock")
async def reset_stock(
    product_id: int = Query(default=1),
    stock: int = Query(default=10000),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Product).where(Product.id == product_id)
    )
    product = result.scalar_one_or_none()

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    product.stock = stock
    product.version = 0
    await db.commit()

    return {"product_id": product_id, "stock": stock, "version": 0}


# ---------------------------------------------------------------------------
# 실험 7: 컬럼 프로젝션 (베이스라인 = 전체 ORM 객체 hydrate)
# ---------------------------------------------------------------------------

@router.get("/projection")
async def projection_baseline(
    limit: int = Query(default=5000, ge=1, le=20000),
    db: AsyncSession = Depends(get_db),
):
    start = now_ns()

    query_start = now_ns()
    result = await db.execute(
        select(Product)
        .where(Product.status == "ACTIVE")
        .order_by(Product.id)
        .limit(limit)
    )
    products = result.scalars().all()
    query_ms = ms_since(query_start)

    transform_start = now_ns()
    data = [product_card(p) for p in products]
    transform_ms = ms_since(transform_start)

    return {
        "experiment": "projection",
        "mode": "baseline",
        "rows": len(data),
        "selected_columns": "all_product_columns",
        "query_ms": round_ms(query_ms),
        "transform_ms": round_ms(transform_ms),
        "response_bytes": response_size_bytes(data),
        "elapsed_ms": round_ms(ms_since(start)),
        "data": data,
    }


# ---------------------------------------------------------------------------
# 실험 8: 로딩 전략 (베이스라인 = 다중 joinedload)
# ---------------------------------------------------------------------------

@router.get("/loader-strategy")
async def loader_strategy_baseline(
    limit: int = Query(default=200, ge=1, le=500),
    target_n: int = Query(default=500, ge=1, le=5000),
    db: AsyncSession = Depends(get_db),
):
    start = now_ns()

    query_start = now_ns()
    result = await db.execute(
        select(Product)
        .where(Product.id <= target_n)
        .options(joinedload(Product.reviews), joinedload(Product.options))
        .order_by(Product.id)
        .limit(limit)
    )
    products = result.unique().scalars().all()
    query_ms = ms_since(query_start)

    transform_start = now_ns()
    items = []
    total_reviews = 0
    total_options = 0
    joined_row_upper_bound = 0
    for product in products:
        reviews = product.reviews
        options = product.options
        review_count = len(reviews)
        option_count = len(options)
        total_reviews += review_count
        total_options += option_count
        joined_row_upper_bound += max(1, review_count) * max(1, option_count)
        items.append({
            "id": product.id,
            "name": product.name,
            "review_count": review_count,
            "option_count": option_count,
            "reviews": [{"id": r.id, "rating": r.rating} for r in reviews[:3]],
            "options": [{"id": o.id, "name": o.option_name, "value": o.option_value} for o in options[:3]],
        })
    transform_ms = ms_since(transform_start)
    selectin_row_count = len(products) + total_reviews + total_options

    return {
        "experiment": "loader_strategy",
        "mode": "baseline_joinedload",
        "products": len(products),
        "reviews": total_reviews,
        "options": total_options,
        "query_count": 1,
        "joined_row_upper_bound": joined_row_upper_bound,
        "estimated_joined_rows": joined_row_upper_bound,
        "selectin_row_count": selectin_row_count,
        "estimated_selectin_rows": selectin_row_count,
        "query_ms": round_ms(query_ms),
        "transform_ms": round_ms(transform_ms),
        "elapsed_ms": round_ms(ms_since(start)),
        "data": items,
    }


# ---------------------------------------------------------------------------
# 실험 9: 커넥션 풀 점유 (베이스라인 = 후처리 중 커넥션 점유)
# ---------------------------------------------------------------------------

@router.get("/pool-pressure")
async def pool_pressure_baseline(
    rows: int = Query(default=100, ge=1, le=1000),
    post_ms: int = Query(default=80, ge=0, le=1000),
):
    start = now_ns()
    token, pool_metrics = begin_pool_metrics()
    data = []
    db_ms = 0.0
    post_process_ms = 0.0
    try:
        async with async_session() as db:
            db_start = now_ns()
            mark_pool_request()
            result = await db.execute(
                select(Product.id, Product.name, Product.price)
                .order_by(Product.id)
                .limit(rows)
            )
            data = [
                {"id": r.id, "name": r.name, "price": float(r.price)}
                for r in result.all()
            ]
            db_ms = ms_since(db_start)

            post_start = now_ns()
            await asyncio.sleep(post_ms / 1000)
            checksum = sum(item["id"] for item in data)
            post_process_ms = ms_since(post_start)
        pool_snapshot = snapshot_pool_metrics(pool_metrics)
    finally:
        end_pool_metrics(token)

    return {
        "experiment": "pool_pressure",
        "mode": "baseline_hold_connection",
        "rows": len(data),
        "checksum": checksum if data else 0,
        "db_ms": round_ms(db_ms),
        "post_process_ms": round_ms(post_process_ms),
        "elapsed_ms": round_ms(ms_since(start)),
        "pool_size": POOL_SIZE,
        "max_overflow": POOL_MAX_OVERFLOW,
        **pool_snapshot,
    }


# ---------------------------------------------------------------------------
# 실험 10: 직렬화 비용 경계 (베이스라인 = 전체 ORM 객체 기반 payload)
# ---------------------------------------------------------------------------

@router.get("/serialization")
async def serialization_baseline(
    rows: int = Query(default=5000, ge=1, le=20000),
    shape: str = Query(default="flat", pattern="^(flat|nested)$"),
    db: AsyncSession = Depends(get_db),
):
    start = now_ns()

    query_start = now_ns()
    stmt = select(Product).where(Product.status == "ACTIVE").order_by(Product.id).limit(rows)
    if shape == "nested":
        stmt = stmt.options(joinedload(Product.options), joinedload(Product.reviews))
    result = await db.execute(stmt)
    products = result.unique().scalars().all() if shape == "nested" else result.scalars().all()
    query_ms = ms_since(query_start)

    transform_start = now_ns()
    if shape == "nested":
        data = [
            {
                **product_card(product),
                "options": [
                    {"id": option.id, "name": option.option_name, "value": option.option_value}
                    for option in product.options[:3]
                ],
                "reviews": [
                    {"id": review.id, "rating": review.rating, "created_at": review.created_at}
                    for review in product.reviews[:3]
                ],
            }
            for product in products
        ]
    else:
        data = [
            {
                **product_card(product),
                "status": product.status,
                "stock": product.stock,
                "sales_count": product.sales_count,
                "description": product.description,
                "created_at": product.created_at,
            }
            for product in products
        ]
    transform_ms = ms_since(transform_start)

    payload = {
        "experiment": "serialization",
        "mode": "baseline_orm_payload",
        "rows": len(data),
        "shape": shape,
        "data": data,
    }
    serialize_start = now_ns()
    body = json.dumps(payload, ensure_ascii=False, default=json_safe, separators=(",", ":")).encode("utf-8")
    serialize_ms = ms_since(serialize_start)
    elapsed_ms = ms_since(start)

    headers = {
        "X-QueryLab-Query-Ms": str(round_ms(query_ms)),
        "X-QueryLab-Transform-Ms": str(round_ms(transform_ms)),
        "X-QueryLab-Serialize-Ms": str(round_ms(serialize_ms)),
        "X-QueryLab-Payload-Bytes": str(len(body)),
        "X-QueryLab-Elapsed-Ms": str(round_ms(elapsed_ms)),
    }
    return Response(content=body, media_type="application/json", headers=headers)
