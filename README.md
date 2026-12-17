# OTel Observability Hackathon Starter

**A plug-and-play, OpenTelemetry-native observability stack with a Grafana dashboard portfolio and an AIOps sidecar.**


One command starts metrics, logs, traces, service graph, synthetic checks, alerting, provisioned dashboards, auto-generated per-service dashboards, and evidence-first AI triage. Any application that sends OTLP appears automatically — Python, Node.js, Java, Go, .NET, or anything else.

Built for the **Observability Hackathon** (19 Dec 2026, A. P. Shah Institute of Technology, Thane) and inspired by the CloudAdhar × Grafana & Friends Mumbai workshop and the Grafana "Getting Started with Dashboard Design" webinar.

| OTel Platform Overview | Service 360 (checkout-api) | AIOps Console (offline heuristic) |
|---|---|---|
| ![Platform Overview](docs/images/platform-overview.png) | ![Service 360](docs/images/service-360.png) | ![AIOps Console](docs/images/aiops-console.png) |

---

## What you get

| Capability | Implementation |
|---|---|
| **One OTLP endpoint for any app** | OTel Collector Contrib `0.167.0` gateway (`:4317` gRPC / `:4318` HTTP). Receives traces, metrics, logs. No per-language agent to operate. |
| **Universal RED + service graph** | Collector `span_metrics` + `service_graph` connectors derive server/client RED metrics and dependency edges from spans alone. A Java service and a Go service get the same dashboard as the Python/Node demos. |
| **Metrics** | Prometheus `v3.17.0` (7d / 2GB retention), Prometheus rules (11 recording + 12 alerting), Alertmanager `0.35.1`. |
| **Logs** | Loki `3.7.11` native OTLP ingestion (`/otlp/v1/logs`) with structured metadata (`trace_id`, `span_id`, `severity_text`). Alloy `1.23.0` collects stdout/stderr from uninstrumented containers as a fallback. |
| **Traces** | Tempo `3.1.2` (trace storage only), TraceQL search, logs↔traces correlation in both directions. |
| **Dashboards** | Grafana `13.4.0` with 15 provisioned, plugin-free dashboards (including 4 Persona views + Agentic/LLM) + auto-generated per-service 360 dashboards. Designed with the webinar's hierarchy (health first, RED/USE, drilldowns, units, thresholds, annotations). |
| **Synthetic monitoring** | Blackbox Exporter `0.30.0` probing platform + app health endpoints and any external URLs in `configs/prometheus/targets/external.yml` (hot-reloaded). |
| **AI layer** | `aiops` FastAPI sidecar: discovers services from Prometheus, generates tailored Service 360 dashboards via the Grafana API, runs evidence-first incident triage, answers grounded questions, auto-triages Alertmanager webhooks, and annotates Grafana. **Works fully offline with deterministic heuristics**; optionally enriches with any OpenAI-compatible LLM. |
| **Demo workload** | `checkout-api` (Python 3.14, FastAPI/OTel) → `inventory-api` (Node 26, Express/OTel) → PostgreSQL 18. Cross-service traces, DB spans, OTLP logs with shared trace IDs, custom business metrics, runtime metrics, and time-boxed fault injection. |
| **Production-leaning defaults** | Pinned image/package versions, healthchecks on every image that supports them, startup ordering, loopback-only ports, named volumes, memory/CPU/pids limits, read-only root filesystems, dropped capabilities, no-new-privileges, secret-free `.env.example`, retention bounds, CI, tests, runbook. |

---

## Architecture

