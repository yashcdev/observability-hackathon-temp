# Generalized Metrics & Grafana Chart Cheat Sheet

Zero-fluff reference: metric -> what it does -> how to query it -> which Grafana chart to use.

---

## 1. General Collection Flow

```text
App (OTel SDK) --OTLP :4318--> OTel Collector --span_metrics + service_graph--> Prometheus (:8889) --+
      |                              |                                                               |--> Grafana
      |                              +--> Tempo (:4318 traces) + Loki (/otlp logs) ------------------+
Host / Docker (`host_metrics`, `docker_stats`) --> OTel Collector --> Prometheus (:8889) ------------+
Synthetic (`blackbox`) <--scrape-- Prometheus -------------------------------------------------------+
```

**Query rules:**
- **Counter** (`*_total`) -> wrap in `rate(...[$__rate_interval])` or `increase(...[1h])`
- **Gauge** (`up`, `probe_success`, `*_bytes`, `*_ratio`) -> query directly or `avg_over_time(...)`
- **Histogram** (`*_bucket`) -> `histogram_quantile(0.95, sum by (le, ...) (rate(..._bucket[$__rate_interval])))`

---

## 2. Universal Service RED (Any App via OTel `span_metrics`)

Works for Python, Node.js, Java, Go, .NET without custom app metrics. Note: Collector emits duration in **ms** (`histogram.unit: ms`), so divide by `1000` for seconds.

| Metric / Signal | Function (What it tells you) | PromQL | Chart / Unit / Thresholds |
|---|---|---|---|
| **Active Services** | Services emitting server spans | `count(count by (service_name) (traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}))` | **Stat** · `none` |
| **Request Rate (RPS)** | Total incoming throughput | `sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))` | **Time series / Stat** · `reqps` |
| **Top Operations RPS** | Busiest endpoints/spans | `topk(10, sum by (span_name) (rate(traces_span_metrics_calls_total{service_name="$service", span_kind="SPAN_KIND_SERVER"}[$__rate_interval])))` | **Time series** · `reqps` |
| **Error Rate (Errors/s)** | Failed server spans/sec | `sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[$__rate_interval]))` | **Time series** · `reqps` |
| **Error Ratio (%)** | Failed % of total traffic | `(sum(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[$__rate_interval])) or vector(0)) / sum(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))` | **Stat / Time series** · `percentunit` · `0.01` orange, `0.05` red |
| **Latency p50 / p95 / p99** | Tail latency experience | `histogram_quantile(0.95, sum by (le, service_name) (rate(traces_span_metrics_duration_milliseconds_bucket{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))) / 1000` | **Time series / Stat** · `s` · `0.8` orange, `1.2` red |
| **Slowest Routes** | Which endpoint is slow | `topk(8, histogram_quantile(0.95, sum by (le, span_name) (rate(traces_span_metrics_duration_milliseconds_bucket{service_name="$service", span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))) / 1000)` | **Time series / Table** · `s` |
| **Outbound Dependency Calls** | Downstream HTTP/DB call rate | `topk(8, sum by (span_name, server_address) (rate(traces_span_metrics_calls_total{service_name="$service", span_kind="SPAN_KIND_CLIENT"}[$__rate_interval])))` | **Time series** · `reqps` |
| **Dependency Errors** | Failing downstream calls | `topk(8, sum by (span_name, server_address) (rate(traces_span_metrics_calls_total{service_name="$service", span_kind="SPAN_KIND_CLIENT", status_code="STATUS_CODE_ERROR"}[$__rate_interval])))` | **Time series** · `reqps` |
| **Service Graph Edges** | Caller -> callee traffic & failures | `sum by (client, server) (rate(traces_service_graph_request_total[$__rate_interval]))` · failures: `traces_service_graph_request_failed_total` | **Time series / Table** · `reqps` |

---

## 3. SLO, Business & Synthetic Metrics

