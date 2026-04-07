#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR/fastapi-app"

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
RED='\033[0;31m'
NC='\033[0m'

# Defaults
ITERATIONS=30
SCALE=""
BASE_URL="http://localhost:8000"
LOAD_TEST=false
BENCHMARK_PROFILE="standard"
SUITE="legacy"

# Parse args
while [[ $# -gt 0 ]]; do
  case $1 in
    --small)    SCALE="--small"; shift ;;
    --iterations) ITERATIONS="$2"; shift 2 ;;
    --url)      BASE_URL="$2"; shift 2 ;;
    --load-test) LOAD_TEST=true; shift ;;
    --benchmark-profile) BENCHMARK_PROFILE="$2"; [[ "$2" == "extended" ]] && SUITE="all"; shift 2 ;;
    --include-new) BENCHMARK_PROFILE="extended"; SUITE="all"; shift ;;
    -h|--help)
      echo "Usage: ./benchmark.sh [OPTIONS]"
      echo ""
      echo "Options:"
      echo "  --small        1/100 scale (1만 건, 빠른 테스트)"
      echo "  --iterations N 측정 반복 횟수 (default: 30)"
      echo "  --url URL      FastAPI 서버 주소 (default: http://localhost:8000)"
      echo "  --load-test    벤치마크 후 k6 동시성 부하 테스트 실행"
      echo "  --benchmark-profile standard|extended"
      echo "                standard=기존 6개 기본, extended=신규 4개 포함 상황 fixture"
      echo "  --include-new  extended profile로 exp-07~10까지 실행"
      echo ""
      echo "Full scale (100만 건) 기준 약 1시간 소요"
      echo "Small scale 기준 약 5분 소요"
      exit 0 ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

# Check server is running
if ! curl -s "$BASE_URL/health" > /dev/null 2>&1; then
  echo -e "${RED}ERROR: FastAPI server not running at $BASE_URL${NC}"
  echo "  Start it first: ./start.sh"
  exit 1
fi

SCALE_LABEL="FULL (100만 건)"
if [ -n "$SCALE" ]; then
  SCALE_LABEL="SMALL (1만 건)"
fi

echo -e "${CYAN}=== QueryLab Benchmark ===${NC}"
echo -e "  Scale:      ${SCALE_LABEL}"
echo -e "  Iterations: ${ITERATIONS}"
echo -e "  Server:     ${BASE_URL}"
echo -e "  Profile:    ${BENCHMARK_PROFILE}"
echo -e "  Suite:      ${SUITE}"
echo ""

TOTAL_START=$SECONDS

# ---------------------------------------------------------------------------
# Phase 1: Uniform
# ---------------------------------------------------------------------------
echo -e "${YELLOW}[1/4] Seeding uniform data...${NC}"
uv run python ../data-seed/generate_data.py --clean --distribution uniform --benchmark-profile "$BENCHMARK_PROFILE" $SCALE

echo -e "${YELLOW}[2/4] Measuring uniform...${NC}"
uv run python ../data-seed/benchmark_runner.py \
  --base-url "$BASE_URL" \
  --iterations "$ITERATIONS" \
  --distribution uniform \
  --benchmark-profile "$BENCHMARK_PROFILE" \
  --suite "$SUITE" \
  --output-dir ../dashboard/src/data/results

# ---------------------------------------------------------------------------
# Phase 2: Zipfian
# ---------------------------------------------------------------------------
echo -e "${YELLOW}[3/4] Seeding zipfian data...${NC}"
uv run python ../data-seed/generate_data.py --clean --distribution zipfian --benchmark-profile "$BENCHMARK_PROFILE" $SCALE

echo -e "${YELLOW}[4/4] Measuring zipfian...${NC}"
uv run python ../data-seed/benchmark_runner.py \
  --base-url "$BASE_URL" \
  --iterations "$ITERATIONS" \
  --distribution zipfian \
  --benchmark-profile "$BENCHMARK_PROFILE" \
  --suite "$SUITE" \
  --output-dir ../dashboard/src/data/results/zipfian

# 동시성 결과는 분포 무관 — uniform 결과를 zipfian에 복사
if [ -f ../dashboard/src/data/results/exp-06-concurrency.json ]; then
  python3 -c "
import json
with open('../dashboard/src/data/results/exp-06-concurrency.json') as f:
    uniform = json.load(f)
cr = uniform.get('concurrencyResults')
if cr:
    with open('../dashboard/src/data/results/zipfian/exp-06-concurrency.json') as f:
        zipfian = json.load(f)
    zipfian['concurrencyResults'] = cr
    with open('../dashboard/src/data/results/zipfian/exp-06-concurrency.json', 'w') as f:
        json.dump(zipfian, f, indent=2, ensure_ascii=False)
    print('  concurrencyResults copied to zipfian')
"
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
ELAPSED=$(( SECONDS - TOTAL_START ))
MINUTES=$(( ELAPSED / 60 ))
SECS=$(( ELAPSED % 60 ))

echo ""

# ---------------------------------------------------------------------------
# Phase 3 (optional): k6 동시성 부하 테스트
# ---------------------------------------------------------------------------
if [ "$LOAD_TEST" = true ]; then
  if ! command -v k6 &> /dev/null; then
    echo -e "${RED}WARNING: k6가 설치되어 있지 않습니다${NC}"
    echo "  설치: brew install k6  (macOS) 또는 https://k6.io/docs/get-started/installation/"
  else
    echo -e "${YELLOW}[5/5] k6 동시성 부하 테스트 실행 중...${NC}"
    k6 run --env BASE_URL="$BASE_URL" "$SCRIPT_DIR/load-test/k6/concurrency-stress.js"
  fi
fi

echo -e "${GREEN}=== Benchmark Complete (${MINUTES}m ${SECS}s) ===${NC}"
echo -e "  Uniform results: ${CYAN}dashboard/src/data/results/*.json${NC}"
echo -e "  Zipfian results: ${CYAN}dashboard/src/data/results/zipfian/*.json${NC}"
echo ""
echo -e "  Dashboard에서 분포 토글로 결과를 비교하세요: ${CYAN}http://localhost:5173${NC}"
