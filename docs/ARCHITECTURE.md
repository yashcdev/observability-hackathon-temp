# Architecture

## Goals

1. **Plug-and-play for any application.** One OTLP endpoint, one identity model, one set of universal dashboards. Adding a service should not require editing dashboards, alert rules, or Collector pipelines.
2. **Demoable on an 8 GB laptop.** Single-node Docker Compose, bounded memory, fast feedback, deterministic AIOps offline.
3. **Credible path to production.** Configs are valid against pinned upstream images, failure modes are documented, and the move to HA/object storage is a documented evolution rather than a rewrite.

## Runtime topology

```text
                       ┌──────────────────────── apps network ────────────────────────┐
  loadgen ──HTTP──▶ checkout-api (Python 3.14) ──HTTP+traceparent──▶ inventory-api (Node 26) ──SQL──▶ postgres:18
                       │                    │                                  │
                       │ OTLP/HTTP :4318    │ OTLP/HTTP :4318                  │
                       ▼                    ▼                                  ▼
                 ┌──────────────────────────── otel-collector:4317/4318 ───────────────────────────┐
                 │ memory_limiter                                                                   │
                 │  traces  ──▶ span_metrics ──┐                                                   │
                 │          ──▶ service_graph ─┼──▶ prometheus exporter :8889 ◀── Prometheus      │
                 │          ──▶ otlp_http/tempo┼──▶ Tempo 3.1.2 (traces only)                     │
                 │  metrics ──▶ otlp           ├──▶ :8889 (scraped)                              │
                 │  logs    ──▶ otlp_http/loki ┴──▶ Loki 3.7.11 /otlp/v1/logs                     │
                 │  host_metrics + docker_stats ─▶ :8889                                           │
                 └───────────────────────────────────────────────────────────────────────────────────┘
  uninstrumented containers ──stdout──▶ Alloy (discovery.docker) ──OTLP──▶ collector ──▶ Loki
  Blackbox Exporter ◀── scrape ── Prometheus ──▶ alert rules ──▶ Alertmanager ──webhook──▶ AIOps
  Grafana 13.4 (file-provisioned datasources + static dashboards; API-generated per-service dashboards)
```

### Components and responsibilities

| Component | Version | Role | Why this choice |
|---|---|---|---|
| **OTel Collector Contrib** | `0.167.0` | Single OTLP gateway; `span_metrics` + `service_graph` connectors; `host_metrics` + `docker_stats`; Prometheus exporter `:8889` | Language-agnostic RED + service graph; one place for memory limits, batching, persistent queues, cardinality controls. Contrib is required because core lacks connectors, `health_check`, `file_storage`, and the Prometheus exporter. |
| **Prometheus** | `v3.17.0` | Metrics TSDB, recording/alerting rules | Pull-based, simple, `promtool`-validated rules, `exemplar-storage` enabled for metric→trace jumps. |
| **Alertmanager** | `v0.35.1` | Grouping, inhibition, routing to AIOps webhook | Keeps alert evaluation independent of Grafana's SQLite database; production-ready receiver patterns (`*_file` secrets, HA clustering). |
| **Loki** | `3.7.11` | Log storage with native OTLP ingestion | Indexes only `service.name`, `service.namespace`, `deployment.environment.name`; stores `trace_id`, `span_id`, `severity_text` as structured metadata. Runs as UID 10001 after the one-shot `loki-init` volume fix. |
| **Tempo** | `3.1.2` | Trace storage only | Collector generates RED/service graph; Tempo's `metrics_generator` is explicitly disabled to avoid duplicate series. Tempo 3.x config uses `backend_worker.compaction.block_retention` (no legacy top-level `compactor`). |
| **Grafana** | `13.4.0` | Dashboards, Explore, datasource correlation | Static dashboards via files; dynamic per-service dashboards via legacy `/api/dashboards/db` (`overwrite: true`), verified on 13.4.0. No external plugins. |
| **Grafana Alloy** | `v1.23.0` | Fallback stdout/stderr collection for containers that do not emit OTLP | Tails containers without the `otel.logs.exclude=true` label and forwards to the Collector's OTLP receiver, mapping Compose service label → `service.name`. |
| **Blackbox Exporter** | `v0.30.0` | HTTP/TCP/ICMP synthetic probes | Probes platform and app health endpoints; external targets are `file_sd` hot-reloaded. |
| **AIOps sidecar** | in-repo | Discovery, dashboard generation, triage, Q&A, alert auto-triage, annotations, UI | Deterministic core + optional LLM last mile; no paid key required to boot. |
| **Demo apps** | Python 3.14.11 / Node 26.15.0 | `checkout-api` → `inventory-api` → PostgreSQL 18.7 | Polyglot proof, correlated logs, DB spans + virtual database node, fault injection. |

## Data flow details

### 1. Signal ingestion and resource identity

Applications export OTLP/HTTP (`http/protobuf`) to `http://otel-collector:4318` using the standard `OTEL_*` variables. Required resource attributes:

