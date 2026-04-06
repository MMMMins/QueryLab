# QueryLab - FastAPI/SQLAlchemy

ORM 쿼리 최적화 기법의 효과를 **정량적으로 측정**하는 실험 플랫폼.

동일한 비즈니스 로직에 대해 기본 구현(baseline)과 최적화 구현을 나란히 실행한다.

## Architecture

```
┌──────────────┐     ┌───────────────────────────────────────────┐
│   Dashboard  │────▶│  FastAPI (async, uvicorn + uvloop)        │
│  React 19    │     │                                           │
│  Recharts    │     │  /api/experiments/*         ← baseline    │
│  TailwindCSS │     │  /api/experiments/*/optimized ← optimized │
└──────────────┘     └────────────────┬──────────────────────────┘
                                      │ SQLAlchemy 2.x (async)
                                      │ asyncmy driver
                                      ▼
                              ┌──────────────┐
                              │  MySQL 8.0   │
                              │  InnoDB      │
                              │  100만 rows  │
                              └──────────────┘

┌─────────────────┐     ┌───────────────────┐
│  data-seed/     │     │  load-test/k6/    │
│  generate_data  │     │  smoke.js         │
│  benchmark_run  │     │  load-test.js     │
│  stats_util     │     │  concurrency.js   │
└─────────────────┘     └───────────────────┘
```

## Experiments

> 측정 환경: Docker (FastAPI 2 CPU / 2GB RAM, MySQL 2 CPU / 4GB RAM)
> 데이터: 100만 상품, Uniform 분포 기준, 실험당 30회 반복

10가지 실험을 통해 ORM 최적화 기법별 효과를 비교한다. Exp 09/10은 단순 개선율보다 원인 지표를 보는 진단형 실험이다.

### Exp 1. Bulk Insert (p50 개선율: 89.5%)

**가설:** ORM의 단건 INSERT 루프는 배치 삽입 대비 느릴 것이다.

| 지표 | Baseline (단건 루프) | Optimized (배치) | 개선율    |
| ---- | -------------------- | ---------------- | --------- |
| p50  | 676.9ms              | 71.3ms           | **89.5%** |
| p95  | 786.3ms              | 93.7ms           | 88.1%     |
| p99  | 811.2ms              | 102.1ms          | 87.4%     |
| mean | 691.3ms              | 73.3ms           | -         |
| std  | 48.4ms               | 13.9ms           | -         |

- **p-value: 0.0** (< 0.05) — 통계적으로 유의미한 차이

1000건 삽입 기준, baseline은 매 행마다 `db.add()` + `await db.flush()`를 호출한다.
이는 1000번의 개별 SQL INSERT + 서버 라운드트립을 발생시킨다.

반면 최적화 버전은 `insert(Product).values(batch)`로 5000건씩 묶어 전송한다.
MySQL의 `executemany` 프로토콜이 다수의 행을 단일 네트워크 패킷으로 전송하므로,
라운드트립 횟수가 1000 → 1로 줄어든다.

**핵심 교훈:** ORM에서 대량 데이터 처리 시, 단건 루프는 안티패턴이다.
`insert().values()`, `bulk_save_objects()`, 또는 raw `executemany`를 사용해야 한다.

### Exp 2. Relation Loading (p50 개선율: 84.1%)

**가설:** N+1 문제가 있는 지연 로딩은 즉시 로딩 대비 쿼리 수와 latency 모두 열위일 것이다.

| 지표    | Baseline (N+1) | Optimized (eager) | 개선율    |
| ------- | -------------- | ----------------- | --------- |
| p50     | 91.9ms         | 14.6ms            | **84.1%** |
| p95     | 119.8ms        | 17.6ms            | 85.3%     |
| p99     | 138.0ms        | 18.6ms            | 86.5%     |
| 쿼리 수 | 1 + 3N (= 61)  | 3                 | 95.1%     |

- **p-value: 0.0** — 유의미

20개 상품 조회 시, baseline은 다음과 같이 동작한다:

1. `SELECT * FROM products LIMIT 20` (1 쿼리)
2. 각 상품마다: `SELECT * FROM categories WHERE id = ?` (20 쿼리)
3. 각 상품마다: `SELECT * FROM brands WHERE id = ?` (20 쿼리)
4. 각 상품마다: `SELECT * FROM reviews WHERE product_id = ? LIMIT 5` (20 쿼리)

