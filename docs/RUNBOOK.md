# Runbook — Observability Hackathon Stack

Audience: on-call engineer, SRE, or incident commander operating this stack.
Every paging/warning alert in `configs/prometheus/rules/20-alerts.yml` has a section
below whose heading matches the anchor used in the alert's `runbook_url` annotation.

## Incident flow at a glance

1. **Alert fires** in Alertmanager (grouped, deduplicated, inhibited).
2. **AIOps Console** receives the webhook (`POST /api/alerts/webhook`) and runs
   automatic evidence collection + triage (heuristic; LLM enrichment if configured).
3. A **Grafana annotation** tagged `ai-triage` is posted on the service's generated dashboard.
4. **Metrics** say *something* is wrong → **Logs** say *what* → **Traces** say *where*.
   Use Service 360: top row (Uptime, Error ratio, p95, SLO burn, Alerts, Req/s) →
   RED by operation → dependencies & service graph → error logs → failed/slow traces.

### Useful commands

```bash
# Run triage on demand (heuristic offline or LLM if AI_API_KEY + AI_MODEL are set)
curl -s -X POST http://localhost:8088/api/triage \
  -H 'Content-Type: application/json' \
  -d '{"service":"checkout-api","environment":"local","window_minutes":30}'

# Inject / reset a demo incident on checkout-api
sh scripts/demo-fault.sh 0.5 200 120
sh scripts/demo-reset.sh

# Inspect logs / state
docker compose ps -a
docker compose logs --tail=100 otel-collector
docker compose logs --tail=100 aiops
curl -s http://localhost:9090/api/v1/targets | jq '.data.activeTargets[] | {job: .labels.job, health}'
curl -s http://localhost:9093/api/v2/alerts | jq '.[] | {alert: .labels.alertname, service: .labels.service_name, state: .status.state}'
curl -s http://localhost:8088/api/triage/history | jq '.history[0]'
```

> Local URLs assume default ports from `.env.example`. If you changed `GRAFANA_PORT`,
> `PROMETHEUS_PORT`, etc., substitute your values (validated in this repo at the defaults).

---

## ServiceHighErrorRate

**Severity:** critical · **Rule:** 2-minute server-span error ratio > 5% for 45s, with > 0.05 req/s traffic.

**Meaning:** At least 5% of server spans for `service_name` ended with
`status_code=STATUS_CODE_ERROR` over a 2-minute rate window. `keep_firing_for: 1m`
bridges brief lulls.

**First checks (≤ 2 minutes):**

1. Open **Service 360** with the alert's service selected (`?var-service=<name>`). Is the
   top-row error ratio sustained or already falling?
2. In **AIOps Console** (`http://localhost:8088`), select the service and read the
   auto-triage card / Active alerts panel (likely cause, cited evidence, next steps).
3. Open the **Alert** table on **SLO & Alerts** to see whether `ServiceHighLatencyP95` or
   `ServiceErrorBudgetFastBurn` is also firing.

**Diagnose:**

- **Which operation?** Service 360 → *Error rate by operation*. For the demo, a
  `payment_error_rate` fault shows `POST /api/checkout` failing; a database fault shows
  `POST /api/reserve` on `inventory-api`.
- **Which log signature?** Service 360 → *Error & warning logs* (or AIOps evidence E5/E6).
  Click a log line → **View trace** (Loki derived field on structured metadata `trace_id`)
  to open the exact Tempo trace.
- **Which span failed first?** In Tempo, expand the trace waterfall. Failed child spans
  (`payment.charge`, client `POST` to `inventory-api`, `pg.query:*`) carry status ERROR and
  exception events. Then use **Logs for this span** / `tracesToLogsV2` to return to Loki.
- **Dependency or own code?** Compare *Error rate by operation* (server spans) with
  *Failing outbound dependencies* (client spans) and the service graph. If a client span to a
  dependency fails at the same rate, triage the dependency first.
- **Recent change or capacity?** Check *Container CPU/memory*, *Process memory/GC*, and
  Grafana annotations (deploy/change tags). The stack ships without a deployment-event
  emitter; add annotations via the Grafana API or your CI pipeline.

**Mitigate (examples, choose per cause):**

- Downstream timeout / dependency failure: confirm dependency health, back off or retry
  with jitter, roll back the recent change, or shift traffic away if the dependency is degraded.
- Demo fault injection: `sh scripts/demo-reset.sh` (or wait for `duration_seconds` to expire).
- Database deadlock / pool exhaustion: inspect locks and connection pool metrics, kill
  blocking transactions if safe, cap concurrency.
- Memory / GC pressure: inspect the Python/Node/JVM runtime dashboard for the service, raise
  limits only as a stopgap, and capture a heap/profile if available.

**Verify resolution:** error ratio < 1% for at least 2 evaluation windows, `ALERTS{alertstate="firing"}`
no longer includes `ServiceHighErrorRate`, Alertmanager shows resolved, and the AIOps alert
list moves the alert out of *Active*.

**Escalate:** service owner if the failing operation is in application code; platform/DBA
if a shared dependency or datastore is the common cause.

---