| Metric / Signal | Function (What it tells you) | PromQL | Chart / Unit / Thresholds |
|---|---|---|---|
| **Availability % (1h)** | Realized uptime vs SLO | `(1 - (sum(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[1h])) or vector(0)) / (sum(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[1h])) > 0)) * 100` | **Stat / Time series** · `percent` · `<99` red, `99` orange, `99.5` green |
| **Error Budget Burn Rate** | How fast 99% budget burns (`>1x` bad, `>6x` critical) | `service:slo_error_budget_burn5m` (recording rule: `error_ratio / 0.01`) | **Stat / Time series** · `short` (`x`) · `1` orange, `6` red |
| **Firing Alerts** | Active incidents right now | `ALERTS{alertstate="firing"}` · count: `count(ALERTS{alertstate="firing", severity="critical"}) or vector(0)` | **Table / Stat** · `none` · `>=1` red |
| **Orders / Task Completion** | Business throughput & failure split | `sum by (result) (rate(checkout_orders_total[$__rate_interval]))` · success %: `sum(rate(checkout_orders_total{result="ok"}[5m])) / sum(rate(checkout_orders_total[5m]))` | **Bar gauge / Time series / Stat** · `reqps` or `percentunit` |
| **Payment Stage Latency** | Business step p95 | `histogram_quantile(0.95, sum by (le) (rate(checkout_payment_duration_seconds_bucket[$__rate_interval])))` | **Time series** · `s` |
| **Inventory Reservations** | Downstream business ops | `sum by (result) (rate(inventory_reservations_total[$__rate_interval]))` | **Time series** · `reqps` |
| **Synthetic Probe UP/DOWN** | Outside-in endpoint health | `probe_success{job=~"synthetic-health\|synthetic-external"}` | **Stat / Table** · `1=UP` green, `0=DOWN` red |
| **Synthetic Availability %** | Customer-visible uptime (5m) | `avg_over_time(probe_success{job="synthetic-health"}[5m])` | **Time series** · `percentunit` |
| **Probe Duration & Phases** | DNS/TCP/TLS/TTFB breakdown | `probe_duration_seconds` · phases: `sum by (phase) (probe_http_duration_seconds)` | **Time series (stacked)** · `s` |

---

## 4. Infrastructure & Container USE (`docker_stats` + `host_metrics`)

Always filter host metrics with `service_name=""` so per-process app metrics do not double count.

| Metric / Signal | Function (What it tells you) | PromQL | Chart / Unit / Thresholds |
|---|---|---|---|
| **Container CPU** | CPU ratio per service | `topk(10, container_cpu_utilization_ratio{service_name=~".+"})` | **Time series** · `percentunit` · `0.7` orange, `0.9` red |
| **Container Memory** | RAM used vs limit % | `topk(10, container_memory_usage_total_bytes{service_name=~".+"})` · `%`: `container_memory_percent_ratio{service_name=~".+"}` | **Time series** · `bytes` / `percent` · `70` orange, `90` red |
| **Container Network & Drops** | Saturation / packet loss | `sum by (service_name) (rate(container_network_io_usage_rx_bytes_total[$__rate_interval]))` · drops: `container_network_io_usage_rx_dropped_total` | **Time series** · `Bps` / `ops` |
| **Host CPU Utilization** | VM/node CPU busy % | `1 - sum(rate(system_cpu_time_seconds_total{service_name="", state="idle"}[$__rate_interval])) / sum(rate(system_cpu_time_seconds_total{service_name=""}[$__rate_interval]))` | **Stat / Time series** · `percentunit` · `0.7` orange, `0.9` red |
| **Host Memory & Load** | Node RAM pressure & CPU queue | `sum(system_memory_usage_bytes{service_name="", state="used"}) / sum(system_memory_usage_bytes{service_name=""})` · load: `max(system_cpu_load_average_1m{service_name=""})` | **Stat** · `percentunit` / `none` |
| **Scrape Target Health** | Prometheus backend availability | `up{job=~"loki\|tempo\|prometheus\|alertmanager\|blackbox\|otel-collector.*"}` | **Table / Stat** · `1=UP`, `0=DOWN` |