총 **61개 쿼리**가 순차 실행된다.

최적화 버전은 `joinedload(Product.category)`, `joinedload(Product.brand)`,
`selectinload(Product.reviews)`를 사용하여 **3개 쿼리**로 동일한 데이터를 가져온다:

1. `SELECT products.*, categories.*, brands.* FROM products JOIN categories JOIN brands LIMIT 20`
2. `SELECT * FROM reviews WHERE product_id IN (1, 2, ..., 20)`

**핵심 교훈:** N+1 문제는 ORM의 가장 흔한 성능 함정이다.
`limit`이 커질수록 차이가 선형으로 벌어진다.

### Exp 3. Pagination (p50 개선율: 91.7%)

**가설:** OFFSET 기반 페이지네이션은 페이지 깊이에 비례하여 느려지고, Cursor 방식은 일정한 성능을 유지할 것이다.

| 지표 | Baseline (OFFSET) | Optimized (Cursor) | 개선율    |
| ---- | ----------------- | ------------------ | --------- |
| p50  | 94.4ms            | 7.8ms              | **91.7%** |
| p95  | 102.0ms           | 10.4ms             | 89.9%     |
| p99  | 104.4ms           | 10.7ms             | 89.7%     |

- **p-value: 0.0** — 유의미

**페이지 깊이별 latency (p50):**

```
Page     OFFSET     Cursor     차이
──────────────────────────────────────
    1     87.9ms     7.9ms      11x
   10     86.6ms     6.5ms      13x
   50     86.6ms     7.3ms      12x
  100     86.9ms     8.2ms      11x
  200     89.5ms     8.0ms      11x
  500     90.4ms     8.3ms      11x
 1000     96.8ms     7.6ms      13x
 2000    103.5ms     6.8ms      15x
 5000    125.4ms     6.0ms      21x
```

OFFSET은 `SELECT * FROM products ORDER BY id LIMIT 20 OFFSET 9980` 형태로 실행된다.
MySQL은 OFFSET만큼의 행을 읽고 버린 후 LIMIT만큼 반환하므로, 실제로 **9980 + 20 = 10000행**을 스캔한다.

Cursor 방식은 `SELECT * FROM products WHERE id > 9980 ORDER BY id LIMIT 20`으로 실행된다.
`id`에 PK 인덱스가 있으므로 B-tree에서 바로 탐색 지점을 찾아 **정확히 20행**만 읽는다.

**깊이별 추세:**

- OFFSET: page 1(87.9ms) → page 5000(125.4ms) — **42.7% 증가**
- Cursor: page 1(7.9ms) → page 5000(6.0ms) — **일정** (오차 범위)

100만 행 규모에서 OFFSET의 열화는 선형이지만 아직 극적이지 않다.
1000만 행 이상에서는 차이가 수십 배까지 벌어질 것으로 예상된다.

**핵심 교훈:** 페이지 깊이가 예측 불가능한 서비스에서는 Cursor 기반이 필수적이다.
단, Cursor 방식은 "N번째 페이지로 바로 이동"이 불가능하므로 UX 설계와 트레이드오프가 있다.

### Exp 4. Complex Search (p50 개선율: -85.3%)

**가설:** FULLTEXT 인덱스와 복합 인덱스 조합이 단순 LIKE 대비 빠를 것이다.

| 지표 | Baseline (LIKE) | Optimized (FULLTEXT) | 개선율     |
| ---- | --------------- | -------------------- | ---------- |
| p50  | 106.6ms         | 197.6ms              | **-85.3%** |
| p95  | 114.5ms         | 221.5ms              | -93.5%     |
| p99  | 125.0ms         | 249.7ms              | -99.7%     |

- **p-value: 0.0** — 유의미 (단, **악화** 방향)

**왜 FULLTEXT가 더 느린가?**

1. **FULLTEXT 인덱스 초기화 비용:** MySQL의 FULLTEXT 검색은 inverted index를 사용한다.
   `MATCH() AGAINST()` 호출 시 FULLTEXT 인덱스 세그먼트를 메모리에 로드하는 비용이 발생한다.

2. **BOOLEAN MODE 파싱 오버헤드:** `+keyword*` 형태의 boolean 쿼리 파싱과
   접두어 와일드카드(`*`) 확장에 추가 비용이 든다.