```mermaid
flowchart LR
  subgraph Apps["apps network"]
    LG[loadgen] --> C["checkout-api<br/>Python 3.14 · OTel"]
    C -->|"HTTP + traceparent"| I["inventory-api<br/>Node 26 · OTel"]
    I --> P[(PostgreSQL 18)]
    AL[Alloy] -.->|"stdout fallback logs"| OC
  end

  C -->|OTLP/HTTP| OC["OTel Collector 0.167<br/>otlp · memory_limiter · connectors"]
  I -->|OTLP/HTTP| OC

  subgraph Obs["observability network"]
    OC -->|otlp_http| T[Tempo 3.1.2<br/>traces]
    OC -->|"otlp_http /otlp/v1/logs"| L[Loki 3.7.11<br/>logs + structured metadata]
    OC -->|"span_metrics + service_graph + app/host/container metrics"| PR[Prometheus 3.17<br/>+ rules]
    PR -->|alerts| AM[Alertmanager 0.35.1]
    PR --- G[Grafana 13.4.0<br/>10 provisioned dashboards]
    L --- G
    T --- G
    AM -->|"webhook /api/alerts/webhook"| AI[AIOps sidecar<br/>FastAPI]
    AI -->|"PromQL · LogQL · TraceQL"| PR & L & T
    AI -->|"upsert dashboards + annotations"| G
    BB[Blackbox Exporter] --> PR
  end
```

