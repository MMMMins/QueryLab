"""
QueryLab 시드 데이터 생성기
- 재현성을 위해 SEED=42 사용
- 개발/테스트용 1/100 규모 지원 (--small)
- 데이터 분포 선택 지원 (--distribution uniform|zipfian)
"""

import argparse
import random
import time
from datetime import datetime, timedelta
from decimal import Decimal

import numpy as np

try:
    import asyncmy
    import asyncio
except ImportError:
    asyncmy = None

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(description="QueryLab 시드 데이터 생성기")
    parser.add_argument("--small", action="store_true", help="개발용 1/100 규모")
    parser.add_argument(
        "--distribution", choices=["uniform", "zipfian"], default="uniform",
        help="데이터 분포 (기본값: uniform)",
    )
    parser.add_argument(
        "--benchmark-profile", choices=["standard", "extended"], default="standard",
        help="벤치마크 데이터 상황 프로필 (기본값: standard)",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3306)
    parser.add_argument("--user", default="querylab")
    parser.add_argument("--password", default="querylab_pass")
    parser.add_argument("--database", default="querylab_fastapi")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--clean", action="store_true", help="삽입 전 모든 테이블 초기화")
    return parser.parse_args()


# ---------------------------------------------------------------------------
# 규모 정의 (기획서 7.5)
# ---------------------------------------------------------------------------

FULL_SCALE = {
    "seller_regions": 20,
    "categories": 200,
    "brands": 500,
    "sellers": 10_000,
    "members": 100_000,
    "products": 1_000_000,
    "options_per_product": 3,
    "reviews_per_product": 5,
    "orders": 500_000,
    "items_per_order": 3,
}

