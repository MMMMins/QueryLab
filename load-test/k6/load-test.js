import http from 'k6/http';
import { check, sleep, group } from 'k6';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';

export const options = {
  scenarios: {
    load: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '30s', target: parseInt(__ENV.VUS || '10') },
        { duration: '2m', target: parseInt(__ENV.VUS || '10') },
        { duration: '30s', target: 0 },
      ],
    },
  },
  thresholds: {
    http_req_duration: ['p(95)<3000'],
    http_req_failed: ['rate<0.05'],
  },
};

export default function () {
  group('exp-01-bulk', () => {
    let res = http.post(`${BASE_URL}/api/experiments/bulk?count=10`, null, {
      tags: { experiment: 'bulk', mode: 'baseline' },
    });
    check(res, { 'bulk baseline 200': (r) => r.status === 200 });

    res = http.post(`${BASE_URL}/api/experiments/bulk/optimized?count=10`, null, {
      tags: { experiment: 'bulk', mode: 'optimized' },
    });
    check(res, { 'bulk optimized 200': (r) => r.status === 200 });
  });

  group('exp-02-relations', () => {
    let res = http.get(`${BASE_URL}/api/experiments/relations?limit=20`, {
      tags: { experiment: 'relations', mode: 'baseline' },
    });
    check(res, { 'relations baseline 200': (r) => r.status === 200 });

    res = http.get(`${BASE_URL}/api/experiments/relations/optimized?limit=20`, {
      tags: { experiment: 'relations', mode: 'optimized' },
    });
    check(res, { 'relations optimized 200': (r) => r.status === 200 });
  });

  group('exp-03-pagination', () => {
    let res = http.get(`${BASE_URL}/api/experiments/pagination?page=50&size=20`, {
      tags: { experiment: 'pagination', mode: 'baseline' },
    });
    check(res, { 'pagination baseline 200': (r) => r.status === 200 });

    res = http.get(`${BASE_URL}/api/experiments/pagination/optimized?cursor=1000&size=20`, {
      tags: { experiment: 'pagination', mode: 'optimized' },
    });
    check(res, { 'pagination optimized 200': (r) => r.status === 200 });
  });

  group('exp-04-search', () => {
    let res = http.get(
      `${BASE_URL}/api/experiments/search?category_id=1&min_price=5000&max_price=100000&limit=20`,
      { tags: { experiment: 'search', mode: 'baseline' } },
    );
    check(res, { 'search baseline 200': (r) => r.status === 200 });

    res = http.get(
      `${BASE_URL}/api/experiments/search/optimized?category_id=1&min_price=5000&max_price=100000&limit=20`,
      { tags: { experiment: 'search', mode: 'optimized' } },
    );
    check(res, { 'search optimized 200': (r) => r.status === 200 });
  });

  group('exp-05-aggregation', () => {
    let res = http.get(`${BASE_URL}/api/experiments/aggregation`, {
      tags: { experiment: 'aggregation', mode: 'baseline' },
    });
    check(res, { 'aggregation baseline 200': (r) => r.status === 200 });

    res = http.get(`${BASE_URL}/api/experiments/aggregation/optimized`, {
      tags: { experiment: 'aggregation', mode: 'optimized' },
    });
    check(res, { 'aggregation optimized 200': (r) => r.status === 200 });
  });

  group('exp-06-concurrency', () => {
    let res = http.post(
      `${BASE_URL}/api/experiments/concurrency?product_id=1&quantity=1`,
      null,
      { tags: { experiment: 'concurrency', mode: 'baseline' } },
    );
    check(res, { 'concurrency baseline 200': (r) => r.status === 200 });

    res = http.post(
      `${BASE_URL}/api/experiments/concurrency/optimistic?product_id=2&quantity=1`,
      null,
      { tags: { experiment: 'concurrency', mode: 'optimistic' } },
    );
    check(res, { 'concurrency optimistic 200': (r) => r.status === 200 });

    res = http.post(
      `${BASE_URL}/api/experiments/concurrency/pessimistic?product_id=3&quantity=1`,
      null,
      { tags: { experiment: 'concurrency', mode: 'pessimistic' } },
    );
    check(res, { 'concurrency pessimistic 200': (r) => r.status === 200 });
  });

  sleep(0.5);
}
