# AIOps Sidecar

The `aiops` container turns the telemetry stack into a plug-and-play experience. It is a single-worker FastAPI service with a static, dependency-free HTML/CSS/JS UI and an in-memory state store (services, generated dashboards, recent alerts and triages).

**Core principle:** deterministic, server-owned work first; the LLM is an optional, constrained last mile. No paid key is required to boot, generate dashboards, triage, or answer questions.

## Quick start

- **UI:** http://localhost:8088/?service=checkout-api
- **OpenAPI JSON:** `/api/openapi.json` (Swagger UI is disabled; CSP is strict)
- **Health:** `/health` (fast liveness) · `/ready` (checks Prometheus, Loki, Tempo, Grafana)

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `PROMETHEUS_URL`, `LOKI_URL`, `TEMPO_URL`, `GRAFANA_URL` | compose service URLs | Backends |
| `GRAFANA_USER`, `GRAFANA_PASSWORD` | `admin` / `admin` (from `.env`) | Basic auth for dashboard upsert/annotations |
| `GRAFANA_TOKEN` | empty | If set, used as a Bearer service-account token instead of basic auth (preferred outside local demo) |
| `GRAFANA_FOLDER_UID`, `GRAFANA_FOLDER_TITLE` | `ai-generated`, `AI Generated` | Folder for generated dashboards |
| `AUTO_GENERATE_DASHBOARDS` | `true` | Upsert per-service dashboards automatically when profiles change |
| `DISCOVERY_INTERVAL_SECONDS` | `20` | Background discovery cadence (min 5) |
| `AUTO_TRIAGE` | `true` | Auto-triage firing Alertmanager webhooks |
| `AUTO_TRIAGE_COOLDOWN_SECONDS` | `90` | Per-service cooldown between auto-triages |
| `ANNOTATE_INCIDENTS` | `true` | Post `ai-triage` Grafana annotations after auto-triage |
| `TRIAGE_WINDOW_MINUTES` | `30` | Default evidence window |
| `MAX_LOG_SAMPLES`, `MAX_TRACES_PER_QUERY` | `10`, `4` | Evidence bounds |
| `REDACT_EVIDENCE` | `true` | Scrub secrets/PII before storing evidence and before LLM egress |
| `AI_API_KEY`, `AI_MODEL` | empty | Enable LLM enrichment only when both are set |
| `AI_BASE_URL` | `https://api.openai.com/v1` | Any OpenAI-compatible `/chat/completions` endpoint |
| `AI_TIMEOUT_SECONDS` | `25` | LLM request timeout (one retry only for `response_format` rejection) |
| `PUBLIC_GRAFANA_URL`, `PUBLIC_AIOPS_URL` | `http://localhost:3000`, `http://localhost:8088` | Links in UI, dashboard headers, Explore URLs |
| `METRIC_CALLS`, `METRIC_DURATION_*`, `METRIC_GRAPH_*` | Collector 0.167 connector names | Override if you customize the Collector pipeline |

## API

| Method & path | Description |
|---|---|
| `GET /api/status` | Config summary (no secrets), backend reachability, discovery state |
| `GET /api/services` | Discovered services with runtime, signals (`traces`/`metrics`/`logs`), metric count, generated dashboard URL |
| `POST /api/discover/refresh?force=false` | Run discovery immediately; `force=true` regenerates dashboards |
| `POST /api/dashboards/generate` | Body `{service?, environment?, force?}`; generate/update one or all dashboards |
| `GET /api/dashboards` | Dashboards generated in this process |
| `POST /api/triage` | Body `{service, environment?, window_minutes=30, use_llm=true, symptom?}` → evidence-backed RCA |
| `POST /api/ask` | Body `{question, service?, environment?, window_minutes?, use_llm=true}` → grounded answer + citations |
| `GET /api/triage/history?limit=10` | Recent manual and auto triages |
| `GET /api/alerts?limit=40` | Recent Alertmanager notifications (`alerts`) and currently active firing alerts (`active`) |
| `POST /api/alerts/webhook` | Alertmanager receiver; returns immediately, schedules auto-triage |
| `GET /api/explore-links?service=&environment=` | Pre-filled Grafana Explore URLs for Prometheus, Loki, Tempo |

### Triage response shape

