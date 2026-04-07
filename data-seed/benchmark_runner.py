"""
QueryLab 벤치마크 실행기
- 베이스라인 및 최적화 엔드포인트를 N회 실행
- 응답의 elapsed_ms 또는 QueryLab timing header에서 지연시간 수집
- 대시보드 스키마에 맞는 결과 JSON 생성
"""

import argparse
import asyncio
import json
import time
from pathlib import Path

import aiohttp

from stats_util import analyze_experiment, improvement_ratio, percentiles


EXPERIMENTS = {
    "exp-01-bulk": {
        "name": "Bulk Insert/Update 최적화",
        "baseline": {"method": "POST", "path": "/api/experiments/bulk?count=1000"},
        "optimized": {"method": "POST", "path": "/api/experiments/bulk/optimized?count=1000"},
    },
    "exp-02-relation": {
        "name": "관계 로딩 전략 최적화",
        "baseline": {"method": "GET", "path": "/api/experiments/relations?limit=20"},
        "optimized": {"method": "GET", "path": "/api/experiments/relations/optimized?limit=20"},
    },
    "exp-03-pagination": {
        "name": "Pagination 최적화",
        "baseline": {"method": "GET", "path": "/api/experiments/pagination?page=500&size=20"},
        "optimized": {"method": "GET", "path": "/api/experiments/pagination/optimized?cursor=10000&size=20"},
    },
    "exp-04-search": {
        "name": "복합 조건 검색 최적화",
        "baseline": {"method": "GET", "path": "/api/experiments/search?keyword=bulk&category_id=1&min_price=5000&max_price=200000&min_rating=3.0&limit=20"},
        "optimized": {"method": "GET", "path": "/api/experiments/search/optimized?keyword=bulk&category_id=1&min_price=5000&max_price=200000&min_rating=3.0&limit=20"},
    },
    "exp-05-aggregation": {
        "name": "집계/통계 쿼리 최적화",
        "baseline": {"method": "GET", "path": "/api/experiments/aggregation"},
        "optimized": {"method": "GET", "path": "/api/experiments/aggregation/optimized"},
    },
    "exp-06-concurrency": {
        "name": "동시성 제어",
        "baseline": {"method": "POST", "path": "/api/experiments/concurrency?product_id=1&quantity=1"},
        "optimized": {"method": "POST", "path": "/api/experiments/concurrency/optimistic?product_id=2&quantity=1"},
    },
    "exp-07-projection": {
        "name": "컬럼 프로젝션 비용 분리",
        "baseline": {"method": "GET", "path": "/api/experiments/projection?limit=5000"},
        "optimized": {"method": "GET", "path": "/api/experiments/projection/optimized?limit=5000"},
    },
    "exp-08-loader-strategy": {
        "name": "joinedload vs selectinload 행폭발 측정",
        "baseline": {"method": "GET", "path": "/api/experiments/loader-strategy?limit=200&target_n=500"},
        "optimized": {"method": "GET", "path": "/api/experiments/loader-strategy/optimized?limit=200&target_n=500"},
    },
    "exp-09-pool-pressure": {
        "name": "커넥션 풀 대기/점유 진단",
        "diagnostic": True,
        "baseline": {"method": "GET", "path": "/api/experiments/pool-pressure?rows=100&post_ms=80"},
        "optimized": {"method": "GET", "path": "/api/experiments/pool-pressure/optimized?rows=100&post_ms=80"},
    },
    "exp-10-serialization": {
        "name": "응답 직렬화 병목 진단",
        "diagnostic": True,
        "baseline": {"method": "GET", "path": "/api/experiments/serialization?rows=5000&shape=flat"},
        "optimized": {"method": "GET", "path": "/api/experiments/serialization/optimized?rows=5000&shape=flat"},
    },
}

