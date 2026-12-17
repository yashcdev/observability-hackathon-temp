#!/usr/bin/env bash
# Inject a time-boxed incident into checkout-api for demos and tests.
#
# Usage:
#   scripts/demo-fault.sh [payment_error_rate] [payment_delay_ms] [duration_seconds]
# Defaults: 0.5 (50% of payments fail), 200ms payment latency, 120 seconds.
# Environment:
#   CHECKOUT_URL (default http://localhost:8089)
#   ADMIN_TOKEN  (optional; sent as X-Admin-Token if non-empty)
set -euo pipefail

CHECKOUT_URL="${CHECKOUT_URL:-http://localhost:8089}"
ERROR_RATE="${1:-0.5}"
DELAY_MS="${2:-200}"
DURATION="${3:-120}"

HEADERS=(-H "Content-Type: application/json")
if [ -n "${ADMIN_TOKEN:-}" ]; then
  HEADERS+=(-H "X-Admin-Token: ${ADMIN_TOKEN}")
fi

echo "Injecting fault into ${CHECKOUT_URL}: payment_error_rate=${ERROR_RATE}, payment_delay_ms=${DELAY_MS}, duration_seconds=${DURATION}"
curl -fsS -X POST "${HEADERS[@]}" \
  -d "{\"payment_error_rate\": ${ERROR_RATE}, \"payment_delay_ms\": ${DELAY_MS}, \"duration_seconds\": ${DURATION}}" \
  "${CHECKOUT_URL}/admin/fault"
echo
echo "Watch: Service 360 / SLO & Alerts in Grafana and the AIOps Console (http://localhost:8088)."
echo "Expected: error ratio rises within ~30s, ServiceHighErrorRate fires in Alertmanager after ~1-2 min,"
echo "AIOps auto-triages it and posts an ai-triage annotation on the generated dashboard."