## ServiceErrorBudgetFastBurn

**Severity:** warning · **SLO:** 99% availability (1% error budget) · **Rule:** 2-minute burn > 6× for 1m.

**Meaning:** Error ratio is above 6% (six times the 1% budget). Sustained at this rate a
30-day budget would be exhausted in under ~5 days; it is an early warning before or alongside
`ServiceHighErrorRate`.

**First checks:** Open **SLO & Alerts** → *Error-budget burn rate* and *Availability*;
run AIOps triage for the service; check whether `ServiceHighErrorRate` is also firing.

**Diagnose / Mitigate:** Follow the `ServiceHighErrorRate` procedure. Confirm the error
ratio is sustained rather than a low-traffic artifact (look at request rate and absolute
error counts on Service 360). See `docs/SLO.md` for production multi-window burn-rate tiers.

**Verify:** burn rate returns below 1× on **SLO & Alerts**.

---

## ServiceHighLatencyP95

**Severity:** warning · **Rule:** 5-minute p95 server-span latency > 1.2s for 2m with > 0.05 req/s.

**Meaning:** Slow requests affect at least 5% of traffic. Note that `/api/slow` in the demo
is intentionally slow (0.55–1.15s); the latency alert threshold is tuned above that baseline.

**First checks:**

1. **Service 360** → *Latency percentiles* and *Slowest operations* by p95. Compare p50/p95/p99
   and request rate. Did traffic surge, or did latency rise at constant load?
2. *Outbound dependency latency p95* and *Service graph — edge p95*: is a downstream hop
   responsible?
3. Open slow traces (>1s) in Tempo; check child span durations and gaps.
4. Open the runtime dashboard for the service (Python / Node.js / JVM / Go): process CPU,
   event-loop delay, GC pauses, heap, threads.

**Mitigate:** scale or throttle the saturated component; fix slow dependency/database
queries; tune timeouts/retries to avoid retry amplification; roll back a recent perf change.

**Verify:** p95 < 1.2s for 5 minutes and the alert resolves.

---

## ServiceHighLatencyP99

**Severity:** warning · **Rule:** 5-minute p99 > 2.5s for 3m with > 0.05 req/s.

**Meaning:** Tail latency is severe for the slowest 1% of requests, even if p95 looks acceptable.

**First checks:** On **Service 360**, open *Slow traces (> 1s)*; look for bimodal latency
(a subset of routes or instances). Compare dependency p95/p99, container CPU throttling,
and runtime pauses (GC / event loop). Check whether `/api/slow` traffic share increased.

**Mitigate:** the same as `ServiceHighLatencyP95`; prioritize the slowest operation shown in
*Slowest operations — p95 latency*.

**Verify:** p99 returns below 2.5s and alert resolves.

---

## NoServiceSpansFlowing

**Severity:** critical · **Rule:** `absent(service:span_calls:rate5m)` or total server-span rate == 0 for 3m.

**Meaning:** No service is exporting server spans to the Collector/Prometheus. Either the
demo load has stopped, applications cannot reach the Collector, the Collector cannot export
to Prometheus, or Prometheus cannot scrape `otel-collector-metrics:8889`.

**First checks:**

1. Demo workload: `docker compose ps loadgen` and `docker compose logs --tail=50 loadgen`.
   Hit `http://localhost:8089/api/products` manually.
2. **Collector Health** dashboard: are *Metrics :8889* and *Internal :8888* UP? Check
   accepted vs sent spans, refused/dropped telemetry, exporter queues.
3. `docker compose logs --tail=100 otel-collector` for DNS/TLS/parse errors.
4. Prometheus `up{job="otel-collector-metrics"}` and targets page.
5. If using only your own app: does it actually send OTLP traces to `otel-collector:4318`
   and share the `apps` Docker network? See `docs/ADD-YOUR-APP.md`.

**Mitigate:** restore the Collector/Prometheus/loadgen container; fix app OTLP endpoint or
network; free disk/memory if the Collector is refusing data.

**Verify:** spans flow, `service:span_calls:rate5m` has series, dashboard panels populate.

---

## ObservabilityBackendDown

**Severity:** critical · **Rule:** `up{job=~"loki|tempo|alertmanager|blackbox"} == 0` for 1m.

**Meaning:** Prometheus cannot scrape one of the observability backends.

**First checks:** `docker compose ps -a`; `docker compose logs --tail=100 <service>`;
inspect **Collector Health → Observability backends — scrape health**; confirm the
container is on the `observability` network and the port is listening.

**Mitigate:** restart the unhealthy backend (`docker compose restart <service>`); check
disk/memory limits and named-volume permissions; if a volume was corrupted in dev, recreate
it with `docker compose down -v` (data loss).

**Verify:** target state returns UP for 2+ minutes and no new errors in backend logs.

---

## CollectorMetricsEndpointDown

**Severity:** critical · **Rule:** `up{job="otel-collector-metrics"} == 0` for 1m.

**Meaning:** Prometheus cannot scrape the Collector Prometheus exporter on `otel-collector:8889`.
App OTLP metrics, span metrics, service graph, host and container metrics are unavailable
while this persists.