LEGACY_EXPERIMENT_IDS = [
    "exp-01-bulk",
    "exp-02-relation",
    "exp-03-pagination",
    "exp-04-search",
    "exp-05-aggregation",
    "exp-06-concurrency",
]

NEW_EXPERIMENT_IDS = [
    "exp-07-projection",
    "exp-08-loader-strategy",
    "exp-09-pool-pressure",
    "exp-10-serialization",
]

CONCURRENCY_LEVELS = [1, 5, 10, 20, 50]
POOL_PRESSURE_LEVELS = [10, 20, 50, 100]
PROJECTION_LIMITS = [1000, 5000, 10000]
SERIALIZATION_ROWS = [1000, 5000, 10000]
SERIALIZATION_SHAPES = ["flat", "nested"]

CONCURRENCY_MODES = {
    "baseline": {"method": "POST", "path_tpl": "/api/experiments/concurrency?product_id={pid}&quantity=1"},
    "optimistic": {"method": "POST", "path_tpl": "/api/experiments/concurrency/optimistic?product_id={pid}&quantity=1"},
    "pessimistic": {"method": "POST", "path_tpl": "/api/experiments/concurrency/pessimistic?product_id={pid}&quantity=1"},
}

# 모드별 product_id 분리 (교차 오염 방지)
MODE_PIDS = {"baseline": 1, "optimistic": 2, "pessimistic": 3}


def round_metric(value, digits=3):
    if value is None:
        return None
    return round(float(value), digits)