SMALL_SCALE = {k: max(v // 100, 2) for k, v in FULL_SCALE.items()}
SMALL_SCALE["seller_regions"] = 5
SMALL_SCALE["categories"] = 20
SMALL_SCALE["brands"] = 10


def is_small_scale(scale):
    return scale["products"] <= SMALL_SCALE["products"]


def extended_profile_config(scale, profile):
    """Return deterministic fixture settings for new QueryLab experiments."""
    small = is_small_scale(scale)
    target_products = min(200 if small else 500, scale["products"])
    return {
        "enabled": profile == "extended",
        "target_products": target_products,
        "reviews_per_target": 50,
        "options_per_target": 15,
        "description_min": 256 if small else 512,
        "description_max": 1024 if small else 2048,
    }


def make_description(product_index, profile_cfg):
    if not profile_cfg["enabled"] or product_index % 3 != 0:
        return None
    span = profile_cfg["description_max"] - profile_cfg["description_min"]
    target_len = profile_cfg["description_min"] + (product_index * 37) % max(span, 1)
    seed = f"상품 {product_index} 상세 설명 성능 측정 payload "
    return (seed * ((target_len // len(seed)) + 1))[:target_len]


# ---------------------------------------------------------------------------
# Zipfian 헬퍼
# ---------------------------------------------------------------------------

def zipfian_choices(n, max_val, rng, a=1.5):
    """Zipf 분포를 따르는 [1, max_val] 범위의 정수 n개를 반환한다."""
    raw = rng.zipf(a, size=n * 2)
    filtered = raw[(raw >= 1) & (raw <= max_val)]
    while len(filtered) < n:
        extra = rng.zipf(a, size=n)
        extra = extra[(extra >= 1) & (extra <= max_val)]
        filtered = np.concatenate([filtered, extra])
    return filtered[:n].tolist()


# ---------------------------------------------------------------------------
# 데이터 생성 함수
# ---------------------------------------------------------------------------

def gen_seller_regions(scale):
    regions = [
        "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
        "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남",
        "제주", "수도권", "영남", "호남",
    ]
    return [(regions[i % len(regions)],) for i in range(scale["seller_regions"])]


def gen_categories(scale):
    """3단계 깊이의 카테고리 트리를 생성한다."""
    rows = []
    cat_id = 0
    depth0_names = [
        "전자제품", "패션", "식품", "가구", "스포츠", "도서", "뷰티", "자동차",
        "완구", "음악", "영화", "건강", "여행", "반려동물", "문구", "주방",
        "인테리어", "디지털", "유아", "생활",
    ]
    per_depth0 = max(1, scale["categories"] // 20)

    for d0_idx in range(min(20, scale["categories"])):
        cat_id += 1
        d0_id = cat_id
        rows.append((depth0_names[d0_idx % len(depth0_names)], 0, None, d0_idx))
        for d1_idx in range(per_depth0):
            if cat_id >= scale["categories"]:
                break
            cat_id += 1
            d1_id = cat_id
            rows.append((f"{depth0_names[d0_idx % len(depth0_names)]}-sub{d1_idx}", 1, d0_id, d1_idx))
            cat_id += 1
            if cat_id <= scale["categories"]:
                rows.append((f"{depth0_names[d0_idx % len(depth0_names)]}-sub{d1_idx}-detail", 2, d1_id, 0))
    return rows[:scale["categories"]]


def gen_brands(scale, rng):
    prefixes = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta", "Eta", "Theta"]
    suffixes = ["Tech", "Style", "Life", "Pro", "Plus", "Max", "Core", "Lab"]
    rows = []
    for i in range(scale["brands"]):
        name = f"{prefixes[i % len(prefixes)]}{suffixes[(i // len(prefixes)) % len(suffixes)]}{i}"
        logo = f"https://logo.example.com/{i}.png" if rng.random() > 0.3 else None
        rows.append((name, logo))
    return rows


def gen_sellers(scale, rng, distribution, np_rng):
    rows = []
    max_region = scale["seller_regions"]
    if distribution == "zipfian":
        region_ids = zipfian_choices(scale["sellers"], max_region, np_rng)
    else:
        region_ids = [rng.randint(1, max_region) for _ in range(scale["sellers"])]

    for i in range(scale["sellers"]):
        name = f"판매자_{i:06d}"
        biz_num = f"{rng.randint(100, 999)}-{rng.randint(10, 99)}-{rng.randint(10000, 99999)}"
        rating = round(Decimal(str(rng.uniform(1.0, 5.0))), 2)
        rows.append((name, biz_num, region_ids[i], float(rating)))
    return rows


def gen_members(scale, rng):
    rows = []
    base_date = datetime(2023, 1, 1)
    for i in range(scale["members"]):
        email = f"user{i:08d}@querylab.test"
        nickname = f"유저{i}"
        created = base_date + timedelta(days=rng.randint(0, 730))
        rows.append((email, nickname, created))
    return rows


def gen_products(scale, rng, distribution, np_rng, benchmark_profile="standard"):
    rows = []
    max_cat = scale["categories"]
    max_brand = scale["brands"]
    max_seller = scale["sellers"]
    n = scale["products"]

    if distribution == "zipfian":
        cat_ids = zipfian_choices(n, max_cat, np_rng)
        brand_ids = zipfian_choices(n, max_brand, np_rng)
        seller_ids = zipfian_choices(n, max_seller, np_rng)
    else:
        cat_ids = [rng.randint(1, max_cat) for _ in range(n)]
        brand_ids = [rng.randint(1, max_brand) for _ in range(n)]
        seller_ids = [rng.randint(1, max_seller) for _ in range(n)]

    statuses = ["ACTIVE"] * 85 + ["INACTIVE"] * 10 + ["SOLD_OUT"] * 5
    base_date = datetime(2023, 1, 1)
    profile_cfg = extended_profile_config(scale, benchmark_profile)

    for i in range(n):
        name = f"상품_{i:08d}"
        price = round(rng.uniform(1000, 500000), 2)
        discount = round(price * rng.uniform(0.7, 0.95), 2) if rng.random() > 0.5 else None
        stock = rng.randint(0, 1000)
        # Extended profile reserves first target products for deterministic high-fanout tests.
        is_target = profile_cfg["enabled"] and i < profile_cfg["target_products"]
        status = "ACTIVE" if is_target else rng.choice(statuses)
        avg_rating = round(rng.uniform(1.0, 5.0), 2)
        review_count = profile_cfg["reviews_per_target"] if is_target else rng.randint(0, 100)
        sales_count = rng.randint(0, 10000)
        created = base_date + timedelta(days=rng.randint(0, 730))
        description = make_description(i, profile_cfg)
        rows.append((
            name, description, price, discount, stock, status,
            cat_ids[i], brand_ids[i], seller_ids[i],
            avg_rating, review_count, sales_count, created, created, 0,
        ))
    return rows


def gen_product_options(scale, rng, benchmark_profile="standard"):
    rows = []
    option_names = ["색상", "사이즈", "재질"]
    color_vals = ["빨강", "파랑", "검정", "흰색", "회색"]
    size_vals = ["S", "M", "L", "XL", "XXL"]
    material_vals = ["면", "폴리", "울", "가죽", "나일론"]
    val_map = [color_vals, size_vals, material_vals]

    n_products = scale["products"]
    opts_per = scale["options_per_product"]
    profile_cfg = extended_profile_config(scale, benchmark_profile)

    for pid in range(1, n_products + 1):
        n_opts = profile_cfg["options_per_target"] if profile_cfg["enabled"] and pid <= profile_cfg["target_products"] else rng.randint(1, opts_per)
        for j in range(n_opts):
            oname = option_names[j % 3]
            ovalue = rng.choice(val_map[j % 3])
            add_price = round(rng.uniform(0, 5000), 2) if rng.random() > 0.5 else 0
            stock = rng.randint(0, 200)
            rows.append((pid, oname, ovalue, add_price, stock))
    return rows


def gen_reviews(scale, rng, distribution, np_rng, benchmark_profile="standard"):
    rows = []
    n_products = scale["products"]
    n_members = scale["members"]
    reviews_per = scale["reviews_per_product"]
    base_date = datetime(2023, 6, 1)
    profile_cfg = extended_profile_config(scale, benchmark_profile)

    for pid in range(1, n_products + 1):
        n_reviews = profile_cfg["reviews_per_target"] if profile_cfg["enabled"] and pid <= profile_cfg["target_products"] else rng.randint(0, reviews_per)
        for _ in range(n_reviews):
            if distribution == "zipfian":
                mid = min(zipfian_choices(1, n_members, np_rng)[0], n_members)
            else:
                mid = rng.randint(1, n_members)
            rating = rng.randint(1, 5)
            content = f"리뷰 내용 - 상품{pid}" if rng.random() > 0.3 else None
            created = base_date + timedelta(days=rng.randint(0, 365))
            rows.append((pid, mid, rating, content, created))
    return rows


def gen_orders_and_items(scale, rng, distribution, np_rng):
    orders = []
    items = []
    n_members = scale["members"]
    n_products = scale["products"]
    n_orders = scale["orders"]
    items_per = scale["items_per_order"]
    base_date = datetime(2023, 6, 1)
    statuses = ["PENDING", "CONFIRMED", "COMPLETED", "CANCELLED"]

    if distribution == "zipfian":
        member_ids = zipfian_choices(n_orders, n_members, np_rng)
    else:
        member_ids = [rng.randint(1, n_members) for _ in range(n_orders)]

    for oid in range(n_orders):
        n_items = rng.randint(1, items_per)
        total = Decimal("0")
        order_items = []
        for _ in range(n_items):
            pid = rng.randint(1, n_products)
            qty = rng.randint(1, 5)
            unit_price = round(Decimal(str(rng.uniform(1000, 100000))), 2)
            total += unit_price * qty
            order_items.append((pid, None, qty, float(unit_price)))
        status = rng.choice(statuses)
        ordered = base_date + timedelta(days=rng.randint(0, 365))
        orders.append((member_ids[oid], float(total), status, ordered))
        items.append(order_items)
    return orders, items


# ---------------------------------------------------------------------------
# asyncmy를 통한 배치 삽입
# ---------------------------------------------------------------------------

BATCH_SIZE = 5000


async def batch_insert(conn, table, columns, rows, batch_size=BATCH_SIZE):
    if not rows:
        return
    placeholders = ", ".join(["%s"] * len(columns))
    cols = ", ".join(columns)
    sql = f"INSERT INTO {table} ({cols}) VALUES ({placeholders})"
    async with conn.cursor() as cur:
        for i in range(0, len(rows), batch_size):
            batch = rows[i:i + batch_size]
            await cur.executemany(sql, batch)
        await conn.commit()


async def batch_insert_orders(conn, orders, all_items, batch_size=BATCH_SIZE):
    """주문을 삽입한 후 올바른 order_id 외래키로 주문 항목을 삽입한다."""
    order_cols = "member_id, total_amount, status, ordered_at"
    item_cols = "order_id, product_id, option_id, quantity, unit_price"

    async with conn.cursor() as cur:
        for i in range(0, len(orders), batch_size):
            batch_orders = orders[i:i + batch_size]
            batch_items_groups = all_items[i:i + batch_size]

            await cur.executemany(
                f"INSERT INTO orders ({order_cols}) VALUES (%s, %s, %s, %s)",
                batch_orders,
            )
            # 이 배치의 첫 번째 auto_increment id를 가져옴
            await cur.execute("SELECT LAST_INSERT_ID()")
            (first_id,) = await cur.fetchone()
            # LAST_INSERT_ID는 executemany의 경우 배치 첫 번째 id를 반환
            item_rows = []
            for idx, order_items in enumerate(batch_items_groups):
                oid = first_id + idx
                for pid, opt, qty, price in order_items:
                    item_rows.append((oid, pid, opt, qty, price))

            if item_rows:
                await cur.executemany(
                    f"INSERT INTO order_items ({item_cols}) VALUES (%s, %s, %s, %s, %s)",
                    item_rows,
                )
            await conn.commit()


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------

async def main():
    args = parse_args()
    scale = SMALL_SCALE if args.small else FULL_SCALE

    rng = random.Random(args.seed)
    np_rng = np.random.default_rng(args.seed)

    print(f"=== QueryLab Seed Generator ===")
    print(f"Scale: {'SMALL (1/100)' if args.small else 'FULL'}")
    print(f"Distribution: {args.distribution}")
    print(f"Benchmark profile: {args.benchmark_profile}")
    if args.benchmark_profile == "extended":
        profile_cfg = extended_profile_config(scale, args.benchmark_profile)
        description_count = (scale["products"] + 2) // 3
        review_fixture_count = profile_cfg["target_products"] * profile_cfg["reviews_per_target"]
        option_fixture_count = profile_cfg["target_products"] * profile_cfg["options_per_target"]
        print(
            "Extended fixtures: "
            f"target_products={profile_cfg['target_products']}, "
            f"reviews_per_target={profile_cfg['reviews_per_target']}, "
            f"options_per_target={profile_cfg['options_per_target']}, "
            f"description_count={description_count}, "
            f"review_fixture_count={review_fixture_count}, "
            f"option_fixture_count={option_fixture_count}"
        )
    print(f"Seed: {args.seed}")
    print(f"Target: {args.host}:{args.port}/{args.database}")
    print()

    conn = await asyncmy.connect(
        host=args.host, port=args.port,
        user=args.user, password=args.password,
        db=args.database,
    )

    try:
        # 빠른 로딩을 위해 FK 검사 비활성화
        async with conn.cursor() as cur:
            await cur.execute("SET FOREIGN_KEY_CHECKS = 0")
            await cur.execute("SET UNIQUE_CHECKS = 0")
            await conn.commit()

        # 요청 시 기존 데이터 초기화
        if args.clean:
            print("기존 데이터 초기화 중...", end=" ", flush=True)
            tables = [
                "order_items", "orders", "reviews", "product_options",
                "products", "members", "sellers", "brands", "categories", "seller_regions",
            ]
            async with conn.cursor() as cur:
                for t in tables:
                    await cur.execute(f"TRUNCATE TABLE {t}")
                await conn.commit()
            print("done")

        # 의존성 순서에 따라 데이터 생성 및 삽입
        steps = [
            ("seller_regions", ["name"],
             lambda: gen_seller_regions(scale)),
            ("categories", ["name", "depth", "parent_id", "sort_order"],
             lambda: gen_categories(scale)),
            ("brands", ["name", "logo_url"],
             lambda: gen_brands(scale, rng)),
            ("sellers", ["name", "business_number", "region_id", "rating"],
             lambda: gen_sellers(scale, rng, args.distribution, np_rng)),
            ("members", ["email", "nickname", "created_at"],
             lambda: gen_members(scale, rng)),
            ("products", [
                "name", "description", "price", "discount_price", "stock", "status",
                "category_id", "brand_id", "seller_id",
                "avg_rating", "review_count", "sales_count", "created_at", "updated_at", "version",
            ], lambda: gen_products(scale, rng, args.distribution, np_rng, args.benchmark_profile)),
            ("product_options", ["product_id", "option_name", "option_value", "additional_price", "stock"],
             lambda: gen_product_options(scale, rng, args.benchmark_profile)),
            ("reviews", ["product_id", "member_id", "rating", "content", "created_at"],
             lambda: gen_reviews(scale, rng, args.distribution, np_rng, args.benchmark_profile)),
        ]

        for table, columns, gen_fn in steps:
            t0 = time.time()
            print(f"Generating {table}...", end=" ", flush=True)
            rows = gen_fn()
            print(f"({len(rows)} rows) inserting...", end=" ", flush=True)
            await batch_insert(conn, table, columns, rows)
            elapsed = time.time() - t0
            print(f"done ({elapsed:.1f}s)")

        # 주문 + 항목 (FK를 위한 특별 처리)
        t0 = time.time()
        print(f"Generating orders + order_items...", end=" ", flush=True)
        orders, all_items = gen_orders_and_items(scale, rng, args.distribution, np_rng)
        total_items = sum(len(items) for items in all_items)
        print(f"({len(orders)} orders, {total_items} items) inserting...", end=" ", flush=True)
        await batch_insert_orders(conn, orders, all_items)
        elapsed = time.time() - t0
        print(f"done ({elapsed:.1f}s)")

        # 검사 재활성화
        async with conn.cursor() as cur:
            await cur.execute("SET FOREIGN_KEY_CHECKS = 1")
            await cur.execute("SET UNIQUE_CHECKS = 1")
            await conn.commit()

        print("\n=== Seed data generation complete ===")

    finally:
        conn.close()


if __name__ == "__main__":
    asyncio.run(main())