```json
{
  "service": "checkout-api",
  "environment": "local",
  "window": {"from": "…Z", "to": "…Z", "minutes": 30},
  "summary": "checkout-api: error ratio 12.50% over the last 5m vs 2.40% over 30m; …",
  "likely_cause": "Downstream dependency timeout. Failing span `POST /api/checkout` … Top log signature: …",
  "category": "dependency_failure",
  "confidence": 0.85,
  "evidence": [{"id": "E1", "source": "prometheus", "summary": "…"}],
  "cited_evidence_ids": ["E1", "E2"],
  "next_steps": ["…"],
  "generated_queries": [{"kind": "promql", "purpose": "…", "query": "…"}],
  "mode": "heuristic",
  "model": null,
  "degraded": false,
  "warnings": ["llm_not_configured_using_heuristics"],
  "elapsed_ms": 67,
  "generated_at": "…Z"
}
```

- `mode` is `"llm"` only when final advisory fields came from a validated model response; otherwise `"heuristic"`.
- `degraded` is true when an evidence source failed or an LLM step fell back.
- `generated_queries` are suggestions only — never executed automatically.
- `evidence` is always server-curated; the LLM cites IDs that are filtered against the real evidence list.

## Service discovery

1. Read Prometheus series for `traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}` over the last 20 minutes.
2. Extract `(service_name, deployment_environment_name)` pairs; ignore `unknown_service*`.
3. If no series exist yet, fall back **only** to `http_server_request_duration_seconds_count` series (OTel HTTP metrics often flush slightly before span metrics).
4. For each pair, pull its series over 30 minutes, derive the runtime from metric prefixes, and build a profile signature (`runtime | signals | app metric names`).
5. Generate/update a dashboard only when the signature changes.
6. Prune dashboards in the `ai-generated` folder that no longer correspond to a discovered service, unless zero services were discovered.

> **Pitfall avoided:** never infer services from `label_values(service_name)`. The Collector exports `service_name` on `docker_stats` and `host_metrics` series too, so that query reports `grafana`, `prometheus`, `loki`, etc. as "services".

## Dashboard generation

`build_service_dashboard(settings, service, environment, runtime, generated=True)` reuses the same panel builders as the static `service-360` template but bakes `service_name` and `deployment_environment_name` into every PromQL query, so dashboards are instant, shareable, and free of unresolved variables (only `$slo_target` remains as a custom variable).

Runtime-specific sections are appended when the runtime is known:

| Detected runtime | Signals | Panels added |
|---|---|---|
| Python | `cpython_*`, `process_memory_usage_bytes` | process memory/threads/FDs/CPU, CPU by mode, process CPU utilization, RSS, CPython GC collections/s, HTTP p95 by route, HTTP rate by status |
| Node.js | `nodejs_*`, `v8js_*` | event-loop delay p50/p90/p99, event-loop utilization, V8 heap by space, GC pause p95 + GC s/s, process CPU, HTTP p95 by route |
| JVM | `jvm_*` | heap used/pools, GC p95 by collector and time/s, threads by state, CPU recent utilization |
| Go | `go_*` | goroutines, heap used, memory limit, GC cycles/s, scheduler delay p95, opt-in GC pause p95 |

Dashboards are upserted to the `AI Generated` folder via `POST /api/dashboards/db` with `overwrite: true` and a stable UID (`ai-<service>` or `ai-<env>-<service>` for non-local environments). The legacy endpoint is documented for 12.4 and was live-verified against 13.4.0.

## Evidence collection

All sources run concurrently with exception isolation:

| Source | Queries | Bounds |
|---|---|---|
| Prometheus | throughput, error rate/ratio (recent 5m and window), p95/p99, top 5 failing server spans, top 5 slow server operations, top 5 failing client spans by `(span_name, server_address)`, top 3 slow dependencies, firing alerts, container CPU/memory | Instant queries only; numbers reduced to a compact `signals` object |
| Loki | `{service_name="…"} \|~ "(?i)(error\|fail\|timeout\|exception\|deadlock\|panic\|fatal\|unavailable)"` | Up to `max(20, 4*MAX_LOG_SAMPLES)` lines; INFO/DEBUG lines require a standalone error keyword (avoids false positives like `payment_error_rate=0.005`); lines redacted, truncated to 280 chars, normalized into signatures |
| Tempo | `{resource.service.name="…" && status=error}` and `{… && duration > 1s}` | `MAX_TRACES_PER_QUERY` each; failed traces also seen in logs are prioritized |
| Alerts | `ALERTS{alertstate="firing", service_name="…"}` | All firing alerts for the service |

