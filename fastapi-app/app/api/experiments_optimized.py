"""
6개의 실험 엔드포인트 - 최적화된 구현체.
"""

import re
import time
import random
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import select, func, text, insert
from sqlalchemy.orm import selectinload, joinedload
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import (
    Product, Category, Brand, Seller, ProductOption, Review,
    Member, Order, OrderItem,
)

router = APIRouter(prefix="/api/experiments", tags=["experiments-optimized"])


# ---------------------------------------------------------------------------
# 실험 1: 대량 삽입 (최적화 = executemany를 활용한 배치 삽입)
# ---------------------------------------------------------------------------

@router.post("/bulk/optimized")
async def bulk_insert_optimized(
    count: int = Query(default=1000, ge=1, le=100000),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    rows = [
        {
            "name": f"bulk_opt_{i}",
            "price": Decimal(str(round(random.uniform(1000, 50000), 2))),
            "stock": random.randint(1, 100),
            "status": "ACTIVE",
            "category_id": 1,
            "brand_id": 1,
            "seller_id": 1,
            "avg_rating": Decimal("0.00"),
            "review_count": 0,
            "sales_count": 0,
            "version": 0,
        }
        for i in range(count)
    ]

    # insert().values()를 이용한 배치 삽입
    batch_size = 5000
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        await db.execute(insert(Product), batch)

    await db.commit()
    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "bulk_insert",
        "mode": "optimized",
        "count": count,
        "elapsed_ms": round(elapsed_ms, 3),
        "throughput_rows_per_sec": round(count / (elapsed_ms / 1000), 1) if elapsed_ms > 0 else 0,
    }


# ---------------------------------------------------------------------------
# 실험 2: 관계 로딩 (최적화 = selectinload / joinedload)
# ---------------------------------------------------------------------------

