#!/usr/bin/env sh
# Run k6 load against checkout-api (or any TARGET_URL on the o11y-apps network).
set -eu

TARGET_URL="${TARGET_URL:-http://checkout-api:8000}"
VUS="${VUS:-5}"
DURATION="${DURATION:-45s}"
NETWORK="${COMPOSE_APPS_NETWORK:-o11y-apps}"
K6_IMAGE="${K6_IMAGE:-grafana/k6:0.55.0}"

REPO_ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"

exec docker run --rm \
  --network "$NETWORK" \
  -e "TARGET_URL=$TARGET_URL" \
  -e "VUS=$VUS" \
  -e "DURATION=$DURATION" \
  -v "$REPO_ROOT/scripts/k6-load.js:/scripts/k6-load.js:ro" \
  "$K6_IMAGE" run /scripts/k6-load.js