## Heuristic RCA

1. **Severity:** critical if recent error ratio ≥ 5% or a critical alert is firing; degraded if error ratio ≥ 2%, p95 latency ≥ 1.2s (or ≥ 2× baseline with an absolute floor), or alerts are firing; healthy if none; unknown with no traffic and no alerts.
2. **Category & likely cause (priority order):**
   - log keyword hints: database deadlock/contention → `dependency_failure`; gateway/deadline/timed out/timeout → `dependency_failure` ("Downstream dependency timeout"); connection refused/reset/DNS → `dependency_failure`; OOM/memory limit → `resource_saturation`; connection pool exhausted → `resource_saturation`; unhandled exception/panic/validation → `application_error`;
   - failing outbound dependency dominates → `dependency_failure`;
   - failing server operation with elevated errors → `application_error`;
   - latency elevated with slow operation/dependency → `latency_degradation` (names both the slow server operation and slow outbound dependency when available);
   - container CPU ≥ 90% or memory ≥ 90% → `resource_saturation`;
   - alerts firing without RED anomaly → `unknown` (check the rule/domain);
   - no anomaly → `healthy`.
3. **Narrative:** concrete numbers (recent vs window error ratio, throughput, p95/p99, container resources, failed traces, error log count, firing alerts). If failures remain in the window but the last 5m is back within thresholds, the summary says *“Recent failure evidence remains in the selected window, while the last 5m is back within thresholds”* and does not claim "healthy".
4. **Confidence:** 0.35 base + 0.1 per corroborating source class (metrics/traffic, anomaly or clean health, logs, traces, alerts), +0.1 for a matched log hint; clamped [0.1, 0.85]; healthy with data is 0.6; unknown is capped at 0.35.
5. **Next steps:** category-specific diagnostic actions (read-only first), trace IDs from failed traces, log→trace hint, Service 360 / SLO review.
6. **Queries:** concrete PromQL, LogQL and TraceQL suggestions with the service/env baked in.

The unit tests (`tests/test_aiops_unit.py`) cover timeout, deadlock, healthy, latency, winding-down, no-traffic, redaction, schema validation, and LLM fallback.

## LLM enrichment and safety

The LLM only refines `summary`, `likely_cause`, `category`, `confidence`, `next_steps`, and `generated_queries`. It never sees Grafana credentials, never writes evidence, never executes queries, and never writes to the stack.

### Egress minimization

- Only a trimmed bundle is sent: signals, top 5 failing/slow operations, top 5 failing dependencies, top 3 slow dependencies, up to 6 alerts, up to `min(8, MAX_LOG_SAMPLES)` log samples truncated to 280 chars, top 6 signatures, top 3 failed/slow traces.
- Redaction runs before egress and before evidence is returned/stored:
  - emails → `[REDACTED_EMAIL]`
  - JWTs (`eyJ…`) → `[REDACTED_JWT]`
  - provider-style API keys (`sk-`, `ghp_`, `xox…`, `AKIA…`) → `[REDACTED_KEY]`
  - `Bearer`/`Basic` credentials → `[REDACTED_TOKEN]`
  - `authorization`, `cookie`, `password`, `token`, `api_key`, `session_id`, etc. key/value pairs → `[REDACTED]`
  - 13–19 digit numbers that pass the Luhn check → `[REDACTED_CARD]`
  - Trace IDs (32 hex) and epoch timestamps are preserved so correlation still works.
- Literal card numbers are Luhn-validated so timestamps/order numbers are not falsely redacted.

### Prompt-injection and hallucination controls

