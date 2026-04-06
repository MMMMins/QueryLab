"""
6개의 실험 엔드포인트 - 베이스라인(기본) 구현체.
각 엔드포인트는 시간 측정을 위해 elapsed_ms를 반환한다.
"""

import re
import time
import random
from decimal import Decimal
from datetime import datetime

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import select, func, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import (
    Product, Category, Brand, Seller, ProductOption, Review,
    Member, Order, OrderItem,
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
