# Kagent & LLM Observability Flow

Concise reference covering how `Horizon733/Agentic-observability` (Kagent) works, what queries it uses, and how OpenTelemetry flows from an AI agent into Prometheus, Loki, Tempo/Jaeger, and Grafana.

---

## 1. End-to-End Architecture (OTel -> Backends -> Grafana -> Kagent)

```text
AI Agent (ADK / OpenAI / LangGraph) + MCP Tools (FastMCP)
   │  OTLP (:4317 gRPC / :4318 HTTP)
   │  ├─ Traces: invoke_agent -> generate_content -> execute_tool -> MCP tools/call
   │  ├─ Metrics: gen_ai.* (tokens, latency, tool calls, inference calls)
   │  └─ Logs: structured ERROR code=... + trace_id
   ▼
OTel Collector
   ├─ traces  ──▶ Tempo / Jaeger (distributed trace waterfall)
   ├─ metrics ──▶ Prometheus (+ span_metrics / service_graph)
   └─ logs    ──▶ Loki (trace_id as structured metadata)
   ▼
Grafana (Dashboards + Explore correlations: Log -> Trace -> Logs for span)
   ▲
   │  Read-only MCP tools (prometheus_query, grafana_query_loki, grafana_query_tempo, k8s_get_*)
Kagent (`agent-doctor` CRD, runtime: go)
   ├─ Investigates pod health, logs, metrics, traces
   ├─ Sends own OTel traces (`otel.tracing` in values.yaml) back to Collector ("watch the watcher")
   └─ Files ONE incident via `incident-mcp` (`report_incident`) or alert webhook
```

---

## 2. Kagent Implementation & Tools

From `agentic-observability`:
- **CRD (`kind: Agent`, `apiVersion: kagent.dev/v1alpha2`)**: declarative `runtime: go`, `modelConfig`, `systemMessage` (strict investigation order + read-only rule), `a2aConfig` (A2A skill endpoint `POST /api/a2a/kagent/agent-doctor/`).
- **Watch the watcher**: enabling `otel.tracing` in Kagent Helm `values.yaml` exports `agent_doctor`'s own LLM calls, token usage, and MCP tool calls as spans.
- **Least-privilege MCP toolset**:
  - **Kubernetes**: `k8s_get_resources`, `k8s_describe_resource`, `k8s_get_pod_logs`, `k8s_get_events`, `k8s_get_resource_yaml` (zero write/patch/delete tools).
  - **Observability MCP**: `prometheus_query`, `grafana_search`, `grafana_query_loki`, `grafana_query_tempo`, `qdrant_search` (runbooks).
  - **Output only**: `report_incident` / `create_incident`, `send_discord_alert`.

---

## 3. Seven Agentic Failure Modes (Break -> Signal -> Fix)

| # | Scenario | Structured Log (`ERROR code=...`) | Trace / Metric Signal | Root Cause & Fix |
|---|---|---|---|---|
| 1 | Vector DB down | `RAG_UNREACHABLE` | `execute_tool search_faqs` errors in ms | `qdrant` scaled to 0 -> scale deployment back up |
| 2 | MCP tool pod broken | `TOOL_UNREACHABLE` | No child `campus-tools-mcp` spans; `ImagePullBackOff` | Bad image tag / service down -> fix deployment image |
| 3 | Bad LLM API key | `LLM_AUTH_FAILED` | `generate_content` span red; HTTP 401/403 | Wrong key in `llm-secret` -> update secret |
| 4 | Memory limit too low | *(empty/terminated)* | Traces stop; K8s `OOMKilled` -> `CrashLoopBackOff` | Raise pod `resources.limits.memory` |
| 5 | Empty RAG collection | `RAG_EMPTY` | **All spans & pods green**, wrong answer (silent failure) | Re-run seed job to populate Qdrant |
| 6 | Agent tool loop | `AGENT_LOOP` | `gen_ai_invoke_agent_tool_calls_bucket` & tokens/min spike | Bad prompt override -> roll back instruction |
| 7 | Prompt injection | `PROMPT_INJECTION` | `trace_id` points to poisoned `web_search` or user input | Remove poisoned source / tighten guardrails |

---

## 4. Exact Queries Used in Agentic / LLM Dashboards (`agentic-llm`)

### PromQL (Prometheus)
- **Tokens per minute (Input + Output):**
  ```promql
  sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 60
  + sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 60
  ```
- **Tool calls per agent run (p95):**
  ```promql
  histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_tool_calls_bucket[$__rate_interval])))
  ```
- **LLM calls per agent run (p95):**
  ```promql
  histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_inference_calls_bucket[$__rate_interval])))
  ```
- **LLM inference latency p95 by model:**
  ```promql
  histogram_quantile(0.95, sum by (le, gen_ai_request_model) (rate(gen_ai_client_inference_duration_seconds_bucket[$__rate_interval])))
  ```
- **Tool execution latency p95 by tool:**
  ```promql
  histogram_quantile(0.95, sum by (le, gen_ai_tool_name) (rate(gen_ai_execute_tool_duration_seconds_bucket[$__rate_interval])))
  ```
- **HTTP 429 rate-limit count/s:**
  ```promql
  sum(rate(traces_span_metrics_calls_total{http_response_status_code="429"}[$__rate_interval]))
  ```

### LogQL (Loki)
- **Guardrail & agent error codes over time:**
  ```logql
  sum by (code) (count_over_time({service_name=~".+"} |= "code=" | regexp "code=(?P<code>[A-Z_]+)" [1m]))
  ```
- **Error lines with `trace_id`:**
  ```logql
  {service_name=~".+"} |~ "(ERROR|code=(AGENT_LOOP|PROMPT_INJECTION|LLM_AUTH_FAILED|LLM_RATE_LIMITED|RAG_EMPTY|RAG_UNREACHABLE|TOOL_UNREACHABLE))"
  ```

### TraceQL (Tempo)
- **Agent / LLM / Tool spans:**
  ```traceql
  { name =~ ".*(invoke_agent|generate_content|execute_tool|chat).*" }
  ```
- **Failed or slow LLM calls:**
  ```traceql
  { name =~ ".*(generate_content|chat).*" && (status = error || duration > 2s) }
  ```

---

## 5. Plug an OpenAI / ADK / Kagent App into This Stack

Point the app or Kagent Helm chart (`otel.tracing`) at this Compose stack's OTel Collector (`:4317` gRPC or `:4318` HTTP):

```bash
OTEL_SERVICE_NAME=my-ai-agent
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_TRACES_EXPORTER=otlp
OTEL_METRICS_EXPORTER=otlp
OTEL_LOGS_EXPORTER=otlp
```

Once spans/metrics arrive, **Agentic & LLM Observability** (`agentic-llm`) populates automatically and AIOps builds a per-service `Service 360` dashboard with GenAI insights.
