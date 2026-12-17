#!/usr/bin/env bash
# Reset the checkout-api fault profile to its baseline immediately.
set -euo pipefail

CHECKOUT_URL="${CHECKOUT_URL:-http://localhost:8089}"
HEADERS=(-H "Content-Type: application/json")
if [ -n "${ADMIN_TOKEN:-}" ]; then
  HEADERS+=(-H "X-Admin-Token: ${ADMIN_TOKEN}")
fi

curl -fsS -X POST "${HEADERS[@]}" -d '{"reset": true}' "${CHECKOUT_URL}/admin/fault"
echo
echo "Fault profile reset. Alerts will resolve after their evaluation windows."