---

## 5. Language Runtime Metrics (Auto-Detected by AIOps)

| Runtime | Metric | Function | PromQL | Chart / Unit |
|---|---|---|---|---|
| **Python** | `process_memory_usage_bytes` | Process RSS memory | `max by (service_name) (process_memory_usage_bytes{service_name="$service"})` | **Time series / Stat** · `bytes` |
| **Python** | `process_open_file_descriptor_count` | FD leak detection | `max(process_open_file_descriptor_count{service_name="$service"})` | **Stat** · `short` (`500` orange, `1000` red) |
| **Python** | `cpython_gc_collections_total` | GC pressure by gen | `sum by (generation) (rate(cpython_gc_collections_total{service_name="$service"}[$__rate_interval]))` | **Time series** · `ops` |
| **Node.js** | `nodejs_eventloop_delay_p99_seconds` | Event-loop blocking | `max by (service_name) (nodejs_eventloop_delay_p99_seconds{service_name="$service"})` | **Time series / Stat** · `s` (`0.05` orange, `0.2` red) |
| **Node.js** | `v8js_memory_heap_used_bytes` | V8 heap pressure | `sum by (service_name) (v8js_memory_heap_used_bytes{service_name="$service"})` | **Time series** · `bytes` |
| **Go** | `go_goroutine_count` | Goroutine leaks | `max by (service_name) (go_goroutine_count{service_name="$service"})` | **Time series / Stat** · `short` |
| **JVM** | `jvm_memory_used_bytes` | JVM heap/pool usage | `sum by (jvm_memory_pool_name) (jvm_memory_used_bytes{service_name="$service"})` | **Time series** · `bytes` |

---

## 6. LLM / Agentic / Kagent Metrics (`gen_ai.*` Semconv)

Emitted by Google ADK, OpenAI OTel instrumentation, FastMCP, and Kagent (`otel.tracing`).

| Metric / Signal | Function (What it tells you) | PromQL / LogQL / TraceQL | Chart / Unit / Thresholds |
|---|---|---|---|
| **Tokens / min (Input + Output)** | Token burn rate & quota headroom | `sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 60 + sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 60` (or `gen_ai_client_token_usage_sum`) | **Time series / Stat** · `short` · threshold at tier limit (e.g. `8000`) |
| **Estimated Cost / hr** | Spend per model (e.g. `in=$0.15/1M`, `out=$0.60/1M`) | `(sum by (gen_ai_request_model) (rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 3600 * 0.15 / 1e6) + (sum by (gen_ai_request_model) (rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 3600 * 0.60 / 1e6)` | **Time series / Stat** · `currencyUSD` |
| **Tool Calls / Run (p95)** | Detects runaway `AGENT_LOOP` | `histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_tool_calls_bucket[$__rate_interval])))` | **Time series** · `short` |
| **LLM Calls / Run (p95)** | Reasoning steps per prompt | `histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_inference_calls_bucket[$__rate_interval])))` | **Time series** · `short` |
| **LLM Inference Latency p95** | Model provider slowness | `histogram_quantile(0.95, sum by (le, gen_ai_request_model) (rate(gen_ai_client_inference_duration_seconds_bucket[$__rate_interval])))` | **Time series** · `s` |
| **Tool Execution Latency p95** | Slow MCP/search/DB tool | `histogram_quantile(0.95, sum by (le, gen_ai_tool_name) (rate(gen_ai_execute_tool_duration_seconds_bucket[$__rate_interval])))` | **Time series** · `s` |
| **HTTP 429 / LLM Errors** | Rate limits & auth failures | `sum(rate(traces_span_metrics_calls_total{http_response_status_code="429"}[$__rate_interval]))` | **Time series / Stat** · `reqps` |
| **Guardrail & Agent Error Codes** | `AGENT_LOOP`, `PROMPT_INJECTION`, `RAG_EMPTY` | LogQL: `sum by (code) (count_over_time({service_name=~".+"} \|= "code=" \| regexp "code=(?P<code>[A-Z_]+)" [1m]))` | **Bar time series** · `short` |
| **Agent / LLM Traces** | Full reasoning + tool waterfall | TraceQL: `{ name =~ ".*(invoke_agent\|generate_content\|execute_tool).*" }` | **Table** (click -> waterfall) |