**First checks:** `docker compose ps otel-collector`; `docker compose logs --tail=150 otel-collector`
(look for memory_limiter refusals, port bind errors, config errors, OOM kill); port `8889`
published on loopback (`127.0.0.1:8889/metrics`); container memory usage.

**Mitigate:** restart `otel-collector`; reduce ingest/cardinality if memory-limited; fix
config error reported by logs (`docker compose run --rm otel-collector validate --config=/etc/otelcol-contrib/config.yaml`).

**Verify:** target UP; span metrics resume; queued telemetry drains.

---

## CollectorInternalMetricsDown

**Severity:** warning · **Rule:** `up{job="otel-collector-internal"} == 0` for 2m.

**Meaning:** Prometheus cannot scrape Collector self-metrics on `otel-collector:8888`.
Telemetry may still flow, but queue/refusal/drop alerts become blind.

**First checks / Mitigate:** same as `CollectorMetricsEndpointDown`. Confirm the internal
Prometheus reader is configured on `0.0.0.0:8888` and the Collector is on the
`observability` network.

**Verify:** target `otel-collector-internal` is UP.

---

## CollectorExporterQueueNearCapacity

**Severity:** warning · **Rule:** max `otelcol_exporter_queue_size / otelcol_exporter_queue_capacity` > 0.8 for 2m.

**Meaning:** An exporter queue (usually `otlp_http/tempo` or `otlp_http/loki`) is filling
because the backend is slow, unavailable, or rate-limiting. Queues persist on the
`otelcol-queue` volume and hold up to 50,000 items per exporter.

**First checks:**

1. **Collector Health → Exporter queues**: size, utilization, exporter send failures.
2. Tempo/Loki health: `docker compose ps tempo loki`, logs, disk space on `tempo-data`
   and `loki-data`.
3. Tempo/Loki ingestion limits (`configs/tempo/tempo.yaml`, `configs/loki/loki.yaml`).
4. Host disk latency/IO (Infrastructure dashboard) if backends are healthy but slow.

**Mitigate:** restore backend capacity or free disk; if a bad backend is unreachable,
fix it before queues overflow. Only raise queue sizes after confirming disk headroom;
a larger queue delays data loss, it does not prevent it.

**Verify:** queue utilization falls below 50% and stays there.

---

## CollectorExporterDroppingData

**Severity:** critical · **Rule:** any `otelcol_exporter_enqueue_failed_{spans,log_records,metric_points}` rate > 0 for 2m.

**Meaning:** Exporter queues are full and the Collector is dropping new batches. The queue
metrics only appear once failures start, so an empty panel means no drops observed.

**First checks:** **Collector Health** → *Refused, failed & dropped telemetry*, *Exporter
queues*, *Collector memory*; `docker compose logs --tail=200 otel-collector`; verify Tempo/Loki
availability and disk space.

**Mitigate:** resolve backend outage/capacity first. Short-term relief: restart backends or
reduce ingest at the apps (sampling/log level), increase Collector container memory only if
it was memory-limited, then verify queues drain. Do **not** disable memory_limiter; refusing
data is safer than OOM-killing the gateway.

**Verify:** enqueue-failed rates return to zero and stay there for 10 minutes.

---

## CollectorRefusingTelemetry

**Severity:** warning · **Rule:** any `otelcol_receiver_refused_*` rate > 0 for 2m.

**Meaning:** The Collector is refusing incoming data at the receiver, typically because
`memory_limiter` is refusing data under memory pressure, payloads are malformed/oversized,
or downstream queues are backing up.

**First checks:** Collector RSS vs 400 MiB soft/hard limits; queue utilization; app-side
export errors (`docker compose logs checkout-api inventory-api`); recent config changes;
cardinality spikes (new label, retry storm).

**Mitigate:** fix the downstream backlog, bound cardinality/log volume, or restart the
Collector if memory is leaked; increase memory limits only with host headroom.

**Verify:** refused rates stay zero for 10 minutes.

---

## SyntheticProbeFailing

**Severity:** warning · **Rule:** `probe_success{job=~"synthetic-health|synthetic-external"} == 0` for 1m.

**Meaning:** Blackbox Exporter's outside-in HTTP probe to a service health endpoint failed
for 1 minute.

**First checks:**

1. **Synthetic Monitoring** dashboard: which `service_name` / target and HTTP status code?
   Check probe duration and phase breakdown (DNS / connect / TLS / processing / transfer).
2. Compare with server-side RED on **Service 360** for the same service:
   - probe fails + server errors → application problem;
   - probe fails + spans healthy → networking/DNS/TLS/routing or the health endpoint itself;
   - probe fails + no spans → service down, wrong port, or unreachable network.
3. For `synthetic-external` targets, confirm the URL in `configs/prometheus/targets/external.yml`
   and check TLS certificate expiry/DNS from the host.
4. `docker compose logs --tail=50 blackbox <service>`.

**Mitigate:** restart or fix the target service; correct the probe URL/module; resolve DNS/TLS
or network policy; for external providers, check their status page.

**Verify:** `probe_success == 1` for 3 consecutive probes (≥ 45s).
