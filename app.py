"""
Persona-Based AI Agent Observability App (Single-File Python Application)

Produces all three observability signals for Grafana:
  * METRICS -> /metrics (Prometheus)
  * LOGS    -> JSON lines to stdout (Grafana Alloy -> Loki) with trace_id
  * TRACES  -> OpenTelemetry OTLP HTTP (Tempo)

Covers telemetry for 4 personas:
  1. DevOps Engineers (Infra, Pod status, CPU/Mem, HTTP errors, Latency, Logs)
  2. Platform Engineers / SREs (Agent execution, Tool perf, LLM latency, Retries, Availability)
  3. PMs / Product Managers (Usage, Executions, Feedback, Quality, Task completion, Adoption)
  4. Engineering Managers / Leadership (System health, Costs, Tokens, Incidents, SLA, Team perf)
"""

import json
import logging
import os
import random
import sys
import threading
import time

from flask import Flask, Response, g, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode

SERVICE_NAME = os.getenv("SERVICE_NAME", "ai-agent-platform")
OTLP_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://tempo:4318")
ENABLE_SIMULATOR = os.getenv("ENABLE_SIMULATOR", "true").lower() == "true"

# ---------------------------------------------------------------------------
# OpenTelemetry Tracing
# ---------------------------------------------------------------------------
provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
if OTLP_ENDPOINT:
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{OTLP_ENDPOINT}/v1/traces"))
    )
trace.set_tracer_provider(provider)
tracer = trace.get_tracer(__name__)


# ---------------------------------------------------------------------------
# Structured JSON Logging (with trace_id for Loki <-> Tempo correlation)
# ---------------------------------------------------------------------------
class JsonFormatter(logging.Formatter):
    def format(self, record):
        span_ctx = trace.get_current_span().get_span_context()
        entry = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname.lower(),
            "service": SERVICE_NAME,
            "msg": record.getMessage(),
        }
        if span_ctx.is_valid:
            entry["trace_id"] = format(span_ctx.trace_id, "032x")
        entry.update(getattr(record, "extra_fields", {}))
        return json.dumps(entry)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
log = logging.getLogger("agent-platform")
log.setLevel(logging.INFO)
log.addHandler(handler)
log.propagate = False
logging.getLogger("werkzeug").setLevel(logging.WARNING)


def log_event(level, msg, **fields):
    log.log(level, msg, extra={"extra_fields": fields})