Key design choices are explained in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), including why the Collector (not Tempo's metrics-generator) owns RED metrics, why OTLP/HTTP is the default, and how discovery avoids container-metric false positives.

---

## Quick start

**Prerequisites:** Docker Desktop or Docker Engine + Compose v2; ~8 GB RAM available to Docker; free loopback ports (configurable in `.env`). Tested with Docker 29.9 / Compose 5.7 on Windows 11 and Linux-style Docker images.

```bash
git clone <your-fork-or-this-repo-url> observability-hackathon-temp
cd observability-hackathon-temp

cp .env.example .env        # optional: change passwords/ports here
docker compose up -d --build
docker compose ps -a        # wait until services are healthy (Grafana can take ~60-90s on first start)

# Verify the whole stack end to end
python tests/smoke_test.py
```

`loki-init` is a one-shot container that fixes ownership of the Loki volume and exits `0` by design — `docker compose ps` hides it. The full 29-check smoke test should report `29/29 checks passed`.

### URLs (defaults, all bound to `127.0.0.1`)

| What | URL | Notes |
|---|---|---|
| **Grafana** | http://localhost:3000 | `admin` / `admin` on first start; change in `.env` before sharing |
| **AIOps Console** | http://localhost:8088 | No login; read-only triage + dashboard generation |
| Prometheus | http://localhost:9090 | Targets, rules, alerts |
| Alertmanager | http://localhost:9093 | Alert groups, silences |
| Loki | http://localhost:3100 | LogQL API |
| Tempo | http://localhost:3200 | TraceQL / trace API |
| OTel Collector | http://localhost:13133/healthz · `:8889/metrics` · `:8888/metrics` | OTLP ingest on `:4317` / `:4318` |
| checkout-api | http://localhost:8089 | `POST /admin/fault` demo control |
| inventory-api | http://localhost:8082 | |
| Alloy UI | http://localhost:12345 | Fallback log pipeline |

Ports and bind address are controlled by `.env` (`BIND_IP`, `GRAFANA_PORT`, etc.). If you change `GRAFANA_PORT`, also update `GRAFANA_ROOT_URL`, `PUBLIC_GRAFANA_URL`, and the dashboard/runbook URLs in `configs/prometheus/rules/20-alerts.yml` (documented in [docs/PRODUCTION.md](docs/PRODUCTION.md)).

### First five minutes

1. Open **Grafana → Dashboards → Observability Hackathon → OTel Platform Overview** (also the home dashboard). Confirm services `checkout-api` and `inventory-api` are reporting spans.
2. Open **Service 360**, choose `checkout-api` → `local`. Check the top row, RED panels, service graph (`checkout-api → inventory-api → inventory`), logs, and failed/slow traces.
3. Open **Dashboards → AI Generated → checkout-api · Service 360** — created automatically by AIOps with Python runtime panels. `inventory-api` gets Node.js runtime panels.
4. Open **AIOps Console** (`http://localhost:8088`), select `checkout-api`, click **Run triage**, then ask *“Where is latency coming from?”*.
5. Run the 3-minute demo below.

---

## Plug in your application (plug-and-play)

Point any OTLP-capable app at the Collector. With automatic instrumentation, this is usually just environment variables:

```yaml
environment:
  OTEL_SERVICE_NAME: my-service
  OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318   # base URL; SDKs append /v1/{traces,metrics,logs}
  OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf
  OTEL_TRACES_EXPORTER: otlp
  OTEL_METRICS_EXPORTER: otlp
  OTEL_LOGS_EXPORTER: otlp
  OTEL_RESOURCE_ATTRIBUTES: deployment.environment.name=local,service.version=1.0.0
networks: [apps]            # attach to the Compose "apps" network
labels:
  otel.logs.exclude: "true" # only if the app already exports logs via OTLP (avoids Alloy duplicates)
```

What happens next, automatically:

- Traces/metrics/logs flow through the Collector to Tempo, Prometheus, and Loki.
- `span_metrics` derives RED for every server/client span; `service_graph` adds the edge to the service map.
- AIOps discovers `my-service` within its next 20s cycle, detects its runtime from available metrics (Python / Node.js / JVM / Go), generates a tailored Service 360 dashboard, and links it in the UI.
- Alloy collects stdout/stderr for containers that do **not** have `otel.logs.exclude=true`, so even uninstrumented services get logs in Loki; `docker_stats` and `host_metrics` cover their CPU/memory/network baseline.

Recipes for Python, Node.js, Java, Go and .NET (plus a drop-in Compose override and pitfalls) are in **[docs/ADD-YOUR-APP.md](docs/ADD-YOUR-APP.md)**; a ready snippet lives at [examples/compose.override.otel.yml](examples/compose.override.otel.yml).

---

## AI layer — what is actually "AI" here?

The sidecar is deliberately **evidence-first**:

1. **Service discovery** — Prometheus series (`traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}`), with a narrow OTel-HTTP fallback only, so container metrics never masquerade as services.
2. **Dashboard generation** — deterministic, code-built Grafana JSON (no LLM-generated JSON that can break a live demo). Runtime-specific panels are selected from detected metrics. If an LLM is configured, it is not needed for dashboards at all.
3. **Incident triage** — collects bounded evidence from Prometheus (error ratio, throughput, p95/p99, failing/slow operations, dependencies, container resources, alerts), Loki (deduplicated error log signatures, redacted samples, trace IDs), and Tempo (failed + slow traces), then:
   - always produces a heuristic RCA with a category, likely cause, confidence, next steps, and copy-ready PromQL/LogQL/TraceQL suggestions;
   - optionally sends the **redacted, size-capped** evidence bundle to an OpenAI-compatible model for a schema-validated narrative refinement. Invalid output, missing citations, timeouts, auth errors, and provider errors fall back to the heuristic result; triage never fails because of the LLM.
4. **Alert-triggered auto-triage** — Alertmanager posts firing alerts to `/api/alerts/webhook`; AIOps triages in the background (cooldown per service), updates the alert card in the console, and posts a Grafana annotation tagged `ai-triage` onto the generated service dashboard.
5. **Grounded Q&A** — `/api/ask` answers questions about a selected service from the same evidence bundle, with citations; offline mode handles latency, failure, and health-summary intents deterministically.

Safety properties: telemetry text and operator questions are treated as untrusted data in the system prompt; secrets/emails/JWTs/cards are scrubbed before LLM egress and before evidence is stored; log/trace evidence sent to the model is bounded; LLM output is validated with strict Pydantic schemas; evidence entries and IDs are always server-owned; nothing is auto-executed; the UI renders telemetry with `textContent` only under a strict CSP. See [docs/AIOPS.md](docs/AIOPS.md).

### Enable an LLM (optional)

```dotenv
# .env — any OpenAI-compatible /chat/completions endpoint
AI_API_KEY=your-key
AI_BASE_URL=https://api.openai.com/v1
AI_MODEL=your-model
```

For a local Ollama instance on the host:

```dotenv
AI_API_KEY=ollama
AI_BASE_URL=http://host.docker.internal:11434/v1
AI_MODEL=granite4.2:3b
```

Without `AI_API_KEY` and `AI_MODEL`, the console shows **AI: Heuristic (offline)** and everything still works.

---

## 3-minute judge demo

**0:00–0:35 — Plug-and-play proof.** Show `docker compose ps` (all healthy), Grafana **OTel Platform Overview**, and the Service 360 service matrix (`checkout-api`, `inventory-api`). Mention: *only OTLP was required; 10 dashboards are provisioned, and per-service 360 dashboards were generated automatically by AIOps, including runtime-specific panels.*

**0:35–1:20 — Fault injection and the 3-click debugging loop.**

```bash
sh scripts/demo-fault.sh 0.5 200 180   # 50% payment failures + 200ms delay for 180s
```

Open **Service 360 → checkout-api**: error ratio and p95 climb; the service graph shows `checkout-api → inventory-api → inventory`; **Error & warning logs** shows `payment failed: gateway timeout ...` with `trace_id` as structured metadata. Click a log line → **View trace** → Tempo waterfall: `POST /api/checkout` → `payment.charge` (red) and `POST /api/reserve` → child `inventory-api` spans → `inventory-api → inventory` database node. In Tempo, **Logs for this span** returns to Loki.

**1:20–2:10 — Alerting → auto-triage → annotation.** After roughly 1–2 minutes, `ServiceHighErrorRate` fires in Alertmanager, posts to AIOps, and the console's **Active alerts** panel shows the alert with the auto-triage result. Open the generated `checkout-api · Service 360` dashboard to see the purple **ai-triage** annotation. Show the evidence list (`E1..En`), likely cause (“Downstream dependency timeout”), and copy-ready queries. Reset with `sh scripts/demo-reset.sh`.

**2:10–3:00 — AIOps on demand + roadmap.** In the AIOps Console run *Generate dashboard*, ask *“Why is checkout failing?”*, then mention the offline heuristic guarantee and optional LLM enrichment. Close with the production story: pinned versions, retention, security defaults, runbook, and CI (`make verify`, `python tests/smoke_test.py --incident`).

> The full incident flow is automated by `python tests/smoke_test.py --incident`.

---

## Dashboard portfolio

All shipped dashboards use only bundled Grafana panel types (no plugin install required), declare units and thresholds, and link to related views.

| Folder | UID | Dashboard | Audience / purpose |
|---|---|---|---|
| Observability Hackathon | `platform-overview` | **OTel Platform Overview** (home) | Fleet health in 5 seconds: KPIs, service matrix with drilldown links, traffic/errors/latency, service graph, synthetic checks, failed alerts, failed traces. |
| Observability Hackathon | `service-360` | **Service 360 — RED, Logs & Traces** | On-call deep dive for any service (`$service`, `$environment`, `$slo_target`): uptime, error ratio, p95, SLO burn, alerts, req/s → RED by operation → dependencies & service graph → Loki logs → Tempo failed/slow traces → container/process resources, with links to runtime dashboards. |
| Observability Hackathon | `collector-health` | **OTel Collector Health** | Accepted vs sent spans/logs/metric points, refusals/drops, exporter queue utilization and size, memory/CPU, service graph edges, backend scrape health. |
| Observability Hackathon | `infrastructure` | **Infrastructure — Docker & Host (USE)** | Host CPU/memory/load/disk/network/free memory, container CPU/memory/limits/network/drops per service, scrape targets. Works for uninstrumented containers. |
| Observability Hackathon | `synthetic-monitoring` | **Synthetic Monitoring — Blackbox Probes** | Probe success, failing checks, durations, HTTP status codes, phase breakdown (DNS/connect/TLS/processing/transfer). |
| Observability Hackathon | `slo-alerts` | **SLO & Alerts — Error Budget and Rule State** | Critical/warning counts, 5m burn rate, availability, error ratio, p95 by service, firing/pending alert table, runbook links. |
| Observability Hackathon | `runtime-python`, `runtime-nodejs`, `runtime-jvm`, `runtime-go` | **Runtime dashboards** | Runtime-specific saturation: Python process/GC, Node.js event loop/V8 heap/GC, JVM heap/GC/threads/CPU, Go goroutines/memory/scheduler. |
| Observability Hackathon | `persona-devops`, `persona-sre`, `persona-pm`, `persona-leadership` | **Persona dashboards** | Role-specific views for DevOps, Platform/SRE, Product Managers, and Engineering Leadership. |
| Observability Hackathon | `agentic-llm` | **Agentic & LLM Observability** | OTel `gen_ai.*` tokens, cost, tool loops, model/tool p95, `AGENT_LOOP`/`PROMPT_INJECTION` logs, and GenAI traces (see [docs/KAGENT-AND-LLM.md](docs/KAGENT-AND-LLM.md)). |
| AI Generated (via API) | `ai-<service>` (e.g. `ai-checkout-api`) | **`<service> · Service 360`** | Auto-generated by AIOps from discovered telemetry; bakes service/environment into queries and appends runtime insights for the detected runtime (Python, Node.js, JVM, Go, or GenAI). |

Quick metric/query/chart lookup: [docs/METRICS-CHEATSHEET.md](docs/METRICS-CHEATSHEET.md) · k6 load test: `make k6` (`scripts/k6-load.js`).

Design notes and the mapping to the webinar checklist are in [docs/DASHBOARDS.md](docs/DASHBOARDS.md). Optional community dashboards can be imported on demand with `python scripts/import_community.py` — see [docs/COMMUNITY_DASHBOARDS.md](docs/COMMUNITY_DASHBOARDS.md).

---

## Alerts

12 Prometheus alert rules (plus 11 recording rules) ship enabled and validated with `promtool`:

- **Symptoms:** `ServiceHighErrorRate` (critical, 2m error ratio > 5% for 45s), `ServiceErrorBudgetFastBurn` (warning, 99% SLO, 2m burn > 6× for 1m), `ServiceHighLatencyP95` (> 1.2s for 2m), `ServiceHighLatencyP99` (> 2.5s for 3m), `NoServiceSpansFlowing`, `SyntheticProbeFailing`.
- **Platform causes:** `ObservabilityBackendDown`, `CollectorMetricsEndpointDown`, `CollectorInternalMetricsDown`, `CollectorExporterQueueNearCapacity`, `CollectorExporterDroppingData`, `CollectorRefusingTelemetry`.

Alertmanager routes everything to the AIOps webhook (grouping, inhibition, repeat intervals). Every alert has `dashboard_url` and `runbook_url` annotations that resolve to [docs/RUNBOOK.md](docs/RUNBOOK.md). Thresholds and windows are intentionally fast for hackathon demos; [docs/SLO.md](docs/SLO.md) explains how to move to production multi-window burn-rate alerts.

---

## Verification and tests

```bash
# 1. Validate all configs with the real pinned images (no running stack needed)
sh scripts/validate-configs.sh
# or: make config-validate

# 2. Static dashboard / variable / layout / YAML checks (stdlib + optional PyYAML)
python tests/validate_static.py

# 3. Unit tests (redaction, heuristics, LLM schema + fallback, dashboard builders)
pip install -r requirements-dev.txt
PYTHONPATH=apps/aiops pytest tests/test_aiops_unit.py -q

# 4. Live smoke test against a running stack (29 checks)
python tests/smoke_test.py

# 5. Full incident flow: fault -> Alertmanager -> AIOps auto-triage -> Grafana annotation
python tests/smoke_test.py --incident
```

CI (`.github/workflows/ci.yml`) runs static checks, config validation, unit tests, and a Docker Compose smoke job. `make verify` runs config validation plus the smoke test locally.

**Verified in this environment (2026-12-17):** 14 Compose services healthy (`loki-init` exits 0), 29/29 smoke checks, 33/33 with `--incident` (fault → Alertmanager → AIOps auto-triage → Grafana annotation), 24 unit tests, OTel Collector 0.167.0 / Prometheus 3.17.0 / Alertmanager 0.35.1 / Loki 3.7.11 / Tempo 3.1.2 / Alloy 1.23.0 config validation, and the Grafana 13.4.0 dashboard/datasource flows.

---

## Repository layout

```text
.
├── docker-compose.yml              # 14 services, networks, named volumes, limits, healthchecks
├── .env.example                    # ports, credentials, LLM + AIOps settings
├── Makefile                        # up/down/verify/smoke/incident/unit/dashboards/fault/reset
├── configs/
│   ├── otel-collector/config.yaml  # OTLP receivers, connectors, persistent queues, exporters
│   ├── prometheus/                 # scrape config, targets/external.yml, rules/10-recording + 20-alerts
│   ├── alertmanager/               # routes to aiops webhook
│   ├── blackbox/                   # HTTP/TCP/ICMP modules
│   ├── loki/loki.yaml              # OTLP ingestion, retention, structured metadata
│   ├── tempo/tempo.yaml            # trace storage only (metrics generator disabled)
│   ├── alloy/config.alloy          # stdout fallback log shipping for uninstrumented containers
│   └── grafana/provisioning/       # datasources (with correlations) + dashboard provider
├── grafana/dashboards/             # 10 generated, committed JSON dashboards
├── apps/
│   ├── checkout-api/               # Python 3.14 FastAPI demo service (OTLP traces/metrics/logs, faults)
│   ├── inventory-api/              # Node 26 Express + PostgreSQL demo service (OTel SDK, runtime metrics)
│   ├── loadgen/                    # stdlib traffic generator
│   └── aiops/                      # FastAPI sidecar: discovery, dashboard generator, triage, ask, UI
├── docs/                           # architecture, runbook, SLO, AIOps, dashboards, production, security
├── examples/                       # copy-paste onboarding override
├── scripts/                        # config validation, demo fault/reset, community dashboard importer
├── tests/                          # validate_static.py, test_aiops_unit.py, smoke_test.py
└── .github/                        # CI workflow + Dependabot configs
```

---

## Production readiness

Shipped defaults are local-first and safe for a laptop: loopback ports, read-only root filesystems, dropped capabilities, `no-new-privileges`, pinned images, memory/CPU/pids limits, bounded retention, healthchecks, and explicit resource budgets.

Before exposing this stack to real users or the internet, follow [docs/PRODUCTION.md](docs/PRODUCTION.md): TLS + SSO/OIDC + reverse proxy, non-default secrets and Grafana service-account token, remove the Docker socket from the Collector/Alloy or front it with a socket proxy, host-root mount for true host metrics, object storage + HA for Loki/Tempo/Prometheus (Mimir/Thanos) or managed Grafana Cloud, external Grafana database, Alertmanager HA + real receivers via `*_file` secrets, network policies, redaction/tail-sampling/cardinality tuning, backups, and upgrade/rollback procedures. The [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/SLO.md](docs/SLO.md) documents explain what changes at each tier.

Security defaults and reporting are in [SECURITY.md](SECURITY.md).

---

## Attribution and licence

- Inspired by the **CloudAdhar × Grafana & Friends Mumbai** workshop ([cloudadhar/grafana-workshop](https://github.com/cloudadhar/grafana-workshop)) and the Grafana webinar **"Getting Started with Grafana Dashboard Design"**. Design guidance was derived from the webinar's transcript and Grafana's official dashboard best-practice docs; the starter code, configs, and dashboards here are original implementations.
- Built on documentation and releases from Grafana Labs, the OpenTelemetry project, and Prometheus. Community dashboards are referenced by ID and imported on demand, never redistributed here — see [NOTICE.md](NOTICE.md) and [docs/COMMUNITY_DASHBOARDS.md](docs/COMMUNITY_DASHBOARDS.md).
- Licence: [MIT](LICENSE).
