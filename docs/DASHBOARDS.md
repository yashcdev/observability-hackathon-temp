# Dashboards

The portfolio is generated from code (`apps/aiops/app/panels.py`, `dashboards.py`, `platform_dashboards.py`, `persona_dashboards.py`) and committed as classic Grafana JSON in `grafana/dashboards/`. This keeps 15 dashboards consistent in units, thresholds, variables and links, and lets AIOps reuse the same builders for generated per-service dashboards.

Regenerate after editing panel definitions:

```bash
cd apps/aiops
python -m app.build_static ../../grafana/dashboards
```

Grafana file provisioning polls every 30 seconds (`configs/grafana/provisioning/dashboards/dashboards.yaml`), overwrites DB changes for provisioned files (`allowUiUpdates: false`), and deletes nothing if a file is removed (`disableDeletion: true`). AI-generated dashboards live in a separate folder (`AI Generated`, UID `ai-generated`) and are managed only through the Grafana API — there is no overlap between the two mechanisms.

## Design principles applied

Derived from the Grafana "Getting Started with Grafana Dashboard Design" webinar transcript, Grafana's dashboard best-practice docs, and the accompanying workshop:

1. **Purpose and audience first.** Each dashboard has a one-line header stating who it is for and the question it answers (on-call, platform/SRE, fleet reviewer). One primary flow per dashboard.
2. **Health first, detail below.** Every dashboard starts with summary panels (stat row) before breakdowns. Platform Overview's top row answers "is the fleet healthy, what's on fire, are synthetic checks passing" in under five seconds; Service 360's top row answers "is this service healthy and how fast is it burning the SLO".
3. **Mix panel types deliberately.** Stats for current state, time series for trends/comparisons, tables for inventories/alerts/trace lists, logs for line-level context, text for orientation and links. No walls of identical full-width graphs; no decorative panels.
4. **Units and thresholds are explicit.** Latency in seconds (converted from the connector's milliseconds), rates in `req/s`, error ratio as `percentunit` 0–1, availability in percent, memory in bytes. Thresholds align with alert rules (error ratio 1% warning / 5% critical; p95 0.8s / 1.2s; SLO burn 1× / 6×; queue 50% / 80%). No unreviewed default "80 = red".
5. **Honest axes and legends.** Latency/time axes start at zero. Tables/top-N legends are used for multi-series panels (`topk` limits breakout cardinality). Single-series panels hide the legend and name the measure in the title.
6. **Variables, not copies.** `Service 360` is one dashboard for every service (`$service`, `$environment`, `$slo_target`). `Runtime` dashboards reuse `service`/`environment`. Platform and synthetic dashboards use environment/service filters.
7. **Cross-signal drilldowns.**
   - Platform Overview service table → Service 360 with the selected service and time range.
   - Service 360 error logs → click a line → **View trace** (Loki derived field on the `trace_id` structured-metadata label).
   - Tempo trace/span → **Logs for this span** (`tracesToLogsV2`, service + trace ID filter, ±2s shift).
   - Prometheus histograms have exemplars enabled (`enable_open_metrics: true` + `--enable-feature=exemplar-storage`); p95 series can jump to Tempo via `exemplarTraceIdDestinations`.
   - Service red metrics ↔ `runtime-*` dashboards ↔ Infrastructure ↔ Synthetic Monitoring via header/quick links.
8. **Annotations.** Every dashboard enables built-in annotations (AIOps `ai-triage` annotations appear on the generated service dashboard timeline) and a Prometheus annotation query for `ALERTS{alertstate="firing"}` (red markers on time series).
9. **Status is never color-only.** Probe results and alert tables show text values (`UP`/`DOWN`, alert name, severity, state) alongside color; thresholds include numeric labels/units.
10. **Performance on a laptop.** Bounded rows, `topk` on high-cardinality breakouts, 30s refresh, histogram quantiles computed over `$__rate_interval` or 5m windows. Rows with deep diagnostics are below the fold rather than hidden behind tabs.

## Dashboard catalog

### Platform Overview (`platform-overview`, home)

- **Audience:** on-call engineers, incident commander, demo reviewer.
- **Top row:** Services reporting spans, Requests/s, Error rate, p95, Alerts (critical firing), Synthetic checks passing.
- **Service health matrix** (table): service, request rate, error ratio, p95; click a service cell to open Service 360 with time range preserved.
- **Firing alerts** (table): alert, severity, service.
- **Traffic/errors/latency by service** (top 8): rate, error ratio, p95.
- **Dependencies & checks:** service graph edge rate, latest synthetic check table (UP/DOWN mappings), recent failed traces across all services (Tempo TraceQL `{ status = error }`).

### Service 360 — RED, Logs & Traces (`service-360`, template)

- **Audience:** service owner / on-call. Variables: `service` (from span metrics), `environment` (default All), `slo_target` (99 / 99.5 / 99.9; default 99).
- **Header:** service/env context plus links to Platform Overview, runtime dashboards, AIOps Console, SLO & Alerts.
- **Top row:** Uptime (1h availability), Error ratio, p95, SLO burn (1h error ratio ÷ SLO error budget), Alerts, Req/s.
- **RED by operation:** request rate top 10 by `span_name`; p50/p95/p99 latency with dashed thresholds and exemplars; error rate by operation; slowest operations by p95 (top 8).
- **Dependencies & service graph:** outbound dependency calls (`span_name` + `server_address`, includes DB spans); dependency p95; service graph edge request rate; service graph edge p95 latency.
- **Logs (Loki):** error-like vs all logs per minute (LogQL metric queries); error log panel with trace link. Clicking a log line opens details with structured metadata and **View trace** → Tempo.
- **Traces (Tempo):** failed traces table and slow traces (>1s) table via TraceQL.
- **Resources:** container CPU and memory (docker_stats, mapped by `service_name`); process CPU (cores) and process memory (Python `process_memory_usage_bytes` / Node `process_memory_usage`).
- **Generated variant (`ai-<service>`):** same panels with `service_name` and environment baked in, plus runtime insights below Resources.

### Collector Health (`collector-health`)

- **Top row:** Metrics endpoint `:8889` (UP/DOWN), Internal `:8888` (UP/DOWN), Uptime, Memory RSS, Queue peak (max queue utilization), Graph edges.
- **Throughput:** spans/s accepted vs sent; log records/s accepted vs sent; metric points/s accepted vs sent; refused/failed/dropped telemetry (receiver refused, exporter send failed, exporter enqueue failed; no lines = no failures in range).
- **Queues:** utilization per exporter + data type; queue size (items).
- **Resources & graph:** Collector CPU; RSS vs Go heap/sys memory; service graph tracked and expired edges/s; backend scrape health table (UP/DOWN per job).

### Infrastructure — Docker & Host (USE) (`infrastructure`)

- **Top row:** Host CPU, Host memory, Load 1m, Containers monitored, Observability targets up, Free memory.
- **Containers (docker_stats):** CPU by service (top 10); memory by service; memory % of limit; network rx/tx; block I/O read/write; network drops.
- **Host (host_metrics):** CPU utilization; CPU time by state normalized by logical CPU count; memory by state; disk throughput top 8; network throughput; network errors & drops; scrape target table.
- Host series are filtered with `service_name=""` so per-process `system.*` metrics emitted by app instrumentation do not double count. Host metrics describe the Docker Linux VM unless `/hostfs` is mounted.

### Synthetic Monitoring (`synthetic-monitoring`)

- **Audience:** on-call/SRE; variable `service` (default All).
- **Top row:** Checks passing now, Failing checks, Checks configured, Slowest probe duration.
- **Status table:** service, target, UP/DOWN result; Service links to Service 360.
- **Trends:** probe success over time; probe duration; HTTP status code; HTTP phase breakdown stacked (resolve/connect/tls/processing/transfer) without a crowded legend.

### SLO & Alerts (`slo-alerts`)

- **Top row:** Critical alerts firing, Warning alerts firing, Services over 1× burn, Worst 5m burn rate.
- **Recording rules:** burn rate by service (5m, 99% SLO), availability from 5m error ratio (axis 90–100%), error ratio by service, p95 by service.
- **Active alerts table** (firing + pending): alert, severity, service with link to Service 360.
- **Runbook quick links** for the main alert families.

### Runtime dashboards

| UID | Variable query | Panels |
|---|---|---|
| `runtime-python` | `label_values(process_memory_usage_bytes, service_name)` | process memory, threads, open FDs, CPU cores; CPU time by mode; process CPU utilization; RSS; CPython GC collections/s by generation; HTTP server p95 by route (stable semconv); HTTP request rate by status code |
| `runtime-nodejs` | `label_values(nodejs_eventloop_delay_p99_seconds, service_name)` | event-loop delay p99, utilization, V8 heap used, process RSS; delay p50/p90/p99; utilization; heap by space (stacked); GC pause p95 + GC s/s; process CPU; HTTP server p95 by route |
| `runtime-jvm` | `label_values(jvm_memory_used_bytes, service_name)` | heap, CPU recent utilization, threads, GC p95; heap by pool; GC p95 by collector; GC s/s; threads by state |
| `runtime-go` | `label_values(go_goroutine_count, service_name)` | goroutines, heap, memory limit, GC cycles/s; memory by type; goroutines; scheduler delay p95; opt-in GC pause p95 |

### Persona & Agentic dashboards

| UID | Audience | Focus |
|---|---|---|
| `persona-devops` | DevOps Engineers | Host/container USE, OTel Collector queues, synthetic probes, Loki error logs, Tempo failed traces, firing alerts |
| `persona-sre` | Platform Engineers / SREs | Availability, error ratio, SLO burn, p95/p99, dependency failures, service graph, LLM/tool latency, 429s |
| `persona-pm` | Product Managers | User RPS, checkout/task completion %, orders/1h, user-facing latency, synthetic uptime, AI adoption & errors |
| `persona-leadership` | Engineering Managers / Leadership | Fleet availability, services breaching SLO, critical alerts, LLM tokens/min & est. spend/hr, service SLA matrix |
| `agentic-llm` | AI / Kagent Operators | OTel `gen_ai.*` tokens, cost, tool/LLM calls per run (loop detector), model/tool latency, `AGENT_LOOP`/`PROMPT_INJECTION` logs, TraceQL |

Runtime dashboards are intentionally empty for services of other runtimes; the variable query is shown in the header so users can adapt it if their instrumentation emits different metric names. AIOps adds a runtime pack only when the corresponding metric prefixes are present in a service's profile.

## Thresholds and alert alignment

| Signal | Panel thresholds | Alert rule |
|---|---|---|
| Error ratio | green < 1%, orange ≥ 1%, red ≥ 5% | `ServiceHighErrorRate` > 5% (2m window, for 45s); `ServiceErrorBudgetFastBurn` > 6× burn (ratio > 6%) for 1m |
| p95 latency | green < 0.8s, orange ≥ 0.8s, red ≥ 1.2s | `ServiceHighLatencyP95` > 1.2s for 2m |
| p99 latency | — | `ServiceHighLatencyP99` > 2.5s for 3m |
| SLO burn | green < 1×, orange ≥ 1×, red ≥ 6× | `ServiceErrorBudgetFastBurn` > 6× for 1m |
| Uptime | red < 99%, orange 99–99.5%, green ≥ 99.5% | informational against the 99% SLO |
| Collector queue | green < 50%, orange ≥ 50%, red ≥ 80% | `CollectorExporterQueueNearCapacity` > 80% for 2m |
| Container CPU | green < 70%, orange ≥ 70%, red ≥ 90% | diagnostic only |
| Container memory | green < 70%, orange ≥ 70%, red ≥ 90% (percent of limit) | diagnostic only |
| Node event-loop delay p99 | green < 50ms, orange ≥ 50ms, red ≥ 200ms | diagnostic only |

## Customising and adding dashboards

- **Static/template changes:** edit the builder functions, run the `build_static` command above, then run `python tests/validate_static.py` (layout overlap, unique IDs/UIDs, undefined variables, datasource UIDs, panel types) and reload Grafana (file provisioning polls within 30s).
- **Direct JSON edits:** valid for quick experiments, but the next regeneration overwrites them. Commit builder changes instead.
- **Variables:** query variables use Prometheus `label_values(...)`. Custom variables (`slo_target`) are comma-separated values. Avoid `All` on high-cardinality labels; use `topk` in queries.
- **Dashboards are read-only in the UI** because they are provisioned with `allowUiUpdates: false`. Use **Share → Export** and save a copy under a new UID if you need scratch space; permanent dashboards should be code changes.
- **Generated dashboards** are editable in the UI but AIOps will overwrite them when a service's profile signature changes (new runtime metric detected, logs start arriving, etc.). Put durable customisations in `service-360`/builders or save a copy under a new UID.

## Source of design guidance

- Grafana webinar **"Getting Started with Grafana Dashboard Design"** (2026) — transcript (Vimeo auto-captions, 64m34s, 9 chapters) informed hierarchy, attention budget, variables/data links, annotations, RED/USE/Golden Signals, and the acceptance protocol (5-second test, blur test, unit/legend/threshold/accessibility audits, incident walkthrough).
- Grafana docs: Dashboard best practices, Build dashboards, Panels and visualizations, Variables, Data links, Provisioning, Tempo/Loki datasource configuration.
- OpenTelemetry semantic conventions for HTTP, RPC, DB, runtime and resource metrics; OTel Collector Contrib 0.167 connector READMEs.
- Upstream dashboards were consulted for metric-name expectations and layout ideas; no third-party dashboard JSON is redistributed. See [COMMUNITY_DASHBOARDS.md](COMMUNITY_DASHBOARDS.md) and [NOTICE.md](../NOTICE.md).