# ---------------------------------------------------------------------------
# Prometheus Metrics
# ---------------------------------------------------------------------------
# 1. DevOps / Infrastructure & HTTP Golden Signals
REQUESTS = Counter(
    "http_requests_total", "Total HTTP requests", ["method", "endpoint", "status"]
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["endpoint"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)
IN_PROGRESS = Gauge("http_requests_in_progress", "HTTP requests currently in progress")

POD_STATUS = Gauge(
    "infra_pod_status", "Pod health status (1=Running, 0=Degraded)", ["pod", "namespace"]
)
POD_RESTARTS = Counter(
    "infra_pod_restarts_total", "Total container/pod restarts", ["pod", "namespace"]
)
CPU_USAGE = Gauge(
    "infra_cpu_usage_percent", "Simulated CPU usage percentage", ["pod", "namespace"]
)
MEM_USAGE = Gauge(
    "infra_memory_usage_bytes", "Simulated memory usage in bytes", ["pod", "namespace"]
)
MEM_LIMIT = Gauge(
    "infra_memory_limit_bytes", "Simulated memory limit in bytes", ["pod", "namespace"]
)
INCIDENTS = Counter(
    "app_incidents_total", "Detected operational incidents", ["severity", "component"]
)

# 2. Platform Engineers / SREs (Agent Execution, Tools, LLM Latency, Retries)
AGENT_EXECUTIONS = Counter(
    "agent_executions_total", "Total agent executions", ["agent", "team", "status"]
)
AGENT_DURATION = Histogram(
    "agent_execution_duration_seconds",
    "End-to-end agent execution duration in seconds",
    ["agent"],
    buckets=(0.1, 0.3, 0.5, 1.0, 2.0, 4.0, 8.0),
)
LLM_LATENCY = Histogram(
    "llm_inference_duration_seconds",
    "LLM inference call latency in seconds",
    ["model", "agent"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 4.0),
)
TOOL_LATENCY = Histogram(
    "tool_execution_duration_seconds",
    "Tool call duration in seconds",
    ["tool", "status"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0),
)
AGENT_RETRIES = Counter(
    "agent_retries_total", "Total retries during agent execution", ["agent", "reason"]
)
AVAILABILITY = Gauge(
    "system_availability_ratio", "Rolling system availability ratio (0-1)", ["service"]
)

# 3. PMs / Product Managers (Usage, Feedback, Quality, Adoption, Completion)
ACTIVE_USERS = Gauge(
    "agent_active_users", "Simulated active users per agent", ["agent", "team"]
)
TASK_COMPLETION = Counter(
    "agent_task_completion_total", "Task completion outcomes", ["agent", "completed"]
)
FEEDBACK_SCORE = Histogram(
    "user_feedback_score",
    "User feedback rating (1 to 5)",
    ["agent"],
    buckets=(1, 2, 3, 4, 5),
)
FEEDBACK_SENTIMENT = Counter(
    "user_feedback_count_total", "User feedback count by sentiment", ["agent", "sentiment"]
)
RESPONSE_QUALITY = Gauge(
    "response_quality_score", "Estimated response quality score (0-100)", ["agent"]
)

# 4. Engineering Managers / Leadership (Tokens, Cost, SLA, Team Performance)
TOKENS_TOTAL = Counter(
    "llm_tokens_total", "Total LLM tokens consumed", ["agent", "team", "model", "type"]
)
COST_USD = Counter(
    "agent_cost_usd_total", "Total inference cost in USD", ["agent", "team", "model"]
)
SLA_COMPLIANCE = Gauge(
    "sla_compliance_ratio", "SLA compliance ratio per team (0-1)", ["team"]
)

# ---------------------------------------------------------------------------
# Domain Configuration
# ---------------------------------------------------------------------------
AGENTS = [
    {"name": "planner-agent", "team": "platform", "model": "gpt-4o", "tools": ["kb_search", "calendar_api"]},
    {"name": "code-agent", "team": "devtools", "model": "claude-3.5-sonnet", "tools": ["git_diff", "linter"]},
    {"name": "support-agent", "team": "cx", "model": "gpt-4o-mini", "tools": ["ticket_lookup", "crm_update"]},
    {"name": "research-agent", "team": "data", "model": "gemini-2.5-pro", "tools": ["web_search", "sql_query"]},
]

PODS = [
    {"pod": "agent-api-01", "namespace": "prod-ai", "mem_limit_mb": 2048},
    {"pod": "agent-worker-01", "namespace": "prod-ai", "mem_limit_mb": 4096},
    {"pod": "llm-gateway-01", "namespace": "prod-infra", "mem_limit_mb": 2048},
    {"pod": "vector-db-01", "namespace": "prod-data", "mem_limit_mb": 8192},
]

MODEL_COST_PER_1K = {
    "gpt-4o": (0.005, 0.015),
    "claude-3.5-sonnet": (0.003, 0.015),
    "gpt-4o-mini": (0.00015, 0.0006),
    "gemini-2.5-pro": (0.00125, 0.005),
}

# Incident toggle state for live demos
incident_mode = {"active": False}

# ---------------------------------------------------------------------------
# Core Simulation Logic
# ---------------------------------------------------------------------------
def execute_agent_workflow(agent_cfg):
    agent_name = agent_cfg["name"]
    team = agent_cfg["team"]
    model = agent_cfg["model"]
    tool_name = random.choice(agent_cfg["tools"])

    start = time.perf_counter()
    with tracer.start_as_current_span(f"agent.run.{agent_name}") as root_span:
        root_span.set_attribute("agent.name", agent_name)
        root_span.set_attribute("agent.team", team)
        root_span.set_attribute("llm.model", model)

        # Tool execution span
        with tracer.start_as_current_span(f"tool.{tool_name}") as tool_span:
            tool_delay = random.uniform(0.02, 0.25)
            if incident_mode["active"] and tool_name in ("sql_query", "crm_update"):
                tool_delay += random.uniform(0.6, 1.5)
            time.sleep(tool_delay)
            tool_failed = random.random() < (0.25 if incident_mode["active"] else 0.05)
            tool_status = "error" if tool_failed else "ok"
            TOOL_LATENCY.labels(tool_name, tool_status).observe(tool_delay)
            tool_span.set_attribute("tool.name", tool_name)
            if tool_failed:
                tool_span.set_status(Status(StatusCode.ERROR, "tool timeout"))
                AGENT_RETRIES.labels(agent_name, "tool_timeout").inc()
                log_event(
                    logging.WARNING,
                    "tool execution failed, retrying",
                    agent=agent_name,
                    team=team,
                    tool=tool_name,
                    error_type="tool_timeout",
                )

        # LLM inference span
        with tracer.start_as_current_span("llm.inference") as llm_span:
            llm_delay = random.uniform(0.15, 0.75)
            if incident_mode["active"]:
                llm_delay += random.uniform(0.8, 2.0)
            time.sleep(llm_delay)
            LLM_LATENCY.labels(model, agent_name).observe(llm_delay)

            prompt_tokens = random.randint(250, 1400)
            completion_tokens = random.randint(120, 800)
            TOKENS_TOTAL.labels(agent_name, team, model, "prompt").inc(prompt_tokens)
            TOKENS_TOTAL.labels(agent_name, team, model, "completion").inc(completion_tokens)

            in_rate, out_rate = MODEL_COST_PER_1K[model]
            cost = (prompt_tokens / 1000.0) * in_rate + (completion_tokens / 1000.0) * out_rate
            COST_USD.labels(agent_name, team, model).inc(cost)

            llm_span.set_attribute("llm.prompt_tokens", prompt_tokens)
            llm_span.set_attribute("llm.completion_tokens", completion_tokens)
            llm_span.set_attribute("llm.cost_usd", round(cost, 6))

            # Determine final outcome
            fail_prob = 0.28 if incident_mode["active"] else 0.06
            if random.random() < fail_prob:
                status = "error"
                root_span.set_status(Status(StatusCode.ERROR, "llm_rate_limit_or_timeout"))
                AGENT_EXECUTIONS.labels(agent_name, team, status).inc()
                TASK_COMPLETION.labels(agent_name, "false").inc()
                INCIDENTS.labels("high" if incident_mode["active"] else "low", agent_name).inc()
                log_event(
                    logging.ERROR,
                    "agent execution failed",
                    agent=agent_name,
                    team=team,
                    model=model,
                    status=status,
                    error_type="llm_rate_limit",
                )
                total_duration = time.perf_counter() - start
                AGENT_DURATION.labels(agent_name).observe(total_duration)
                return {"agent": agent_name, "status": status, "duration_s": round(total_duration, 3)}, 500

        # Success path
        total_duration = time.perf_counter() - start
        AGENT_DURATION.labels(agent_name).observe(total_duration)
        AGENT_EXECUTIONS.labels(agent_name, team, "success").inc()
        TASK_COMPLETION.labels(agent_name, "true").inc()

        # Simulate user feedback on ~60% of successful runs
        if random.random() < 0.6:
            rating = random.choices([5, 4, 3, 2, 1], weights=[45, 35, 12, 5, 3])[0]
            FEEDBACK_SCORE.labels(agent_name).observe(rating)
            sentiment = "positive" if rating >= 4 else ("neutral" if rating == 3 else "negative")
            FEEDBACK_SENTIMENT.labels(agent_name, sentiment).inc()

        log_event(
            logging.INFO,
            "agent execution completed",
            agent=agent_name,
            team=team,
            model=model,
            tool=tool_name,
            duration_ms=round(total_duration * 1000, 1),
            cost_usd=round(cost, 5),
        )
        return {
            "agent": agent_name,
            "team": team,
            "model": model,
            "status": "success",
            "duration_s": round(total_duration, 3),
            "tokens": prompt_tokens + completion_tokens,
            "cost_usd": round(cost, 5),
        }, 200


def update_infra_and_kpi_gauges():
    """Periodically updates Kubernetes/Infra, Availability, Adoption, Quality & SLA gauges."""
    for p in PODS:
        pod, ns = p["pod"], p["namespace"]
        limit_bytes = p["mem_limit_mb"] * 1024 * 1024
        MEM_LIMIT.labels(pod, ns).set(limit_bytes)

        if incident_mode["active"] and pod == "llm-gateway-01":
            POD_STATUS.labels(pod, ns).set(0)
            CPU_USAGE.labels(pod, ns).set(random.uniform(86, 98))
            MEM_USAGE.labels(pod, ns).set(limit_bytes * random.uniform(0.88, 0.96))
            if random.random() < 0.2:
                POD_RESTARTS.labels(pod, ns).inc()
        else:
            POD_STATUS.labels(pod, ns).set(1)
            CPU_USAGE.labels(pod, ns).set(random.uniform(22, 68))
            MEM_USAGE.labels(pod, ns).set(limit_bytes * random.uniform(0.35, 0.72))

    AVAILABILITY.labels(SERVICE_NAME).set(
        random.uniform(0.92, 0.96) if incident_mode["active"] else random.uniform(0.992, 0.999)
    )

    for a in AGENTS:
        ACTIVE_USERS.labels(a["name"], a["team"]).set(random.randint(15, 120))
        RESPONSE_QUALITY.labels(a["name"]).set(
            random.uniform(72, 82) if incident_mode["active"] else random.uniform(88, 97)
        )

    for team in ("platform", "devtools", "cx", "data"):
        SLA_COMPLIANCE.labels(team).set(
            random.uniform(0.90, 0.95) if incident_mode["active"] else random.uniform(0.985, 0.999)
        )


def background_simulator():
    """Continuously generates realistic traffic so dashboards stay populated."""
    time.sleep(2)
    while True:
        try:
            update_infra_and_kpi_gauges()
            agent_cfg = random.choice(AGENTS)
            execute_agent_workflow(agent_cfg)
        except Exception as exc:
            log_event(logging.ERROR, "simulator error", error=str(exc))
        time.sleep(random.uniform(0.5, 1.5))


# ---------------------------------------------------------------------------
# Flask App & Endpoints
# ---------------------------------------------------------------------------
app = Flask(__name__)
FlaskInstrumentor().instrument_app(app, excluded_urls="metrics,health")


@app.before_request
def start_timer():
    g.start = time.perf_counter()
    if request.path not in ("/metrics", "/health"):
        IN_PROGRESS.inc()


@app.after_request
def record_http_metrics(response):
    if request.path in ("/metrics", "/health"):
        return response
    IN_PROGRESS.dec()
    duration = time.perf_counter() - g.start
    endpoint = request.url_rule.rule if request.url_rule else "unknown"
    REQUESTS.labels(request.method, endpoint, str(response.status_code)).inc()
    LATENCY.labels(endpoint).observe(duration)
    return response


@app.route("/")
def home():
    return jsonify(
        service=SERVICE_NAME,
        incident_mode=incident_mode["active"],
        endpoints=["/health", "/metrics", "/api/agent/run", "/api/agent/feedback", "/api/incident/toggle"],
    )


@app.route("/health")
def health():
    return jsonify(status="degraded" if incident_mode["active"] else "ok"), 200


@app.route("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


@app.route("/api/agent/run", methods=["GET", "POST"])
def run_agent():
    requested = request.args.get("agent")
    agent_cfg = next((a for a in AGENTS if a["name"] == requested), random.choice(AGENTS))
    payload, code = execute_agent_workflow(agent_cfg)
    return jsonify(payload), code


@app.route("/api/agent/feedback", methods=["POST", "GET"])
def submit_feedback():
    agent_name = request.args.get("agent", random.choice(AGENTS)["name"])
    rating = int(request.args.get("rating", random.randint(3, 5)))
    rating = max(1, min(5, rating))
    FEEDBACK_SCORE.labels(agent_name).observe(rating)
    sentiment = "positive" if rating >= 4 else ("neutral" if rating == 3 else "negative")
    FEEDBACK_SENTIMENT.labels(agent_name, sentiment).inc()
    log_event(logging.INFO, "user feedback recorded", agent=agent_name, rating=rating, sentiment=sentiment)
    return jsonify(status="recorded", agent=agent_name, rating=rating), 200


@app.route("/api/incident/toggle", methods=["POST", "GET"])
def toggle_incident():
    incident_mode["active"] = not incident_mode["active"]
    state = "ACTIVE" if incident_mode["active"] else "RESOLVED"
    log_event(
        logging.WARNING if incident_mode["active"] else logging.INFO,
        f"incident mode toggled: {state}",
        incident_active=incident_mode["active"],
    )
    return jsonify(incident_mode=incident_mode["active"]), 200


if __name__ == "__main__":
    update_infra_and_kpi_gauges()
    if ENABLE_SIMULATOR:
        t = threading.Thread(target=background_simulator, daemon=True)
        t.start()
    app.run(host="0.0.0.0", port=5000)