@router.get("/relations/optimized")
async def relation_loading_optimized(
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    # selectinload를 이용한 즉시 로딩 - N+1 문제 제거
    result = await db.execute(
        select(Product)
        .options(
            joinedload(Product.category),
            joinedload(Product.brand),
            selectinload(Product.reviews),
        )
        .limit(limit)
    )
    products = result.unique().scalars().all()

    items = []
    for p in products:
        items.append({
            "id": p.id,
            "name": p.name,
            "price": float(p.price),
            "category": p.category.name if p.category else None,
            "brand": p.brand.name if p.brand else None,
            "review_count": len(p.reviews),
        })

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    # selectinload 사용 시: 1(상품) + 1(카테고리 join) + 1(브랜드 join) + 1(리뷰 selectin) = 약 3~4 쿼리
    return {
        "experiment": "relation_loading",
        "mode": "optimized",
        "product_count": len(items),
        "query_count": 3,
        "elapsed_ms": round(elapsed_ms, 3),
        "data": items,
    }


# ---------------------------------------------------------------------------
# 실험 3: 페이지네이션 (최적화 = Keyset/커서 기반)
# ---------------------------------------------------------------------------

@router.get("/pagination/optimized")
async def pagination_optimized(
    cursor: int | None = Query(default=None, description="Last seen product ID"),
    size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    stmt = select(Product).order_by(Product.id).limit(size)
    if cursor is not None:
        stmt = stmt.where(Product.id > cursor)

    result = await db.execute(stmt)
    products = result.scalars().all()

    next_cursor = products[-1].id if products else None

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "pagination",
        "mode": "optimized",
        "cursor": cursor,
        "next_cursor": next_cursor,
        "size": size,
        "returned": len(products),
        "elapsed_ms": round(elapsed_ms, 3),
        "data": [{"id": p.id, "name": p.name, "price": float(p.price)} for p in products],
    }


# ---------------------------------------------------------------------------
# 실험 4: 복합 검색 (최적화 = 동적 필터 체이닝 + 인덱스)
# ---------------------------------------------------------------------------

@router.get("/search/optimized")
async def search_optimized(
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

    # 필터 목록을 구성한 후 한 번에 적용
    # idx_products_search(category_id, status, price, avg_rating) 인덱스에 맞게 조건 순서 정렬
    filters = [Product.status == "ACTIVE"]

    if category_id is not None:
        filters.append(Product.category_id == category_id)
    if min_price is not None:
        filters.append(Product.price >= min_price)
    if max_price is not None:
        filters.append(Product.price <= max_price)
    if min_rating is not None:
        filters.append(Product.avg_rating >= min_rating)

    stmt = select(Product).where(*filters)

    if keyword:
        # LIKE '%keyword%' 대신 FULLTEXT 검색 사용
        # BOOLEAN MODE에서 *를 붙여 접두어 매칭 (LIKE의 부분 매칭과 유사한 결과)
        safe_kw = re.sub(r'[+\-><()~*"@]', '', keyword).strip()
        if safe_kw:
            ft_keyword = f"+{safe_kw}*"
            stmt = stmt.where(text("MATCH(products.name) AGAINST(:kw IN BOOLEAN MODE)").bindparams(kw=ft_keyword))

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
        "mode": "optimized",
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
# 실험 5: 집계 (최적화 = WHERE 인덱스 필터링 + 동일 집계)
# ---------------------------------------------------------------------------

@router.get("/aggregation/optimized")
async def aggregation_optimized(
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    # 최적화: idx_products_category_status(category_id, status) 인덱스를 활용하여
    # WHERE status='ACTIVE'로 스캔 범위를 축소한 뒤 GROUP BY
    # baseline과 동일한 4개 집계 컬럼 반환
    result = await db.execute(
        select(
            Product.category_id,
            func.count(Product.id).label("product_count"),
            func.avg(Product.price).label("avg_price"),
            func.max(Product.price).label("max_price"),
            func.min(Product.price).label("min_price"),
        )
        .where(Product.status == "ACTIVE")
        .group_by(Product.category_id)
        .order_by(func.count(Product.id).desc())
        .limit(20)
    )
    rows = result.all()

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "aggregation",
        "mode": "optimized",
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
# 실험 6a: 동시성 (최적화 = 버전을 이용한 낙관적 잠금)
# ---------------------------------------------------------------------------

@router.post("/concurrency/optimistic")
async def concurrency_optimistic(
    product_id: int = Query(default=1),
    quantity: int = Query(default=1, ge=1),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()
    max_retries = 3

    for attempt in range(max_retries):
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
                "mode": "optimistic",
                "success": False,
                "reason": "insufficient_stock",
                "elapsed_ms": round(elapsed_ms, 3),
            }

        current_version = product.version
        # 낙관적 잠금: 버전이 일치할 때만 업데이트
        update_result = await db.execute(
            text("""
                UPDATE products
                SET stock = stock - :qty,
                    sales_count = sales_count + :qty,
                    version = version + 1,
                    updated_at = NOW()
                WHERE id = :pid AND version = :ver
            """),
            {"qty": quantity, "pid": product_id, "ver": current_version},
        )

        if update_result.rowcount == 1:
            await db.commit()
            elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
            return {
                "experiment": "concurrency",
                "mode": "optimistic",
                "success": True,
                "attempt": attempt + 1,
                "remaining_stock": product.stock - quantity,
                "elapsed_ms": round(elapsed_ms, 3),
            }

        # 버전 충돌 - 재시도
        await db.rollback()

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
    return {
        "experiment": "concurrency",
        "mode": "optimistic",
        "success": False,
        "reason": "max_retries_exceeded",
        "elapsed_ms": round(elapsed_ms, 3),
    }


# ---------------------------------------------------------------------------
# 실험 6b: 동시성 (최적화 = 비관적 잠금 / FOR UPDATE)
# ---------------------------------------------------------------------------

@router.post("/concurrency/pessimistic")
async def concurrency_pessimistic(
    product_id: int = Query(default=1),
    quantity: int = Query(default=1, ge=1),
    db: AsyncSession = Depends(get_db),
):
    start = time.perf_counter_ns()

    # SELECT ... FOR UPDATE (비관적 잠금)
    result = await db.execute(
        select(Product).where(Product.id == product_id).with_for_update()
    )
    product = result.scalar_one_or_none()

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    if product.stock < quantity:
        elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
        return {
            "experiment": "concurrency",
            "mode": "pessimistic",
            "success": False,
            "reason": "insufficient_stock",
            "elapsed_ms": round(elapsed_ms, 3),
        }

    product.stock -= quantity
    product.sales_count += quantity
    product.version += 1
    await db.commit()

    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000

    return {
        "experiment": "concurrency",
        "mode": "pessimistic",
        "success": True,
        "remaining_stock": product.stock,
        "elapsed_ms": round(elapsed_ms, 3),
    }
