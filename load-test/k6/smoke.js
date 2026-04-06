import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';

export const options = {
  vus: 1,
  duration: '30s',
  thresholds: {
    http_req_duration: ['p(95)<2000'],
    http_req_failed: ['rate<0.01'],
  },
};

export default function () {
  // Exp1: Bulk Insert baseline
  let res = http.post(`${BASE_URL}/api/experiments/bulk?count=10`);
  check(res, { 'bulk baseline 200': (r) => r.status === 200 });

  // Exp1: Bulk Insert optimized
  res = http.post(`${BASE_URL}/api/experiments/bulk/optimized?count=10`);
  check(res, { 'bulk optimized 200': (r) => r.status === 200 });

  // Exp2: Relations baseline
  res = http.get(`${BASE_URL}/api/experiments/relations?limit=20`);
  check(res, { 'relations baseline 200': (r) => r.status === 200 });

  // Exp2: Relations optimized
  res = http.get(`${BASE_URL}/api/experiments/relations/optimized?limit=20`);
  check(res, { 'relations optimized 200': (r) => r.status === 200 });

  // Exp3: Pagination baseline
  res = http.get(`${BASE_URL}/api/experiments/pagination?page=50&size=20`);
  check(res, { 'pagination baseline 200': (r) => r.status === 200 });

  // Exp3: Pagination optimized
  res = http.get(`${BASE_URL}/api/experiments/pagination/optimized?cursor=1000&size=20`);
  check(res, { 'pagination optimized 200': (r) => r.status === 200 });

  // Exp4: Search baseline
  res = http.get(`${BASE_URL}/api/experiments/search?category_id=1&min_price=5000&max_price=100000&limit=20`);
  check(res, { 'search baseline 200': (r) => r.status === 200 });

  // Exp4: Search optimized
  res = http.get(`${BASE_URL}/api/experiments/search/optimized?category_id=1&min_price=5000&max_price=100000&limit=20`);
  check(res, { 'search optimized 200': (r) => r.status === 200 });

  // Exp5: Aggregation baseline
  res = http.get(`${BASE_URL}/api/experiments/aggregation`);
  check(res, { 'aggregation baseline 200': (r) => r.status === 200 });

  // Exp5: Aggregation optimized
  res = http.get(`${BASE_URL}/api/experiments/aggregation/optimized`);
  check(res, { 'aggregation optimized 200': (r) => r.status === 200 });

  // Exp6: Concurrency baseline
  res = http.post(`${BASE_URL}/api/experiments/concurrency?product_id=1&quantity=1`);
  check(res, { 'concurrency baseline 200': (r) => r.status === 200 });

  // Exp6: Concurrency optimistic
  res = http.post(`${BASE_URL}/api/experiments/concurrency/optimistic?product_id=2&quantity=1`);
  check(res, { 'concurrency optimistic 200': (r) => r.status === 200 });

  // Exp6: Concurrency pessimistic
  res = http.post(`${BASE_URL}/api/experiments/concurrency/pessimistic?product_id=3&quantity=1`);
  check(res, { 'concurrency pessimistic 200': (r) => r.status === 200 });

  sleep(1);
}
