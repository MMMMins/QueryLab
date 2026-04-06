"""
QueryLab 벤치마크 분석을 위한 통계 유틸리티.
- Mann-Whitney U 검정
- 95% 신뢰 구간
- Cohen's d 효과 크기
- 개선율 계산
"""

import json
import numpy as np
from scipy import stats


def improvement_ratio(baseline, optimized):
    """개선율(%)을 계산한다."""
    if baseline == 0:
        return 0.0
    return round((baseline - optimized) / baseline * 100, 2)


def percentiles(data):
    """p50, p95, p99 백분위수를 계산한다."""
    arr = np.array(data)
    return {
        "p50": round(float(np.percentile(arr, 50)), 3),
        "p95": round(float(np.percentile(arr, 95)), 3),
        "p99": round(float(np.percentile(arr, 99)), 3),
        "mean": round(float(np.mean(arr)), 3),
        "std": round(float(np.std(arr)), 3),
    }


def throughput(data, duration_sec):
    """처리량(요청/초)을 계산한다."""
    return round(len(data) / duration_sec, 2) if duration_sec > 0 else 0


def mann_whitney_u(baseline_data, optimized_data):
    """Mann-Whitney U 검정 (비모수적)."""
    stat, p_value = stats.mannwhitneyu(
        baseline_data, optimized_data, alternative="two-sided"
    )
    return {
        "statistic": round(float(stat), 4),
        "p_value": round(float(p_value), 6),
        "significant": bool(p_value < 0.05),
    }


def cohens_d(baseline_data, optimized_data):
    """Cohen's d 효과 크기."""
    b = np.array(baseline_data)
    o = np.array(optimized_data)
    pooled_std = np.sqrt((np.std(b, ddof=1) ** 2 + np.std(o, ddof=1) ** 2) / 2)
    if pooled_std == 0:
        return 0.0
    d = (np.mean(b) - np.mean(o)) / pooled_std
    return round(float(d), 4)


def confidence_interval_95(data):
    """부트스트랩을 이용한 95% 신뢰 구간."""
    arr = np.array(data)
    n = len(arr)
    se = stats.sem(arr)
    h = se * stats.t.ppf((1 + 0.95) / 2, n - 1)
    mean = np.mean(arr)
    return {
        "lower": round(float(mean - h), 3),
        "upper": round(float(mean + h), 3),
        "mean": round(float(mean), 3),
    }


def coefficient_of_variation(data):
    """변동계수(CV, %) - 안정적인 측정을 위해 5% 이하여야 한다."""
    arr = np.array(data)
    mean = np.mean(arr)
    if mean == 0:
        return 0.0
    return round(float(np.std(arr) / mean * 100), 2)


def analyze_experiment(baseline_latencies, optimized_latencies):
    """하나의 실험에 대한 전체 분석을 수행한다."""
    b_pct = percentiles(baseline_latencies)
    o_pct = percentiles(optimized_latencies)

    return {
        "baseline": b_pct,
        "optimized": o_pct,
        "improvement_ratio": {
            "p50": improvement_ratio(b_pct["p50"], o_pct["p50"]),
            "p95": improvement_ratio(b_pct["p95"], o_pct["p95"]),
            "p99": improvement_ratio(b_pct["p99"], o_pct["p99"]),
        },
        "statistics": {
            **mann_whitney_u(baseline_latencies, optimized_latencies),
            "effect_size_cohens_d": cohens_d(baseline_latencies, optimized_latencies),
            "confidence_interval_baseline": confidence_interval_95(baseline_latencies),
            "confidence_interval_optimized": confidence_interval_95(optimized_latencies),
        },
        "stability": {
            "baseline_cv": coefficient_of_variation(baseline_latencies),
            "optimized_cv": coefficient_of_variation(optimized_latencies),
        },
    }


if __name__ == "__main__":
    # 간단한 자체 테스트
    np.random.seed(42)
    baseline = np.random.normal(100, 15, 30).tolist()
    optimized = np.random.normal(60, 10, 30).tolist()
    result = analyze_experiment(baseline, optimized)
    print(json.dumps(result, indent=2))
