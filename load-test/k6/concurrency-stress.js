import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Trend } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';

// 모드별 커스텀 메트릭
const baselineLatency = new Trend('baseline_latency', true);
const optimisticLatency = new Trend('optimistic_latency', true);
const pessimisticLatency = new Trend('pessimistic_latency', true);
const baselineFailures = new Counter('baseline_failures');
const optimisticFailures = new Counter('optimistic_failures');
const pessimisticFailures = new Counter('pessimistic_failures');

export const options = {
  scenarios: {
    // 각 모드를 순차적으로 실행하여 독립적으로 측정
    baseline: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '15s', target: 10 },
        { duration: '30s', target: 10 },
        { duration: '15s', target: 50 },
        { duration: '30s', target: 50 },
        { duration: '15s', target: 100 },
        { duration: '30s', target: 100 },
        { duration: '15s', target: 0 },
      ],
      exec: 'baseline',
    },
    optimistic: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '15s', target: 10 },
        { duration: '30s', target: 10 },
        { duration: '15s', target: 50 },
        { duration: '30s', target: 50 },
        { duration: '15s', target: 100 },
        { duration: '30s', target: 100 },
        { duration: '15s', target: 0 },
      ],
      exec: 'optimistic',
      startTime: '2m30s',
    },
    pessimistic: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '15s', target: 10 },
        { duration: '30s', target: 10 },
        { duration: '15s', target: 50 },
        { duration: '30s', target: 50 },
        { duration: '15s', target: 100 },
        { duration: '30s', target: 100 },
        { duration: '15s', target: 0 },
      ],
      exec: 'pessimistic',
      startTime: '5m',
    },
  },
  thresholds: {
    http_req_duration: ['p(95)<3000'],
    http_req_failed: ['rate<0.10'],
    baseline_latency: ['p(95)<2000'],
    optimistic_latency: ['p(95)<3000'],
    pessimistic_latency: ['p(95)<3000'],
  },
};

// 테스트 전 재고 리셋
export function setup() {
  const stock = 1000000;
  http.put(`${BASE_URL}/api/experiments/concurrency/reset-stock?product_id=1&stock=${stock}`);
  http.put(`${BASE_URL}/api/experiments/concurrency/reset-stock?product_id=2&stock=${stock}`);
  http.put(`${BASE_URL}/api/experiments/concurrency/reset-stock?product_id=3&stock=${stock}`);
  return { stock };
}

// 같은 product_id에 동시 요청 → 락 경합 발생
export function baseline() {
  const res = http.post(
    `${BASE_URL}/api/experiments/concurrency?product_id=1&quantity=1`,
    null,
    { tags: { mode: 'baseline' } },
  );
  check(res, { 'baseline 200': (r) => r.status === 200 });

  const body = res.json();
  baselineLatency.add(body.elapsed_ms || 0);
  if (!body.success) baselineFailures.add(1);

  sleep(0.1);
}

export function optimistic() {
  const res = http.post(
    `${BASE_URL}/api/experiments/concurrency/optimistic?product_id=2&quantity=1`,
    null,
    { tags: { mode: 'optimistic' } },
  );
  check(res, { 'optimistic 200': (r) => r.status === 200 });

  const body = res.json();
  optimisticLatency.add(body.elapsed_ms || 0);
  if (!body.success) optimisticFailures.add(1);

  sleep(0.1);
}

export function pessimistic() {
  const res = http.post(
    `${BASE_URL}/api/experiments/concurrency/pessimistic?product_id=3&quantity=1`,
    null,
    { tags: { mode: 'pessimistic' } },
  );
  check(res, { 'pessimistic 200': (r) => r.status === 200 });

  const body = res.json();
  pessimisticLatency.add(body.elapsed_ms || 0);
  if (!body.success) pessimisticFailures.add(1);

  sleep(0.1);
}