def median(values):
    if not values:
        return 0
    arr = sorted(values)
    return arr[len(arr) // 2]


def average(values):
    values = [v for v in values if v is not None]
    return round_metric(sum(values) / len(values), 3) if values else 0


def timing_from_headers(headers, key):
    value = headers.get(key)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def request_endpoint(session, base_url, method, path):
    """Endpoint response, server timings, and client wall time in one shape."""
    url = f"{base_url}{path}"
    started = time.perf_counter_ns()
    try:
        requester = session.get if method == "GET" else session.post
        async with requester(url) as resp:
            data = await resp.json(content_type=None)
            client_wall_ms = (time.perf_counter_ns() - started) / 1_000_000
            headers = resp.headers
            elapsed_ms = data.get("elapsed_ms")
            if elapsed_ms is None:
                elapsed_ms = timing_from_headers(headers, "X-QueryLab-Elapsed-Ms")
            metrics = {
                "query_ms": data.get("query_ms", timing_from_headers(headers, "X-QueryLab-Query-Ms")),
                "transform_ms": data.get("transform_ms", timing_from_headers(headers, "X-QueryLab-Transform-Ms")),
                "serialize_ms": data.get("serialize_ms", timing_from_headers(headers, "X-QueryLab-Serialize-Ms")),
                "payload_bytes": data.get("payload_bytes", timing_from_headers(headers, "X-QueryLab-Payload-Bytes")),
                "elapsed_ms": elapsed_ms,
            }
            return {
                "ok": 200 <= resp.status < 400,
                "status": resp.status,
                "data": data,
                "metrics": metrics,
                "client_wall_ms": round_metric(client_wall_ms),
                "error": None,
            }
    except asyncio.TimeoutError as exc:
        client_wall_ms = (time.perf_counter_ns() - started) / 1_000_000
        return {
            "ok": False,
            "status": "timeout",
            "data": {},
            "metrics": {"elapsed_ms": None},
            "client_wall_ms": round_metric(client_wall_ms),
            "error": type(exc).__name__,
        }
    except Exception as exc:
        client_wall_ms = (time.perf_counter_ns() - started) / 1_000_000
        return {
            "ok": False,
            "status": "error",
            "data": {},
            "metrics": {"elapsed_ms": None},
            "client_wall_ms": round_metric(client_wall_ms),
            "error": repr(exc),
        }


async def call_endpoint(session, base_url, method, path):
    result = await request_endpoint(session, base_url, method, path)
    return result["metrics"].get("elapsed_ms") or result["client_wall_ms"] or 0


async def call_endpoint_full(session, base_url, method, path):
    """응답 전체를 반환한다 (기존 동시성 테스트 호환용)."""
    result = await request_endpoint(session, base_url, method, path)
    return result["data"]


async def run_experiment(base_url, exp_id, exp_config, iterations, cooldown):
    print(f"\n--- {exp_id}: {exp_config['name']} ---")

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        # 워밍업 (최대 5회 요청)
        print("  워밍업 중...", end=" ", flush=True)
        for _ in range(min(5, max(iterations, 1))):
            await call_endpoint(session, base_url, exp_config["baseline"]["method"], exp_config["baseline"]["path"])
            await call_endpoint(session, base_url, exp_config["optimized"]["method"], exp_config["optimized"]["path"])
        print("done")

        # 베이스라인 측정
        baseline_latencies = []
        print(f"  베이스라인 ({iterations}회 반복)...", end=" ", flush=True)
        for _ in range(iterations):
            latency = await call_endpoint(
                session, base_url,
                exp_config["baseline"]["method"],
                exp_config["baseline"]["path"],
            )
            baseline_latencies.append(latency)
            await asyncio.sleep(cooldown)
        print(f"done (median={median(baseline_latencies):.1f}ms)")

        # 최적화 측정
        optimized_latencies = []
        print(f"  최적화 ({iterations}회 반복)...", end=" ", flush=True)
        for _ in range(iterations):
            latency = await call_endpoint(
                session, base_url,
                exp_config["optimized"]["method"],
                exp_config["optimized"]["path"],
            )
            optimized_latencies.append(latency)
            await asyncio.sleep(cooldown)
        print(f"done (median={median(optimized_latencies):.1f}ms)")

    return baseline_latencies, optimized_latencies


async def reset_stock(session, base_url, product_id, stock=10000):
    """재고를 리셋한다."""
    url = f"{base_url}/api/experiments/concurrency/reset-stock?product_id={product_id}&stock={stock}"
    async with session.put(url) as resp:
        return await resp.json()


async def get_stock(session, base_url, product_id):
    """현재 재고를 조회한다. 실패 시 None을 반환."""
    url = f"{base_url}/api/experiments/concurrency/stock?product_id={product_id}"
    try:
        async with session.get(url) as resp:
            data = await resp.json()
            if "error" in data:
                return None
            return data.get("stock")
    except Exception:
        return None


async def run_concurrency_stress(base_url, iterations):
    """동시 접속 수별 baseline / optimistic / pessimistic 성능을 측정한다."""
    rounds = min(iterations, 5)
    initial_stock = 10000
    print(f"\n--- 동시성 부하 테스트 ({len(CONCURRENCY_LEVELS)}단계, 각 {rounds}회) ---")
    results = []

    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for level in CONCURRENCY_LEVELS:
            level_result = {"concurrency": level}

            for mode_name, mode_config in CONCURRENCY_MODES.items():
                pid = MODE_PIDS[mode_name]
                path = mode_config["path_tpl"].format(pid=pid)

                all_latencies = []
                success_count = 0
                total_count = 0
                retry_sum = 0
                integrity_scores = []

                for _ in range(rounds):
                    await reset_stock(session, base_url, pid, initial_stock)

                    tasks = [
                        call_endpoint_full(session, base_url, mode_config["method"], path)
                        for _ in range(level)
                    ]
                    responses = await asyncio.gather(*tasks)

                    round_success = 0
                    for resp in responses:
                        total_count += 1
                        all_latencies.append(resp.get("elapsed_ms", 0))
                        if resp.get("success", False):
                            success_count += 1
                            round_success += 1
                        if "attempt" in resp:
                            retry_sum += resp["attempt"]

                    # 정합성 검증: 실제 재고 조회
                    actual_stock = await get_stock(session, base_url, pid)
                    if actual_stock is not None and round_success > 0:
                        actual_deductions = initial_stock - actual_stock
                        expected_deductions = round_success
                        integrity = round(actual_deductions / expected_deductions * 100, 1)
                        integrity_scores.append(integrity)

                arr = percentiles(all_latencies) if all_latencies else {"p50": 0, "p95": 0, "p99": 0}
                success_rate = round(success_count / total_count * 100, 1) if total_count > 0 else 0
                avg_integrity = round(sum(integrity_scores) / len(integrity_scores), 1) if integrity_scores else None

                mode_result = {
                    "success_rate": success_rate,
                    "p50": round_metric(arr["p50"], 2),
                    "p95": round_metric(arr["p95"], 2),
                    "p99": round_metric(arr["p99"], 2),
                    "total_requests": total_count,
                    "data_integrity": avg_integrity,
                }
                if mode_name == "optimistic" and success_count > 0:
                    mode_result["avg_retries"] = round(retry_sum / success_count, 2)

                level_result[mode_name] = mode_result
                print(
                    f"  concurrency={level:>3}, {mode_name:<12}: "
                    f"p50={arr['p50']:.1f}ms, p95={arr['p95']:.1f}ms, "
                    f"success={success_rate}%, integrity={avg_integrity}%"
                )

            results.append(level_result)

    return results


PAGINATION_DEPTHS = [1, 10, 50, 100, 200, 500, 1000, 2000, 5000]


async def run_pagination_depths(base_url, iterations, cooldown):
    """페이지 깊이별 OFFSET vs Cursor 성능을 단계적으로 측정한다."""
    print(f"\n--- 페이지 깊이별 측정 ({len(PAGINATION_DEPTHS)}단계, 각 {iterations}회) ---")
    results = []

    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for page in PAGINATION_DEPTHS:
            offset_latencies = []
            cursor_latencies = []
            cursor_id = (page - 1) * 20  # page=N → cursor = (N-1)*size

            # OFFSET 측정
            for _ in range(iterations):
                latency = await call_endpoint(
                    session, base_url, "GET",
                    f"/api/experiments/pagination?page={page}&size=20",
                )
                offset_latencies.append(latency)
                await asyncio.sleep(cooldown)

            # Cursor 측정
            for _ in range(iterations):
                latency = await call_endpoint(
                    session, base_url, "GET",
                    f"/api/experiments/pagination/optimized?cursor={cursor_id}&size=20",
                )
                cursor_latencies.append(latency)
                await asyncio.sleep(cooldown)

            offset_med = median(offset_latencies)
            cursor_med = median(cursor_latencies)
            print(f"  page={page:>5}: offset={offset_med:.1f}ms, cursor={cursor_med:.1f}ms")

            results.append({
                "page": page,
                "offset_p50": round_metric(offset_med, 2),
                "cursor_p50": round_metric(cursor_med, 2),
            })

    return results


def collect_metric(records, metric_name):
    return [
        record["metrics"].get(metric_name)
        for record in records
        if record.get("ok") and record["metrics"].get(metric_name) is not None
    ]


def collect_data_field(records, field_name):
    return [
        record["data"].get(field_name)
        for record in records
        if record.get("ok") and record.get("data", {}).get(field_name) is not None
    ]


async def sample_endpoint(session, base_url, method, path, iterations, cooldown):
    records = []
    for _ in range(iterations):
        records.append(await request_endpoint(session, base_url, method, path))
        await asyncio.sleep(cooldown)
    return records


def summarize_records(records):
    elapsed = collect_metric(records, "elapsed_ms")
    client_wall = [record["client_wall_ms"] for record in records if record.get("client_wall_ms") is not None]
    return {
        "elapsed": percentiles(elapsed) if elapsed else {"p50": 0, "p95": 0, "p99": 0, "mean": 0, "std": 0},
        "clientWall": percentiles(client_wall) if client_wall else {"p50": 0, "p95": 0, "p99": 0, "mean": 0, "std": 0},
        "successRate": round(sum(1 for r in records if r.get("ok")) / len(records) * 100, 1) if records else 0,
    }


async def run_projection_limits(base_url, iterations, cooldown):
    """Exp 07 limit별 hydration/projection 계측."""
    matrix_iterations = min(iterations, 10)
    print(f"\n--- 프로젝션 limit matrix ({len(PROJECTION_LIMITS)}단계, 각 {matrix_iterations}회) ---")
    rows = []

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for limit in PROJECTION_LIMITS:
            baseline_path = f"/api/experiments/projection?limit={limit}"
            optimized_path = f"/api/experiments/projection/optimized?limit={limit}"
            baseline = await sample_endpoint(session, base_url, "GET", baseline_path, matrix_iterations, cooldown)
            optimized = await sample_endpoint(session, base_url, "GET", optimized_path, matrix_iterations, cooldown)

            b_summary = summarize_records(baseline)
            o_summary = summarize_records(optimized)
            sample_b = next((r["data"] for r in baseline if r.get("ok")), {})
            sample_o = next((r["data"] for r in optimized if r.get("ok")), {})
            ids_equal = [item.get("id") for item in sample_b.get("data", [])] == [
                item.get("id") for item in sample_o.get("data", [])
            ]
            keys_equal = True
            if sample_b.get("data") and sample_o.get("data"):
                keys_equal = set(sample_b["data"][0].keys()) == set(sample_o["data"][0].keys())

            rows.append({
                "limit": limit,
                "baseline": {
                    "p50": round_metric(b_summary["elapsed"]["p50"], 2),
                    "query_ms": average(collect_metric(baseline, "query_ms")),
                    "transform_ms": average(collect_metric(baseline, "transform_ms")),
                    "response_bytes": average(collect_data_field(baseline, "response_bytes")),
                    "selected_columns": sample_b.get("selected_columns"),
                },
                "optimized": {
                    "p50": round_metric(o_summary["elapsed"]["p50"], 2),
                    "query_ms": average(collect_metric(optimized, "query_ms")),
                    "transform_ms": average(collect_metric(optimized, "transform_ms")),
                    "response_bytes": average(collect_data_field(optimized, "response_bytes")),
                    "selected_columns": sample_o.get("selected_columns"),
                },
                "improvementRatio": improvement_ratio(b_summary["elapsed"]["p50"], o_summary["elapsed"]["p50"]),
                "ids_equal": ids_equal,
                "keys_equal": keys_equal,
            })
            print(
                f"  limit={limit:>5}: baseline={b_summary['elapsed']['p50']:.1f}ms, "
                f"optimized={o_summary['elapsed']['p50']:.1f}ms, equal={ids_equal and keys_equal}"
            )

    return rows


async def run_loader_fanout(base_url, iterations, cooldown):
    """Exp 08 joinedload/selectinload semantic equality and row explosion metadata."""
    rounds = min(iterations, 10)
    print(f"\n--- 로딩 전략 fanout 측정 (각 {rounds}회) ---")

    timeout = aiohttp.ClientTimeout(total=120)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        baseline = await sample_endpoint(
            session, base_url, "GET", "/api/experiments/loader-strategy?limit=200&target_n=500", rounds, cooldown,
        )
        optimized = await sample_endpoint(
            session, base_url, "GET", "/api/experiments/loader-strategy/optimized?limit=200&target_n=500", rounds, cooldown,
        )

    b_summary = summarize_records(baseline)
    o_summary = summarize_records(optimized)
    sample_b = next((r["data"] for r in baseline if r.get("ok")), {})
    sample_o = next((r["data"] for r in optimized if r.get("ok")), {})
    semantic_equal = all(
        sample_b.get(key) == sample_o.get(key)
        for key in ["products", "reviews", "options"]
    )
    joined_rows = sample_b.get("estimated_joined_rows") or sample_o.get("estimated_joined_rows") or 0
    selectin_rows = sample_o.get("estimated_selectin_rows") or sample_b.get("estimated_selectin_rows") or 0
    row_ratio = round_metric(joined_rows / selectin_rows, 2) if selectin_rows else 0

    print(
        f"  joinedload={b_summary['elapsed']['p50']:.1f}ms, "
        f"selectinload={o_summary['elapsed']['p50']:.1f}ms, row_ratio={row_ratio}x, equal={semantic_equal}"
    )
    return {
        "baseline": {
            "p50": round_metric(b_summary["elapsed"]["p50"], 2),
            "query_count": sample_b.get("query_count"),
            "products": sample_b.get("products"),
            "reviews": sample_b.get("reviews"),
            "options": sample_b.get("options"),
            "estimated_joined_rows": joined_rows,
            "estimated_selectin_rows": sample_b.get("estimated_selectin_rows"),
        },
        "optimized": {
            "p50": round_metric(o_summary["elapsed"]["p50"], 2),
            "query_count": sample_o.get("query_count"),
            "products": sample_o.get("products"),
            "reviews": sample_o.get("reviews"),
            "options": sample_o.get("options"),
            "estimated_joined_rows": sample_o.get("estimated_joined_rows"),
            "estimated_selectin_rows": selectin_rows,
        },
        "semantic_equal": semantic_equal,
        "row_explosion_ratio": row_ratio,
    }


async def request_pool_pressure(session, base_url, path):
    return await request_endpoint(session, base_url, "GET", path)


def summarize_pool_records(records):
    ok_records = [record for record in records if record.get("ok")]
    elapsed = [record["data"].get("elapsed_ms") for record in ok_records if record["data"].get("elapsed_ms") is not None]
    client_wall = [record["client_wall_ms"] for record in records if record.get("client_wall_ms") is not None]
    return {
        "success_rate": round(sum(1 for r in records if r.get("ok")) / len(records) * 100, 1) if records else 0,
        "timeout_count": sum(1 for r in records if not r.get("ok")),
        "total_requests": len(records),
        "p50": round_metric(percentiles(elapsed)["p50"], 2) if elapsed else 0,
        "p95": round_metric(percentiles(elapsed)["p95"], 2) if elapsed else 0,
        "p99": round_metric(percentiles(elapsed)["p99"], 2) if elapsed else 0,
        "client_wall_p50": round_metric(percentiles(client_wall)["p50"], 2) if client_wall else 0,
        "client_wall_p95": round_metric(percentiles(client_wall)["p95"], 2) if client_wall else 0,
        "client_wall_p99": round_metric(percentiles(client_wall)["p99"], 2) if client_wall else 0,
        "avg_pool_wait_ms": average([r["data"].get("pool_wait_ms") for r in ok_records]),
        "avg_connection_hold_ms": average([r["data"].get("connection_hold_ms") for r in ok_records]),
        "avg_db_ms": average([r["data"].get("db_ms") for r in ok_records]),
        "avg_post_process_ms": average([r["data"].get("post_process_ms") for r in ok_records]),
        "pool_size": ok_records[0]["data"].get("pool_size") if ok_records else None,
        "max_overflow": ok_records[0]["data"].get("max_overflow") if ok_records else None,
    }


async def run_pool_pressure_matrix(base_url, iterations):
    """Exp 09 concurrency levels across the configured pool size."""
    rounds = min(iterations, 5)
    print(f"\n--- 커넥션 풀 압박 matrix ({len(POOL_PRESSURE_LEVELS)}단계, 각 {rounds}회) ---")
    results = []

    timeout = aiohttp.ClientTimeout(total=120)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for level in POOL_PRESSURE_LEVELS:
            row = {"concurrency": level}
            for mode, path in {
                "baseline": "/api/experiments/pool-pressure?rows=100&post_ms=80",
                "optimized": "/api/experiments/pool-pressure/optimized?rows=100&post_ms=80",
            }.items():
                records = []
                for _ in range(rounds):
                    tasks = [request_pool_pressure(session, base_url, path) for _ in range(level)]
                    records.extend(await asyncio.gather(*tasks))
                summary = summarize_pool_records(records)
                row[mode] = summary
                print(
                    f"  concurrency={level:>3}, {mode:<9}: p95={summary['p95']:.1f}ms, "
                    f"wait={summary['avg_pool_wait_ms']:.1f}ms, hold={summary['avg_connection_hold_ms']:.1f}ms"
                )
            results.append(row)

    return results


async def run_serialization_breakdown(base_url, iterations, cooldown):
    """Exp 10 payload size and query/transform/serialize breakdown."""
    rounds = min(iterations, 10)
    print(f"\n--- 직렬화 breakdown matrix ({len(SERIALIZATION_ROWS) * len(SERIALIZATION_SHAPES)}조건, 각 {rounds}회) ---")
    results = []

    timeout = aiohttp.ClientTimeout(total=120)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for shape in SERIALIZATION_SHAPES:
            for rows in SERIALIZATION_ROWS:
                result_row = {"rows": rows, "shape": shape}
                for mode, path in {
                    "baseline": f"/api/experiments/serialization?rows={rows}&shape={shape}",
                    "optimized": f"/api/experiments/serialization/optimized?rows={rows}&shape={shape}",
                }.items():
                    records = await sample_endpoint(session, base_url, "GET", path, rounds, cooldown)
                    elapsed = collect_metric(records, "elapsed_ms")
                    query = collect_metric(records, "query_ms")
                    transform = collect_metric(records, "transform_ms")
                    serialize = collect_metric(records, "serialize_ms")
                    payload = collect_metric(records, "payload_bytes")
                    total = median(elapsed)
                    result_row[mode] = {
                        "elapsed_p50": round_metric(total, 2),
                        "query_ms": round_metric(median(query), 2),
                        "transform_ms": round_metric(median(transform), 2),
                        "serialize_ms": round_metric(median(serialize), 2),
                        "payload_bytes": int(median(payload)) if payload else 0,
                        "query_pct": round_metric((median(query) / total * 100), 1) if total and query else 0,
                        "transform_pct": round_metric((median(transform) / total * 100), 1) if total and transform else 0,
                        "serialize_pct": round_metric((median(serialize) / total * 100), 1) if total and serialize else 0,
                    }
                result_row["improvementRatio"] = improvement_ratio(
                    result_row["baseline"]["elapsed_p50"],
                    result_row["optimized"]["elapsed_p50"],
                )
                print(
                    f"  rows={rows:>5}, shape={shape:<6}: "
                    f"baseline={result_row['baseline']['elapsed_p50']:.1f}ms, "
                    f"optimized={result_row['optimized']['elapsed_p50']:.1f}ms"
                )
                results.append(result_row)

    return results


def build_result_json(exp_id, exp_config, analysis, distribution, benchmark_profile="standard"):
    """대시보드 스키마에 맞는 결과 JSON을 생성한다."""
    result = {
        "experimentId": exp_id,
        "name": exp_config["name"],
        "distribution": distribution,
        "benchmarkProfile": benchmark_profile,
        "results": {
            "sqlalchemy": {
                "baseline": analysis["baseline"],
                "optimized": analysis["optimized"],
                "improvementRatio": analysis["improvement_ratio"],
            },
            "statistics": {
                "pValue": analysis["statistics"]["p_value"],
                "effectSize": analysis["statistics"]["effect_size_cohens_d"],
                "confidenceInterval": [
                    analysis["statistics"]["confidence_interval_baseline"]["lower"],
                    analysis["statistics"]["confidence_interval_baseline"]["upper"],
                ],
            },
        },
        "stability": analysis["stability"],
    }
    if exp_config.get("diagnostic"):
        result["diagnostic"] = True
    return result


def select_experiments(suite, experiment):
    if experiment:
        if experiment not in EXPERIMENTS:
            print(f"Unknown experiment: {experiment}")
            print(f"Available: {', '.join(EXPERIMENTS.keys())}")
            return None
        return {experiment: EXPERIMENTS[experiment]}
    ids = LEGACY_EXPERIMENT_IDS if suite == "legacy" else LEGACY_EXPERIMENT_IDS + NEW_EXPERIMENT_IDS
    return {exp_id: EXPERIMENTS[exp_id] for exp_id in ids}


async def main():
    parser = argparse.ArgumentParser(description="QueryLab 벤치마크 실행기")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--cooldown", type=float, default=0.1, help="반복 사이의 대기 시간(초)")
    parser.add_argument("--distribution", default="uniform", choices=["uniform", "zipfian"])
    parser.add_argument("--benchmark-profile", default="standard", choices=["standard", "extended"])
    parser.add_argument("--suite", default="legacy", choices=["legacy", "all"], help="legacy=기존 6개, all=신규 4개 포함")
    parser.add_argument("--experiment", default=None, help="단일 실험 실행 (예: exp-07-projection)")
    parser.add_argument("--output-dir", default="../dashboard/src/data/results")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    experiments = select_experiments(args.suite, args.experiment)
    if experiments is None:
        return

    print(f"=== QueryLab Benchmark Runner ===")
    print(f"Target: {args.base_url}")
    print(f"Iterations: {args.iterations}")
    print(f"Distribution: {args.distribution}")
    print(f"Benchmark profile: {args.benchmark_profile}")
    print(f"Suite: {args.suite}")
    print(f"Output: {output_dir}")
    if any(exp_id in NEW_EXPERIMENT_IDS for exp_id in experiments) and args.benchmark_profile != "extended":
        print("WARNING: exp-07~10은 --benchmark-profile extended 시드에서 신호가 가장 분명합니다.")

    for exp_id, exp_config in experiments.items():
        baseline_latencies, optimized_latencies = await run_experiment(
            args.base_url, exp_id, exp_config, args.iterations, args.cooldown,
        )

        analysis = analyze_experiment(baseline_latencies, optimized_latencies)
        result = build_result_json(exp_id, exp_config, analysis, args.distribution, args.benchmark_profile)

        # Pagination: 단계별 깊이 측정 추가
        if exp_id == "exp-03-pagination":
            depth_results = await run_pagination_depths(
                args.base_url, min(args.iterations, 10), args.cooldown,
            )
            result["pageDepthResults"] = depth_results

        # Concurrency: 동시 접속 부하 테스트 (분포 무관 — uniform에서만 측정)
        if exp_id == "exp-06-concurrency" and args.distribution == "uniform":
            concurrency_results = await run_concurrency_stress(
                args.base_url, args.iterations,
            )
            result["concurrencyResults"] = concurrency_results

        if exp_id == "exp-07-projection":
            result["projectionResults"] = await run_projection_limits(
                args.base_url, args.iterations, args.cooldown,
            )

        if exp_id == "exp-08-loader-strategy":
            result["fanoutResults"] = await run_loader_fanout(
                args.base_url, args.iterations, args.cooldown,
            )

        if exp_id == "exp-09-pool-pressure":
            result["poolPressureResults"] = await run_pool_pressure_matrix(
                args.base_url, args.iterations,
            )

        if exp_id == "exp-10-serialization":
            result["serializationBreakdownResults"] = await run_serialization_breakdown(
                args.base_url, args.iterations, args.cooldown,
            )

        out_file = output_dir / f"{exp_id}.json"
        with open(out_file, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"  -> Saved to {out_file}")

    print("\n=== Benchmark complete ===")


if __name__ == "__main__":
    asyncio.run(main())