---

## 7. OTel Collector Health & Log/Trace Correlation

| Signal | Function | Query | Chart / Unit |
|---|---|---|---|
| **Accepted vs Sent** | Spot telemetry drops in pipeline | `sum(rate(otelcol_receiver_accepted_spans[$__rate_interval]))` vs `sum(rate(otelcol_exporter_sent_spans[$__rate_interval]))` | **Time series** · `ops` |
| **Exporter Queue Utilization** | Backpressure before data loss | `max by (exporter, data_type) (otelcol_exporter_queue_size / (otelcol_exporter_queue_capacity > 0))` | **Time series / Stat** · `percentunit` (`0.5` orange, `0.8` red) |
| **Error Logs (Loki)** | Exact failure reason + `trace_id` | `{service_name="$service"} \|~ "(?i)(error\|fail\|timeout\|exception\|deadlock\|panic)"` | **Logs** (click **View trace**) |
| **Failed / Slow Traces (Tempo)** | Exact failing span & duration | `{ resource.service.name = "$service" && status = error }` or `{ ... && duration > 1s }` | **Table** (click **Logs for this span**) |

---

## 8. Four Persona Dashboards (What Each Role Sees)

| Persona | UID | Core Question | Key Panels |
|---|---|---|---|
| **1. DevOps Engineers** | `persona-devops` | *Are containers, hosts, collectors & logs healthy?* | Host CPU/Mem, Container CPU/Mem % limit, Network drops, Targets UP, Collector Queue %, Synthetic probes, Error logs + Failed traces |
| **2. Platform / SRE** | `persona-sre` | *Are SLOs, dependencies, agents & tools reliable?* | Availability %, Error ratio, 5m SLO burn, p95/p99, Firing alerts, Dependency/Tool failure rate, Service graph edges, GenAI tool/LLM latency |
| **3. Product Managers** | `persona-pm` | *Is checkout/agent adoption healthy & fast for users?* | Orders/sec, Task completion rate (%), Synthetic user uptime, User-facing p95, Feature/endpoint traffic mix, Agent/LLM runs & error impact |
| **4. Engineering Leadership** | `persona-leadership` | *What is SLA compliance, incident load & token/infra cost?* | Fleet availability, Services breaching SLO, Critical/Warning alert count, Token consumption & est. $/hr, Top services by CPU/RAM/traffic, Service matrix |

---

## 9. Hackathon Demo Story (App -> k6 -> Metrics -> Incident -> Fix)

1. **Plug app into OTel:** Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318` + `OTEL_SERVICE_NAME`.
2. **Generate load with k6:** `make k6` (`scripts/k6-load.js` hits `/api/products`, `/api/checkout`, `/api/slow`, `/health`).
3. **Baseline healthy:** All 4 Persona dashboards + `Service 360` show green SLOs, steady RPS, `ai-checkout-api` auto-generated.
4. **Inject fault:** `sh scripts/demo-fault.sh 0.5 200 180` -> `checkout-api` fails 50% of payments + adds 200ms delay.
5. **Diagnose (3 clicks):**
   - **PM / Leadership** sees completion rate drop & SLO burn spike (`>6x`).
   - **SRE** sees `ServiceHighErrorRate` firing -> clicks `Service 360` -> Loki shows `payment failed: gateway timeout` + `trace_id` -> Tempo shows red `payment.charge` span.
   - **DevOps** confirms container CPU/RAM & Collector queues are fine (not an infra outage).
   - **AIOps Console** auto-triages Alertmanager webhook, links evidence `E1..En`, and posts `ai-triage` annotation on Grafana.
6. **Fix & Verify:** `sh scripts/demo-reset.sh` -> error ratio drops to `<0.5%`, `k6` thresholds pass.