| Attribute | Example | Use |
|---|---|---|
| `service.name` | `checkout-api` | Prometheus `service_name`, Loki index label, Tempo resource, AIOps discovery |
| `deployment.environment.name` | `local` | `deployment_environment_name` label; dashboard `$environment` variable |
| `service.namespace` | `observability-hackathon` | Loki index label, metadata |
| `service.version` | `1.0.0` | Change correlation in dashboards |
| `telemetry.sdk.language` | `python`, `nodejs` | Runtime hints in metric labels |

The Collector's `prometheus` exporter uses `resource_constant_labels.included` (the 0.167 replacement for deprecated `resource_to_telemetry_conversion`) to copy `service.name`, `service.namespace`, `service.version`, `deployment.environment.name`, `telemetry.sdk.language`, and `host.name` onto exported metrics. Source `.` becomes `_`.

### 2. Traces → Red metrics → Service graph

The traces pipeline sends the same spans to three exporters:

1. `otlp_http/tempo` — storage + TraceQL search.
2. `span_metrics` connector — aggregates spans into `traces.span.metrics.calls` and `traces.span.metrics.duration` (milliseconds), translated by Prometheus to:
   - `traces_span_metrics_calls_total{service_name, span_name, span_kind, status_code, http_request_method, http_route, http_response_status_code, rpc_method, rpc_grpc_status_code, db_system, db_operation_name, server_address, deployment_environment_name, ...}`
   - `traces_span_metrics_duration_milliseconds_{bucket,sum,count}`
   - Dimensions are an explicit allowlist (`collector.instance.id` excluded, `aggregation_cardinality_limit: 5000`, `metrics_flush_interval: 15s`, `metrics_expiration: 5m`, `series_expiration: 5m`) to bound active series.
3. `service_graph` connector — pairs client and server spans within a 2s store TTL and emits:
   - `traces_service_graph_request_total{client, server, connection_type}`
   - `traces_service_graph_request_failed_total`
   - `traces_service_graph_request_{server,client}_seconds_{bucket,sum,count}`
   - Virtual nodes are derived from `peer.service`, `db.name`, `db.system`, `messaging.system`; the demo's PostgreSQL calls produce an `inventory → inventory` database node.

**Why Collector connectors instead of Tempo's metrics_generator?**
- The Collector is the single ingest choke point, so dimensions and metric names are controlled in one place before Prometheus.
- It avoids enabling remote-write on Prometheus and Tempo's generator ring/WAL config.
- It remains correct if tail sampling is added later, provided connectors sit before sampling (see `docs/PRODUCTION.md`).
- Tempo stays a smaller, simpler trace store. Running both generators would double series and compute; this repo runs exactly one.

**Duration unit:** the connector emits milliseconds (`histogram.unit: ms`). Dashboard and rule PromQL divide by 1000 to display seconds. Changing to `unit: s` requires updating `traces_span_metrics_duration_milliseconds_*` references in rules, dashboards, and AIOps `METRIC_*` settings.

### 3. Application metrics

OTLP app metrics (auto-instrumented HTTP `http_server_request_duration_seconds_*`, runtime `process_*`/`nodejs_*`/`v8js_*`/`cpython_*`, custom `checkout_orders_total`, `inventory_reservations_total`) travel through the metrics pipeline to the same Prometheus exporter. The `transform/container_defaults` processor copies Compose labels from `docker_stats` into `service.name` only when missing, so container metrics align with app telemetry by `service_name`.

Pipelines are split (`metrics/apps`, `metrics/span_metrics`, `metrics/service_graph`) so connector-derived metrics never pass through OTLP or the `transform` processor.

### 4. Logs and correlation

OTLP logs go to `otlp_http/loki` → `http://loki:3100/otlp` (`/v1/logs` appended). Loki config `limits_config.otlp_config`:

- index labels: `service.name`, `service.namespace`, `deployment.environment.name`
- structured metadata: `k8s.pod.name`, `service.instance.id`
- Loki automatically stores OTLP `trace_id`, `span_id`, and `severity_text` as structured metadata.

Correlation is configured in both directions:

- **Loki → Tempo:** `derivedFields` with `matcherType: label`, `matcherRegex: "^trace_id$"`, `datasourceUid: tempo`, `url: "$${__value.raw}"`. Clicking a log line in Service 360 reveals the **View trace** link.
- **Tempo → Loki:** `tracesToLogsV2` maps span `service.name` → Loki `service_name`, `filterByTraceID: true`, ±2s time shift.

Logs from uninstrumented containers are collected by Alloy (`loki.source.docker` → `otelcol.receiver.loki` → transform to semconv resource attributes → Collector → Loki). Containers that already emit OTLP logs carry `otel.logs.exclude=true` to prevent duplicates. Alloy's discovery uses `discovery.relabel` output (not raw targets) so excluded containers are never tailed.

### 5. Collector reliability