3. **100만 행 규모의 한계:** LIKE `'%keyword%'`는 풀 스캔이지만,
   InnoDB 버퍼 풀에 테이블이 캐시된 상태에서 100만 행 스캔은 충분히 빠르다.

4. **복합 조건의 상호작용:** `category_id=1 AND price BETWEEN 5000 AND 200000` 조건이
   이미 결과셋을 크게 줄여놓기 때문에, 추가적인 FULLTEXT 필터링의 이점이 상쇄된다.

**핵심 교훈:**

- 최적화는 항상 빠른 것이 아니다 — **측정이 필수**
- 인덱스 전략은 데이터 규모에 의존한다
- 복합 조건에서는 가장 선택도 높은 조건만으로 충분할 수 있다

### Exp 5. Aggregation (p50 개선율: -21.3%)

**가설:** `WHERE status='ACTIVE'`로 스캔 범위를 줄인 뒤 GROUP BY하면 전체 스캔 대비 빠를 것이다.

| 지표 | Baseline (풀 스캔) | Optimized (인덱스 필터) | 개선율     |
| ---- | ------------------ | ----------------------- | ---------- |
| p50  | 197.0ms            | 238.9ms                 | **-21.3%** |
| p95  | 203.4ms            | 249.3ms                 | -22.6%     |
| p99  | 210.0ms            | 252.9ms                 | -20.4%     |

- **p-value: 0.0** — 유의미 (악화 방향)

**왜 인덱스 필터링이 더 느린가?**

핵심 원인은 <strong>낮은 선택도(selectivity)</strong>이다.

시드 데이터에서 대부분의 상품이 `status='ACTIVE'`이므로,
`WHERE status='ACTIVE'`는 거의 모든 행을 선택한다 (선택도 >= 90%).

이 경우 MySQL 옵티마이저의 실행 경로:

1. **Baseline (풀 스캔):** 테이블 풀 스캔 → GROUP BY → 결과 반환
2. **Optimized (인덱스):** `idx_products_category_status` 인덱스에서 `status='ACTIVE'` 조회
   → 각 인덱스 엔트리마다 테이블로 돌아가서 `price` 컬럼 읽기 (random I/O)
   → GROUP BY → 결과 반환

인덱스 경유 시 **인덱스 룩업 + 테이블 랜덤 액세스**의 이중 비용이 발생하며,
선택도가 낮으면 풀 스캔의 **순차 읽기**가 오히려 효율적이다.

**개선 방향:**

- Covering index (`category_id, status, price`)로 테이블 액세스 제거
- Materialized view / 사전 집계 테이블
- `status` 분포가 편향된 경우에만 의미 있음

**핵심 교훈:** 인덱스는 선택도가 높을 때만 유효하다.
MySQL 옵티마이저가 인덱스를 무시하고 풀 스캔을 선택하는 데는 이유가 있다.

### Exp 6. Concurrency Control

**가설:** 잠금 없는 baseline은 빠르지만 데이터 무결성이 깨질 것이고,
낙관적/비관적 잠금은 느리더라도 정합성을 보장할 것이다.

#### Latency 비교 (단일 요청)

| 모드                 | p50    | p95    | p-value       |
| -------------------- | ------ | ------ | ------------- |
| Baseline (no lock)   | 14.8ms | 19.3ms | -             |
| Optimistic (version) | 15.1ms | 19.1ms | 0.63 (비유의) |

단일 요청 환경에서는 세 모드 간 latency 차이가 통계적으로 유의하지 않다 (p=0.63).
잠금의 진정한 비용은 **동시 요청**에서 드러난다.

#### 동시성 부하 테스트

| 동시 요청 | Baseline |            | Optimistic |            | Pessimistic |            |
| --------- | -------- | ---------- | ---------- | ---------- | ----------- | ---------- |
|           | 성공률   | **무결성** | 성공률     | **무결성** | 성공률      | **무결성** |
| 1         | 100%     | **100%**   | 100%       | **100%**   | 100%        | **100%**   |
| 5         | 100%     | **24%**    | 20%        | **100%**   | 100%        | **100%**   |
| 10        | 100%     | **12%**    | 10%        | **100%**   | 100%        | **100%**   |
| 20        | 100%     | **6%**     | 5%         | **100%**   | 100%        | **100%**   |
| 50        | 100%     | **6%**     | 14%        | **100%**   | 100%        | **100%**   |

#### Baseline — 갱신 손실 (Lost Update) 발생

