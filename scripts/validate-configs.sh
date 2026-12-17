#!/usr/bin/env bash
# Validate every config file with the real pinned tool image (no stack needs to run).
# Works on Linux/macOS and Windows Git Bash via Docker Desktop.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
if command -v cygpath >/dev/null 2>&1; then
  # Git Bash: Docker Desktop needs a Windows drive path (C:/...) for -v mounts.
  ROOT="$(cygpath -m "${ROOT}")"
fi
export MSYS_NO_PATHCONV=1

pass() { printf '  [OK] %s\n' "$1"; }
run() {
  local label="$1"; shift
  if "$@" >/tmp/o11y-validate.out 2>&1; then
    pass "$label"
  else
    echo "  [FAIL] $label"
    sed -n '1,40p' /tmp/o11y-validate.out
    exit 1
  fi
}

echo "== Static files =="
run "python tests/validate_static.py" python "$ROOT/tests/validate_static.py"
run "python compile apps/aiops + tests" python -m py_compile "$ROOT"/apps/aiops/app/*.py "$ROOT"/tests/*.py "$ROOT"/scripts/import_community.py
run "node --check inventory instrumentation" node --check "$ROOT/apps/inventory-api/instrumentation.cjs"
run "node --check inventory server" node --check "$ROOT/apps/inventory-api/server.cjs"
run "node --check aiops UI js" node --check "$ROOT/apps/aiops/app/static/app.js"
run "node --check loadgen python (syntax)" python -m py_compile "$ROOT/apps/loadgen/loadgen.py"
run "shell syntax: scripts/*.sh" bash -n "$ROOT/scripts/demo-fault.sh" "$ROOT/scripts/demo-reset.sh" "$ROOT/scripts/validate-configs.sh"

echo "== Docker Compose =="
run "docker compose config -q" docker compose --project-directory "$ROOT" -f "$ROOT/docker-compose.yml" config -q

echo "== OTel Collector =="
run "collector validate (otelcol-contrib 0.167.0)" docker run --rm \
  -v "$ROOT/configs/otel-collector/config.yaml:/etc/otelcol-contrib/config.yaml:ro" \
  otel/opentelemetry-collector-contrib:0.167.0 validate --config=/etc/otelcol-contrib/config.yaml

echo "== Prometheus & Alertmanager =="
run "promtool check config" docker run --rm --entrypoint /bin/promtool \
  -v "$ROOT/configs/prometheus:/etc/prometheus:ro" prom/prometheus:v3.17.0 check config /etc/prometheus/prometheus.yml
run "promtool check rules" docker run --rm --entrypoint /bin/promtool \
  -v "$ROOT/configs/prometheus:/etc/prometheus:ro" prom/prometheus:v3.17.0 check rules \
  /etc/prometheus/rules/10-recording.yml /etc/prometheus/rules/20-alerts.yml
run "amtool check-config" docker run --rm --entrypoint /bin/amtool \
  -v "$ROOT/configs/alertmanager:/etc/alertmanager:ro" prom/alertmanager:v0.35.1 check-config /etc/alertmanager/alertmanager.yml

echo "== Grafana Alloy =="
run "alloy validate" docker run --rm \
  -v "$ROOT/configs/alloy/config.alloy:/etc/alloy/config.alloy:ro" grafana/alloy:v1.23.0 validate /etc/alloy/config.alloy

echo "== Loki & Tempo =="
run "loki -verify-config" docker run --rm -v "$ROOT/configs/loki:/config:ro" \
  grafana/loki:3.7.11 -config.file=/config/loki.yaml -verify-config=true
run "tempo -config.verify" docker run --rm -v "$ROOT/configs/tempo:/config:ro" \
  grafana/tempo:3.1.2 -config.file=/config/tempo.yaml -config.verify=true

echo "All configuration checks passed."
