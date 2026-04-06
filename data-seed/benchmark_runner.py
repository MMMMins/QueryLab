"""
QueryLab 벤치마크 실행기
- 베이스라인 및 최적화 엔드포인트를 N회 실행
- 응답의 elapsed_ms에서 지연시간 수집
- 대시보드 스키마에 맞는 결과 JSON 생성 (기획서 11.3절)
"""

import argparse
import asyncio
import json
import time
from pathlib import Path

import aiohttp

from stats_util import analyze_experiment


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
}


async def call_endpoint(session, base_url, method, path):
    url = f"{base_url}{path}"
    if method == "GET":
        async with session.get(url) as resp:
            data = await resp.json()
            return data.get("elapsed_ms", 0)
    else:
        async with session.post(url) as resp:
            data = await resp.json()
            return data.get("elapsed_ms", 0)


async def run_experiment(base_url, exp_id, exp_config, iterations, cooldown):
    print(f"\n--- {exp_id}: {exp_config['name']} ---")

    async with aiohttp.ClientSession() as session:
        # 워밍업 (5회 요청)
        print("  워밍업 중...", end=" ", flush=True)
        for _ in range(5):
            await call_endpoint(session, base_url, exp_config["baseline"]["method"], exp_config["baseline"]["path"])
            await call_endpoint(session, base_url, exp_config["optimized"]["method"], exp_config["optimized"]["path"])
        print("done")

        # 베이스라인 측정
        baseline_latencies = []
        print(f"  베이스라인 ({iterations}회 반복)...", end=" ", flush=True)
        for i in range(iterations):
            latency = await call_endpoint(
                session, base_url,
                exp_config["baseline"]["method"],
                exp_config["baseline"]["path"],
            )
            baseline_latencies.append(latency)
            await asyncio.sleep(cooldown)
        print(f"done (median={sorted(baseline_latencies)[len(baseline_latencies)//2]:.1f}ms)")

        # 최적화 측정
        optimized_latencies = []
        print(f"  최적화 ({iterations}회 반복)...", end=" ", flush=True)
        for i in range(iterations):
            latency = await call_endpoint(
                session, base_url,
                exp_config["optimized"]["method"],
                exp_config["optimized"]["path"],
            )
            optimized_latencies.append(latency)
            await asyncio.sleep(cooldown)
        print(f"done (median={sorted(optimized_latencies)[len(optimized_latencies)//2]:.1f}ms)")

    return baseline_latencies, optimized_latencies


CONCURRENCY_LEVELS = [1, 5, 10, 20, 50]

CONCURRENCY_MODES = {
    "baseline": {"method": "POST", "path_tpl": "/api/experiments/concurrency?product_id={pid}&quantity=1"},
    "optimistic": {"method": "POST", "path_tpl": "/api/experiments/concurrency/optimistic?product_id={pid}&quantity=1"},
    "pessimistic": {"method": "POST", "path_tpl": "/api/experiments/concurrency/pessimistic?product_id={pid}&quantity=1"},
}

# 모드별 product_id 분리 (교차 오염 방지)
MODE_PIDS = {"baseline": 1, "optimistic": 2, "pessimistic": 3}


async def call_endpoint_full(session, base_url, method, path):
    """응답 전체를 반환한다 (동시성 테스트용)."""
    url = f"{base_url}{path}"
    if method == "GET":
        async with session.get(url) as resp:
            return await resp.json()
    else:
        async with session.post(url) as resp:
            return await resp.json()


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
    """동시 접속 수별 baseline / optimistic / pessimistic 성능을 측정한다.

    각 라운드:
      1. 재고를 initial_stock으로 리셋
      2. N개 동시 요청 발사 (각 quantity=1)
      3. 실제 재고 조회
      4. 정합성 = 실제 차감량 / 기대 차감량(=성공 응답 수)
    """
    rounds = min(iterations, 5)
    initial_stock = 10000
    print(f"\n--- 동시성 부하 테스트 ({len(CONCURRENCY_LEVELS)}단계, 각 {rounds}회) ---")
    results = []

    async with aiohttp.ClientSession() as session:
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

                arr = sorted(all_latencies)
                p50 = arr[len(arr) // 2] if arr else 0
                success_rate = round(success_count / total_count * 100, 1) if total_count > 0 else 0
                avg_integrity = round(sum(integrity_scores) / len(integrity_scores), 1) if integrity_scores else None

                mode_result = {
                    "success_rate": success_rate,
                    "p50": round(p50, 2),
                    "total_requests": total_count,
                    "data_integrity": avg_integrity,
                }
                if mode_name == "optimistic" and success_count > 0:
                    mode_result["avg_retries"] = round(retry_sum / success_count, 2)

                level_result[mode_name] = mode_result
                print(f"  concurrency={level:>3}, {mode_name:<12}: p50={p50:.1f}ms, success={success_rate}%, integrity={avg_integrity}%")

            results.append(level_result)

    return results


PAGINATION_DEPTHS = [1, 10, 50, 100, 200, 500, 1000, 2000, 5000]


async def run_pagination_depths(base_url, iterations, cooldown):
    """페이지 깊이별 OFFSET vs Cursor 성능을 단계적으로 측정한다."""
    print(f"\n--- 페이지 깊이별 측정 ({len(PAGINATION_DEPTHS)}단계, 각 {iterations}회) ---")
    results = []

    async with aiohttp.ClientSession() as session:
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

            offset_med = sorted(offset_latencies)[len(offset_latencies) // 2]
            cursor_med = sorted(cursor_latencies)[len(cursor_latencies) // 2]
            print(f"  page={page:>5}: offset={offset_med:.1f}ms, cursor={cursor_med:.1f}ms")

            results.append({
                "page": page,
                "offset_p50": round(offset_med, 2),
                "cursor_p50": round(cursor_med, 2),
            })

    return results


def build_result_json(exp_id, exp_config, analysis, distribution):
    """대시보드 스키마에 맞는 결과 JSON을 생성한다."""
    return {
        "experimentId": exp_id,
        "name": exp_config["name"],
        "distribution": distribution,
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


async def main():
    parser = argparse.ArgumentParser(description="QueryLab 벤치마크 실행기")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--cooldown", type=float, default=0.1, help="반복 사이의 대기 시간(초)")
    parser.add_argument("--distribution", default="uniform", choices=["uniform", "zipfian"])
    parser.add_argument("--experiment", default=None, help="단일 실험 실행 (예: exp-01-bulk)")
    parser.add_argument("--output-dir", default="../dashboard/src/data/results")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    experiments = EXPERIMENTS
    if args.experiment:
        if args.experiment not in EXPERIMENTS:
            print(f"Unknown experiment: {args.experiment}")
            print(f"Available: {', '.join(EXPERIMENTS.keys())}")
            return
        experiments = {args.experiment: EXPERIMENTS[args.experiment]}

    print(f"=== QueryLab Benchmark Runner ===")
    print(f"Target: {args.base_url}")
    print(f"Iterations: {args.iterations}")
    print(f"Distribution: {args.distribution}")
    print(f"Output: {output_dir}")

    for exp_id, exp_config in experiments.items():
        baseline_latencies, optimized_latencies = await run_experiment(
            args.base_url, exp_id, exp_config, args.iterations, args.cooldown,
        )

        analysis = analyze_experiment(baseline_latencies, optimized_latencies)
        result = build_result_json(exp_id, exp_config, analysis, args.distribution)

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

        out_file = output_dir / f"{exp_id}.json"
        with open(out_file, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"  -> Saved to {out_file}")

    print("\n=== Benchmark complete ===")


if __name__ == "__main__":
    asyncio.run(main())