```
동시 5요청 → 5건 모두 "성공" 응답 → 실제 재고는 1만 감소
→ 무결성 24% (5건 중 약 1.2건만 실제 반영)
```

Baseline은 `SELECT → Python에서 계산 → UPDATE` 패턴으로 동작한다.
동시 요청 시 여러 트랜잭션이 같은 `stock` 값을 읽고, 각각 -1하여 저장하므로
마지막 커밋만 살아남는 **갱신 손실** 문제가 발생한다.

동시성이 높아질수록 무결성이 급격히 하락한다: 100% → 24% → 12% → 6%.

#### Optimistic — 정합성 보장, 낮은 성공률

```
동시 50요청 → 14%만 성공(버전 충돌로 86% 실패) → 실제 반영분 100% 정확
```

낙관적 잠금은 `WHERE version = :ver`로 업데이트하므로,
버전이 변경된 경우 `rowcount=0`을 반환하여 충돌을 감지한다.
3회 재시도에도 실패하면 응답에 실패를 반환한다.

**트레이드오프:** 데이터는 안전하지만, 높은 동시성에서 대부분의 요청이 실패한다.
재시도 횟수를 늘리면 성공률이 올라가지만 latency도 증가한다.

#### Pessimistic — 정합성 + 성공률 모두 보장

```
동시 50요청 → 100% 성공 → 100% 무결성
```

`SELECT ... FOR UPDATE`로 행 잠금을 걸어 다른 트랜잭션을 대기시킨다.
모든 요청이 순차 처리되므로 성공률과 무결성 모두 100%이다.

**트레이드오프:** 동시성이 높아지면 잠금 대기로 인해 latency가 증가한다.

#### 동시성별 Latency 추이 (p50)

```
동시 요청   Baseline   Optimistic   Pessimistic
──────────────────────────────────────────────────
    1        8.1ms       5.4ms        3.3ms
    5        6.2ms      12.3ms        8.7ms
   10       10.1ms      25.2ms       15.4ms
   20       19.1ms      48.8ms       30.3ms
   50       35.5ms     105.1ms       62.0ms
```

- **Baseline:** 잠금이 없으므로 가장 빠르지만, 데이터가 깨진다
- **Optimistic:** 충돌 + 재시도로 가장 높은 latency
- **Pessimistic:** 잠금 대기가 있지만 순차 처리로 예측 가능한 latency

#### 핵심 교훈

1. **성능만 보면 잘못된 결론에 도달한다** — baseline이 가장 "빠르지만" 데이터가 틀린다
2. **읽기 많고 쓰기 적은 워크로드** → 낙관적 잠금 (충돌 확률이 낮으므로)
3. **쓰기 경합이 심한 워크로드** → 비관적 잠금 (대기가 재시도보다 효율적)
4. **무결성은 타협할 수 없다** — 6%의 정합성은 94%의 데이터 손실이다

### Exp 7. Column Projection

**가설:** 상품 카드 목록처럼 일부 필드만 필요한 API에서 전체 ORM 객체를 hydrate하면 필요한 컬럼만 조회하는 방식보다 DB 전송량과 Python 변환 비용이 커진다.

- Baseline: `select(Product)`로 전체 product row hydrate 후 카드 DTO 생성
- Optimized: `select(Product.id, Product.name, Product.price, Product.discount_price, Product.avg_rating, Product.review_count)`
- 검증: baseline/optimized ordered IDs와 response keys가 같아야 한다
- Matrix: `limit=1000/5000/10000`

**핵심 교훈:** 응답에 필요한 Column이 명확한 목록 API는 해당 컬럼만 조회하면 DB 전송량과 ORM hydration 비용을 줄일 수 있다. ORM 객체 전체를 불러와도 실제 Response를 위해 DTO로 정제하는 경우가 많기 때문에, projection은 그 정제 단계 이전의 불필요한 조회/객체화를 줄이는 최적화다.

### Exp 8. Loader Strategy Row Explosion

**가설:** 1:N 컬렉션 2개 이상을 함께 가져올 때 `joinedload`는 row explosion을 만들 수 있고, `selectinload`는 쿼리 수가 늘어도 중복 row와 dedup 비용을 줄일 수 있다.

