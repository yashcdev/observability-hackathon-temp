// Plug-and-play k6 load generator for the OTel observability starter.
// Run via: sh scripts/run-k6.sh   (or: make k6)
// Override target/load: TARGET_URL=http://my-app:8000 VUS=8 DURATION=60s sh scripts/run-k6.sh

import http from "k6/http";
import { check, sleep } from "k6";
import { Rate, Trend } from "k6/metrics";

const BASE_URL = (__ENV.TARGET_URL || "http://checkout-api:8000").replace(/\/+$/, "");
const checkoutErrorRate = new Rate("checkout_errors");
const checkoutDuration = new Trend("checkout_duration_ms");

export const options = {
  stages: [
    { duration: __ENV.RAMP_UP || "15s", target: Number(__ENV.VUS || 5) },
    { duration: __ENV.DURATION || "45s", target: Number(__ENV.VUS || 5) },
    { duration: "10s", target: 0 },
  ],
  thresholds: {
    http_req_failed: ["rate<0.05"],
    http_req_duration: ["p(95)<1200"],
    checkout_errors: ["rate<0.05"],
  },
};

const PRODUCT_IDS = [1, 2, 3, 4];

export default function () {
  const roll = Math.random() * 100;

  if (roll < 48) {
    const res = http.get(`${BASE_URL}/api/products`, { tags: { endpoint: "products" } });
    check(res, { "products 200": (r) => r.status === 200 });
  } else if (roll < 88) {
    const productId = PRODUCT_IDS[Math.floor(Math.random() * PRODUCT_IDS.length)];
    const res = http.post(
      `${BASE_URL}/api/checkout`,
      JSON.stringify({ product_id: productId }),
      {
        headers: { "Content-Type": "application/json" },
        tags: { endpoint: "checkout" },
      }
    );
    checkoutDuration.add(res.timings.duration);
    checkoutErrorRate.add(res.status >= 500 || res.status === 0);
    check(res, { "checkout 200": (r) => r.status === 200 });
  } else if (roll < 93) {
    const res = http.get(`${BASE_URL}/api/slow`, { tags: { endpoint: "slow" } });
    check(res, { "slow 200": (r) => r.status === 200 });
  } else {
    const res = http.get(`${BASE_URL}/health`, { tags: { endpoint: "health" } });
    check(res, { "health 200": (r) => r.status === 200 });
  }

  sleep(0.3);
}