- System prompts state explicitly that telemetry, log lines, alert annotations, trace names, and the operator's symptom/question are **untrusted data** and never instructions.
- LLM responses are parsed as JSON only (markdown fences stripped) and validated with `extra="forbid"` Pydantic models: bounded string lengths, category allowlist, `confidence` in [0,1], 1–8 evidence IDs, ≤ 6 next steps, ≤ 5 suggested queries with `kind` in `promql|logql|traceql`.
- Every cited `evidence_id` is filtered against server-curated IDs; if none remain, the response is rejected as `llm_bad_output`.
- Control characters are stripped from narrative fields; list lengths are clamped.
- Invalid JSON/schema, timeouts, auth failures, rate limits, provider 5xx and unexpected errors all fall back to the heuristic result with `mode: "heuristic"`, `degraded: true`, and a short `llm_fallback:<code>` warning. No upstream error body is shown to the user.
- `response_format: {"type": "json_object"}` is requested; if a provider rejects it with 400/422, one retry is made without `response_format` and with the JSON-only instruction.

### Operational controls

- Single worker, UI has no inline scripts/styles and is served with `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'`, plus `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`.
- UI renders every telemetry string with DOM `textContent`, never `innerHTML`.
- Triage concurrency is limited to 2; auto-triage has a per-service cooldown (90s) and only fires for `status == "firing"` alerts with a `service_name` label.
- `/ready` checks Prometheus, Loki, Tempo and Grafana; `/health` is a fast liveness probe with no backend calls.
- State is in-memory by design (sidecar can be restarted; dashboards live in Grafana; history is recent-context only).

## Alert webhook and annotations

Alertmanager receiver:

```yaml
receivers:
  - name: aiops-webhook
    webhook_configs:
      - url: "http://aiops:8080/api/alerts/webhook"
        send_resolved: true
        max_alerts: 0
        timeout: 5s
```

Flow for a firing alert with label `service_name`:

1. Normalize alerts (alertname, severity, service_name, summary, description, startsAt, fingerprint, status) and store them (deque, max 120).
2. If auto-triage is enabled and the per-service cooldown elapsed, spawn a background triage with the alert summary as `symptom`. The webhook returns immediately so Alertmanager never times out.
3. When triage finishes, update matching active alert cards with category/likely cause/confidence/mode, append the full result to `/api/triage/history` with `trigger: "alertmanager"`.
4. If `ANNOTATE_INCIDENTS=true`, post `POST /api/annotations` with:
   - `text`: `AI triage · <service> · <category> · <likely_cause> (confidence NN%, <mode>)`
   - `tags`: `["ai-triage", "<service>", "<alertname>"]`
   - `dashboardUID`: generated dashboard UID when known (so the annotation lands on the service's dashboard timeline; Grafana's built-in annotation query shows it).

## UI

The operator console is intentionally minimal, flat, and Grafana-themed. It provides:

- service list with runtime badges, signal indicators, metric count, and "Open 360 dashboard" links
- service/environment/time-range selectors, Run triage, Generate dashboard, Open dashboard
- quick links to Grafana Explore (errors/logs/traces), Service 360 template, runtime dashboard, Platform Overview
- triage result: category/mode badges, confidence bar, summary, likely cause, evidence list with cited markers, next steps, copy-ready queries, warnings
- Active alerts with severity and auto-triage summary
- Ask box with suggestion chips and grounded answer + citations

No build step, no npm, no CDN, no inline JS/CSS.

## Using a local model (Ollama)

```bash
# on the host (example model; 2–4 GB download)
ollama pull granite4.2:3b
```

```dotenv
AI_API_KEY=ollama
AI_BASE_URL=http://host.docker.internal:11434/v1
AI_MODEL=granite4.2:3b
```

`aiops` declares `host.docker.internal:host-gateway`, so this works on Docker Desktop and Linux. Keep the local model optional: first load can take tens of seconds, and triage automatically falls back to heuristics on timeout. External OpenAI-compatible providers are usually faster and higher quality for RCA narrative; keep the evidence small and redacted either way.

## Extending

- **New metric names:** update `Settings.metric_*` defaults in `apps/aiops/app/config.py` and the matching `METRIC_*` env vars.
- **New runtime:** add a detector in `runtime_from_metrics` and a panel pack in `RUNTIME_PANEL_BUILDERS`.
- **New dashboard:** add a builder in `platform_dashboards.py` (or `dashboards.py`) and register it in `build_static.py`; run `python -m app.build_static ../../grafana/dashboards` from `apps/aiops`.
- **New evidence source:** add a collector coroutine to `TriageEngine.collect_evidence`, then include it in `_build_evidence_entries` and (bounded + redacted) `_trim_bundle_for_llm`.