- Baseline: `joinedload(Product.reviews)` + `joinedload(Product.options)`
- Optimized: `selectinload(Product.reviews)` + `selectinload(Product.options)`
- Extended seed: target products를 ACTIVE로 고정하고 reviews/options fanout을 deterministic하게 생성
- 지표: `estimated_joined_rows`, `estimated_selectin_rows`, semantic count equality

**핵심 교훈:** `selectinload`가 항상 좋은 것은 아니다. `joinedload`는 N:1 또는 작은 관계에서는 효과적이지만, 1:N 컬렉션을 여러 개 함께 로딩하면 JOIN 결과 row가 곱셈으로 증가할 수 있다. 따라서 loader strategy는 쿼리 수만 보지 말고, 관계의 방향과 fanout, 실제 joined row 수를 함께 보고 선택해야 한다.

### Exp 9. Connection Pool Pressure (진단형)

**가설:** 동시 요청에서 DB 쿼리 자체가 빨라도 커넥션을 오래 점유하면 pool 대기 때문에 p95/p99가 악화된다.

- Baseline: DB 조회 후 `await asyncio.sleep(post_ms/1000)` 후처리까지 session scope 안에서 수행
- Optimized: DB 조회 직후 session을 닫고 후처리를 커넥션 밖에서 수행
- 지표: `pool_wait_ms`, `connection_hold_ms`, p50/p95/p99, timeout count, client wall time
- Matrix: concurrency `10/20/50/100`으로 기본 `POOL_SIZE=20`을 넘겨 측정

**핵심 교훈:** FastAPI의 `Depends(get_db)`는 짧은 CRUD에서는 충분하지만, 요청 전체에 DB session을 들고 가는 구조가 될 수 있다. DB 작업 이후 오래 걸리는 로직이 있다면 timestamp/pool 지표로 구간을 확인하고, DB 사용이 끝나는 즉시 session scope를 끝내 커넥션을 빨리 반납한다.

### Exp 10. Serialization Boundary (진단형)

**가설:** 큰 응답에서는 DB query latency보다 Python transform/JSON serialization/payload size가 더 큰 병목일 수 있다.

- Baseline: ORM 객체 기반 큰 payload 구성 후 수동 JSON serialization
- Optimized: projection/compact DTO 기반 payload 구성
- 권위 지표: `X-QueryLab-Query-Ms`, `X-QueryLab-Transform-Ms`, `X-QueryLab-Serialize-Ms`, `X-QueryLab-Payload-Bytes` response headers
- Matrix: rows `1000/5000/10000`, shape `flat|nested`

**핵심 교훈:** 대형 응답 API는 SQL 시간만 보면 안 된다. DB 조회 이후의 DTO 변환 시간, JSON 직렬화 시간, 응답 크기도 따로 봐야 한다.

## Tech Stack