- `memory_limiter` is first in every ingest pipeline (hard limit 320 MiB + 80 MiB spike against a 512 MiB container; `GOMEMLIMIT=400MiB`).
- **Batch processor is not used.** In Collector 0.167 `batch` is deprecated; batching is configured on the exporter's `sending_queue.batch` (`min_size`/`max_size`/`flush_timeout`).
- Tempo and Loki exporters have retry with backoff and a persistent queue (`file_storage/otel`, 50,000 items, on the `otelcol-queue` named volume). A short backend outage or Collector restart does not lose queued telemetry; persistent queue replay is bounded by disk.
- No collector in-container healthcheck exists because the image is `FROM scratch`. Readiness is checked externally by Blackbox `/healthz` and Prometheus scrapes of `:8888`/`:8889`; alerts cover target down, queue pressure, refusals, and drops.

### 6. Discovery and AIOps

AIOps queries Prometheus series for `traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}` every 20s to find `(service_name, deployment_environment_name)` pairs. It deliberately does **not** fall back to `label_values(service_name)`, because `docker_stats` and `host_metrics` label infrastructure containers with `service_name` too; an early prototype generated dashboards for Grafana/Prometheus themselves from that fallback. The only fallback is a narrow query on `http_server_request_duration_seconds_count` for apps whose OTel metrics arrive before their first span metrics flush.

For each service it builds a metric profile from Prometheus series, detects the runtime (`jvm_`, `nodejs_`/`v8js_`, `cpython_`, `go_`), and upserts a dashboard only when the profile signature changes. Stale dashboards in the `ai-generated` folder are pruned when the service is no longer discovered (never when the discovery result is empty).

AIOps calls Grafana's legacy but fully supported `/api/folders` and `/api/dashboards/db` endpoints. On Grafana 13.4 these still work and are unchanged from 12.4; the `/apis` App Platform endpoints are an optional future migration (`docs/PRODUCTION.md`). Static dashboards are file-provisioned only; generated dashboards are API-managed only, so the two never overwrite each other.

### 7. AIOps triage flow

```text
request/alert ─▶ collect_evidence (Prometheus + Loki + Tempo concurrently, each isolated)
                    │  PromQL instant aggregates, top failing/slow spans, dependencies, alerts, container CPU/mem
                    │  LogQL error-like lines → redact → normalize signatures → sample trace_ids
                    │  TraceQL error traces + slow traces (>1s), prioritize traces also seen in logs
                    ▼
               evidence[] (server-owned, E1..En) + bundle (structured numbers)
                    │
                    ├─▶ heuristic RCA (always): keyword rules + failing/slow spans → category, cause, confidence, next steps, queries
                    │
                    └─▶ optional LLM (if AI_API_KEY + AI_MODEL): redacted/trimmed bundle + evidence summaries → strict JSON schema
                              │ valid + cites ≥1 real evidence ID → merge narrative, mode="llm"
                              └ invalid/timeout/auth/rate-limit/LLM error → heuristic result, mode="heuristic", degraded=true, warning code
```

The evidence bundle and heuristics are described further in [AIOPS.md](AIOPS.md).

## Networks, ports, and exposure

| Network | Members | Notes |
|---|---|---|
| `o11y-apps` | apps, loadgen, postgres client, collector, alloy, blackbox | App data path. |
| `o11y-observability` | collector, prometheus, alertmanager, blackbox, loki, tempo, grafana, aiops, alloy | Observability control plane. |
| `o11y-data` (`internal: true`) | postgres, inventory-api | No external route. |

All published host ports bind `127.0.0.1` by default (`BIND_IP`). Internal services (Loki, Tempo, Collector, Blackbox, Postgres) are reachable to Prometheus/Grafana via Docker DNS; Loki/Tempo/Collector ports are also published to loopback for operator convenience and curl-based smoke tests — set `BIND_IP` intentionally and firewall them in shared environments.

## Resource budget (local defaults)

Container limits sum to roughly 4.4 GiB. Typical idle usage: Grafana ~300–400 MiB, Collector ~150–250 MiB, Tempo ~180–220 MiB, Loki ~100–150 MiB, Prometheus ~70–150 MiB, both apps ~100 MiB combined, AIOps ~60–90 MiB.

| Service | `mem_limit` | CPU |
|---|---:|---:|
| Grafana | 768 MiB | 1.0 |
| Prometheus | 768 MiB | 1.0 |
| Collector | 512 MiB | 1.0 |
| Loki / Tempo | 512 MiB each | 1.0 each |
| AIOps / apps | 256 MiB each | 0.75 each |
| Alloy | 256 MiB | 0.5 |
| Postgres | 256 MiB | 0.75 |
| Alertmanager | 128 MiB | 0.5 |
| Blackbox | 64 MiB | 0.25 |
| Loadgen | 64 MiB | 0.25 |

## What is intentionally not included

- HA/replicated Prometheus, Loki, Tempo, Alertmanager or Grafana database.
- Authentication/authorization in Loki, Tempo, Prometheus, or the Collector OTLP endpoint (single-trust Docker network, loopback-only host exposure). Grafana login is the only user-facing auth.
- Kubernetes manifests/Helm charts — guidance for the move is in `docs/PRODUCTION.md`.
- Bundled third-party dashboard JSON. Optional community imports fetch at runtime, respecting upstream licenses.
- Continuous profiling (Pyroscope) and eBPF instrumentation (OBI/Alloy eBPF) — optional extensions described in `docs/ADD-YOUR-APP.md` and `docs/PRODUCTION.md`.