| Layer      | Technology                               |
| ---------- | ---------------------------------------- |
| Runtime    | Python 3.12, uvicorn + uvloop            |
| Framework  | FastAPI 0.115                            |
| ORM        | SQLAlchemy 2.x (async mode)              |
| DB Driver  | asyncmy                                  |
| Database   | MySQL 8.0 (InnoDB)                       |
| Migration  | Alembic                                  |
| Statistics | NumPy, SciPy (Mann-Whitney U, Cohen's d) |
| Load Test  | k6 (smoke, load, concurrency stress)     |
| Dashboard  | React 19, Recharts, TailwindCSS, Vite    |
| Infra      | Docker Compose                           |

## Statistical Methodology

각 실험은 다음 절차를 거쳐 통계적 유의성을 검증한다.

1. **워밍업** - 5회 사전 요청으로 커넥션 풀/캐시 안정화
2. **반복 측정** - 최소 30회 반복, cooldown 간격 적용

두 가지 데이터 분포에서 독립 측정:

- **Uniform** - 균등 분포, 인덱스 효율의 이론적 상한 측정
- **Zipfian** - 편향 분포 (80/20), 실제 서비스 워크로드 시뮬레이션

시드 profile은 두 가지다:

- **standard** - 기존 Exp 01~06 의미를 보존하는 기본 fixture
- **extended** - Exp 07/08/10 신호를 키우는 long description, deterministic high-fanout fixture 포함

## Project Structure

```
fastapi-app/
├── app/
│   ├── main.py                  # FastAPI 앱 + CORS + 에러 핸들러
│   ├── config.py                # 환경변수 기반 설정
│   ├── database.py              # AsyncSession 팩토리
│   ├── api/
│   │   ├── experiments.py       # 10개 baseline/diagnostic 엔드포인트
│   │   ├── experiments_optimized.py  # 10개 optimized 엔드포인트
│   │   └── experiment_helpers.py     # timing/serialization helper
│   └── models/
│       ├── product.py           # 상품 (핵심 실험 대상)
│       ├── category.py          # 카테고리
│       ├── brand.py             # 브랜드
│       ├── seller.py            # 판매자
│       ├── seller_region.py     # 판매자 지역
│       ├── member.py            # 회원
│       ├── order.py             # 주문
│       ├── order_item.py        # 주문 항목
│       ├── product_option.py    # 상품 옵션
│       └── review.py            # 리뷰
├── alembic/                     # DB 마이그레이션
│   └── versions/
│       ├── ac129b6d..._initial_schema.py
│       └── add_fulltext_index.py
├── Dockerfile
└── pyproject.toml
```

## Database Schema (ER)

```
┌──────────┐    ┌──────────┐    ┌─────────────┐
│ Category │───▶│ Product  │◀───│ Brand       │
└──────────┘    │          │    └─────────────┘
                │ id       │
                │ name     │    ┌─────────────┐
                │ price    │◀───│ Seller      │
                │ stock    │    │  └─ Region  │
                │ status   │    └─────────────┘
                │ version  │
                │ avg_rating│    ┌─────────────┐
                │          │───▶│ Review      │
                │          │    │  └─ Member  │
                └────┬─────┘    └─────────────┘
                     │
                     ▼
              ┌──────────────┐
              │ ProductOption│
              └──────────────┘

┌──────────┐    ┌──────────┐
│ Member   │───▶│ Order    │
└──────────┘    │  └─ Item │
                └──────────┘
```

**인덱스 설계:**

- `idx_products_category_status` - 카테고리+상태 복합 인덱스
- `idx_products_search` - 카테고리+상태+가격+평점 복합 인덱스
- `idx_products_price` - 가격 범위 검색용
- `FULLTEXT(name)` - 전문 검색용

## Getting Started

### Prerequisites

- Docker & Docker Compose
- Python 3.12+ (로컬 개발 시)
- [uv](https://github.com/astral-sh/uv) (Python 패키지 매니저)
- k6 (부하 테스트 시)

### Quick Start

```bash
# 프로젝트 루트에서 전체 실행 (MySQL + 마이그레이션 + 시드 + 서버)
./start.sh

# 또는 Docker Compose로 실행
docker compose up -d

# 기존 6개 벤치마크 실행
./benchmark.sh

# 신규 Exp 07~10 포함 실행 (상황 fixture 확장)
./benchmark.sh --small --iterations 5 --benchmark-profile extended
```

### Local Development

```bash
cd fastapi-app

# 의존성 설치
uv sync

# 환경변수 설정 (MySQL이 localhost:3306에서 실행 중이어야 함)
export DATABASE_URL="mysql+asyncmy://querylab:querylab_pass@localhost:3306/querylab_fastapi"

# 마이그레이션
uv run alembic upgrade head

# 서버 실행
uv run uvicorn app.main:app --reload --port 8000
```

### API Endpoints

| Method | Path                                                                | Description                            |
| ------ | ------------------------------------------------------------------- | -------------------------------------- |
| `POST` | `/api/experiments/bulk?count=1000`                                  | Bulk Insert baseline                   |
| `POST` | `/api/experiments/bulk/optimized?count=1000`                        | Bulk Insert optimized                  |
| `GET`  | `/api/experiments/relations?limit=20`                               | Relation Loading baseline              |
| `GET`  | `/api/experiments/relations/optimized?limit=20`                     | Relation Loading optimized             |
| `GET`  | `/api/experiments/pagination?page=1&size=20`                        | Pagination baseline                    |
| `GET`  | `/api/experiments/pagination/optimized?cursor=0&size=20`            | Pagination optimized                   |
| `GET`  | `/api/experiments/search?keyword=...&category_id=...`               | Search baseline                        |
| `GET`  | `/api/experiments/search/optimized?keyword=...&category_id=...`     | Search optimized                       |
| `GET`  | `/api/experiments/aggregation`                                      | Aggregation baseline                   |
| `GET`  | `/api/experiments/aggregation/optimized`                            | Aggregation optimized                  |
| `POST` | `/api/experiments/concurrency?product_id=1`                         | Concurrency baseline (no lock)         |
| `POST` | `/api/experiments/concurrency/optimistic?product_id=2`              | Concurrency optimistic lock            |
| `POST` | `/api/experiments/concurrency/pessimistic?product_id=3`             | Concurrency pessimistic lock           |
| `GET`  | `/api/experiments/projection?limit=5000`                            | Column projection baseline             |
| `GET`  | `/api/experiments/projection/optimized?limit=5000`                  | Column projection optimized            |
| `GET`  | `/api/experiments/loader-strategy?limit=200&target_n=500`           | joinedload row explosion baseline      |
| `GET`  | `/api/experiments/loader-strategy/optimized?limit=200&target_n=500` | selectinload loader strategy optimized |
| `GET`  | `/api/experiments/pool-pressure?rows=100&post_ms=80`                | Pool pressure baseline                 |
| `GET`  | `/api/experiments/pool-pressure/optimized?rows=100&post_ms=80`      | Pool pressure optimized                |
| `GET`  | `/api/experiments/serialization?rows=5000&shape=flat`               | Serialization boundary baseline        |
| `GET`  | `/api/experiments/serialization/optimized?rows=5000&shape=flat`     | Serialization boundary optimized       |
| `GET`  | `/health`                                                           | Health check                           |

API 문서: http://localhost:8000/docs (Swagger UI)

## Load Testing

```bash
# Smoke test (1 VU, 30s)
k6 run load-test/k6/smoke.js

# Load test (10 VUs, ramping)
k6 run load-test/k6/load-test.js

# Concurrency stress (10 → 50 → 100 VUs, 각 모드 순차 실행)
k6 run load-test/k6/concurrency-stress.js
```

## Key Findings

### 개선율 종합

| #   | 실험              | p50 개선율 | 통계적 유의성      | 효과 크기                      | 판정              |
| --- | ----------------- | ---------- | ------------------ | ------------------------------ | ----------------- |
| 1   | Bulk Insert       | **+89.5%** | p<0.001            | d=17.06 (huge)                 | 확실한 개선       |
| 2   | Relation Loading  | **+84.1%** | p<0.001            | d=5.13 (huge)                  | 확실한 개선       |
| 3   | Pagination        | **+91.7%** | p<0.001            | d=23.25 (huge)                 | 확실한 개선       |
| 4   | Complex Search    | **-85.3%** | p<0.001            | d=-9.12 (역효과)               | 악화              |
| 5   | Aggregation       | **-21.3%** | p<0.001            | d=-9.00 (역효과)               | 악화              |
| 6   | Concurrency       | -2.1%      | p=0.63 (비유의)    | d=-0.15 (무시)                 | 무결성이 핵심     |
| 7   | Column Projection | +54.2%     | sample fixture     | hydration/transfer 감소        | 개선              |
| 8   | Loader Strategy   | +69.8%     | sample fixture     | row explosion 11.36x           | 개선              |
| 9   | Pool Pressure     | 진단형     | concurrency matrix | wait/hold 측정                 | tail latency 진단 |
| 10  | Serialization     | 진단형     | payload matrix     | query/transform/serialize 분리 | 병목 진단         |

### 결론

10가지 실험 중 기존 6개는 3가지 개선, 2가지 악화, 1가지 정합성 실험이고, 신규 4개는 projection/loader 전략 2가지 개선 실험과 pool/serialization 2가지 진단형 실험으로 확장되었다.

이는 다음을 시사한다:

1. **Bulk Insert, N+1, Pagination, Projection, 고 fanout joinedload**는 ORM에서 명확한 안티패턴이며,
   최적화 기법의 효과가 상황 구성이 맞을 때 크게 드러난다.

2. <strong>인덱스 전략(Search, Aggregation)</strong>은 데이터 규모, 분포, 선택도에 크게 의존한다.
   100만 행 규모에서 유효하지 않은 최적화도 1000만 행에서는 필수적일 수 있다.

3. **동시성 제어**는 성능이 아닌 정합성 관점에서 평가해야 한다.
   "빠르지만 틀린 결과"보다 "느리지만 맞는 결과"가 항상 우선한다.

4. **Pool Pressure와 Serialization**은 단순 개선율보다 원인 지표가 중요하다.
   p95/p99, pool wait/hold, payload bytes, serialize_ms를 분리해서 해석해야 한다.
