"""Persona-based dashboards (DevOps, Platform/SRE, PM, Engineering Leadership)
and the Agentic / LLM Observability dashboard (OTel GenAI + Kagent).

All queries use core Grafana panel types and provisioned datasource UIDs
(prometheus, loki, tempo). Generated into grafana/dashboards/ via build_static.py.
"""

from __future__ import annotations

from typing import Any

from .config import Settings
from .panels import (
    GREEN,
    custom_variable,
    dashboard_link,
    data_link,
    logs_panel,
    make_dashboard,
    query_variable,
    row_panel,
    stat_panel,
    table_panel,
    text_panel,
    timeseries_panel,
    value_mappings,
)
from .queries import (
    loki_target,
    prom_target,
    service_edge_failures,
    service_edges,
    tempo_target,
)

SEV_STEPS = [("green", None), ("orange", 0.01), ("red", 0.05)]
LATENCY_STEPS = [("green", None), ("orange", 0.8), ("red", 1.2)]

# Blended default rates ($0.15 / 1M input tokens, $0.60 / 1M output tokens) for
# instant cost estimation when provider billing metrics are not exported.
INPUT_COST_PER_TOKEN = 0.15 / 1_000_000
OUTPUT_COST_PER_TOKEN = 0.60 / 1_000_000


def _persona_links(s: Settings) -> list[dict[str, Any]]:
    return [
        dashboard_link("Platform Overview", "/d/platform-overview"),
        dashboard_link("Persona: DevOps", "/d/persona-devops"),
        dashboard_link("Persona: SRE", "/d/persona-sre"),
        dashboard_link("Persona: PM", "/d/persona-pm"),
        dashboard_link("Persona: Leadership", "/d/persona-leadership"),
        dashboard_link("Agentic & LLM", "/d/agentic-llm"),
        dashboard_link("Service 360", "/d/service-360", include_vars=True),
        dashboard_link("AIOps Console", s.public_aiops_url, target_blank=True),
    ]


def _persona_nav_md(s: Settings) -> str:
    return (
        "[Platform Overview](/d/platform-overview) · [DevOps](/d/persona-devops) · "
        "[Platform / SRE](/d/persona-sre) · [Product Manager](/d/persona-pm) · "
        "[Leadership](/d/persona-leadership) · [Agentic & LLM](/d/agentic-llm) · "
        f"[Service 360](/d/service-360) · [AIOps Console]({s.public_aiops_url})"
    )


def _organize(exclude: list[str], rename: dict[str, str], index: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "id": "organize",
        "options": {
            "excludeByName": {name: True for name in exclude},
            "includeByName": {},
            "indexByName": index or {},
            "renameByName": rename,
        },
    }


def _sort_by(field: str, desc: bool = True) -> dict[str, Any]:
    return {"id": "sortBy", "options": {"fields": {}, "sort": [{"desc": desc, "field": field}]}}


# --------------------------------------------------------------------- 1. DevOps Engineers
def build_persona_devops(s: Settings) -> dict[str, Any]:
    panels: list[dict[str, Any]] = []
    nid = 1

    def add(panel: dict[str, Any]) -> None:
        nonlocal nid
        panels.append(panel)
        nid += 1

    add(
        text_panel(
            nid,
            (0, 0, 24, 4),
            "**Persona: DevOps Engineers** — Infrastructure health, container CPU/memory saturation, OTel Collector pipeline queues, synthetic checks, error logs, and failed traces.\n\n"
            + _persona_nav_md(s),
        )
    )
    y = 4

    host_cpu = (
        '1 - sum(rate(system_cpu_time_seconds_total{service_name="", state="idle"}[$__rate_interval])) '
        '/ sum(rate(system_cpu_time_seconds_total{service_name=""}[$__rate_interval]))'
    )
    host_mem = (
        'sum(system_memory_usage_bytes{service_name="", state="used"}) '
        '/ sum(system_memory_usage_bytes{service_name=""})'
    )
    collector_queue = (
        "max(otelcol_exporter_queue_size / (otelcol_exporter_queue_capacity > 0)) or vector(0)"
    )

    stats = [
        ("Host CPU", host_cpu, False, "percentunit", 2, [("green", None), ("orange", 0.7), ("red", 0.9)], "Host CPU busy ratio (host_metrics)."),
        ("Host Memory", host_mem, False, "percentunit", 2, [("green", None), ("orange", 0.8), ("red", 0.9)], "Host memory used ratio (host_metrics)."),
        ("Containers", 'count(container_cpu_utilization_ratio{service_name=~".+"}) or vector(0)', True, "none", 0, GREEN, "Active containers monitored via docker_stats."),
        (
            "Targets UP",
            'sum(up{job=~"loki|tempo|prometheus|alertmanager|blackbox|otel-collector.*"}) / count(up{job=~"loki|tempo|prometheus|alertmanager|blackbox|otel-collector.*"})',
            True,
            "percentunit",
            1,
            [("red", None), ("orange", 0.9), ("green", 1.0)],
            "Fraction of observability scrape targets currently UP.",
        ),
        ("Collector Queue Peak", collector_queue, False, "percentunit", 1, [("green", None), ("orange", 0.5), ("red", 0.8)], "Highest OTel Collector exporter queue utilization."),
        ("Synthetic UP", 'avg(probe_success{job=~"synthetic-health|synthetic-external"})', False, "percentunit", 1, [("red", None), ("orange", 0.8), ("green", 0.99)], "Blackbox HTTP probe pass rate."),
    ]
    for idx, (title, expr, instant, unit, dec, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (idx * 4, y, 4, 6),
                [prom_target(expr, instant=instant, range=not instant)],
                unit=unit,
                decimals=dec,
                steps=steps,
                description=desc,
                graph_mode="none" if instant else "area",
                max_value=1 if unit == "percentunit" else None,
                no_value="No data",
            )
        )
    y += 6

    add(row_panel(nid, "Container & Host Resources (USE)", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Container CPU utilization by service (top 10)",
            (0, y, 12, 8),
            [prom_target('topk(10, container_cpu_utilization_ratio{service_name=~".+"})', legend="{{service_name}}")],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.7), ("red", 0.9)],
            description="Per-container CPU utilization from docker_stats.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Container memory % of limit (top 10)",
            (12, y, 12, 8),
            [prom_target('topk(10, container_memory_percent_ratio{service_name=~".+"})', legend="{{service_name}}")],
            unit="percent",
            steps=[("green", None), ("orange", 70), ("red", 90)],
            max_value=100,
            description="Approaching 90%+ risks OOMKilled restarts.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Container network throughput & drops",
            (0, y, 12, 8),
            [
                prom_target('topk(6, sum by (service_name) (rate(container_network_io_usage_rx_bytes_total{service_name=~".+"}[$__rate_interval])))', ref_id="A", legend="{{service_name}} rx"),
                prom_target('topk(6, sum by (service_name) (rate(container_network_io_usage_tx_bytes_total{service_name=~".+"}[$__rate_interval])))', ref_id="B", legend="{{service_name}} tx"),
            ],
            unit="Bps",
            description="Network Rx/Tx bytes/s by container.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "OTel Collector throughput (accepted vs sent spans/s)",
            (12, y, 12, 8),
            [
                prom_target("sum(rate(otelcol_receiver_accepted_spans[$__rate_interval]))", ref_id="A", legend="accepted spans/s"),
                prom_target("sum(rate(otelcol_exporter_sent_spans[$__rate_interval]))", ref_id="B", legend="sent spans/s"),
                prom_target("sum(rate(otelcol_exporter_send_failed_spans[$__rate_interval])) or vector(0)", ref_id="C", legend="send failed/s"),
            ],
            unit="ops",
            description="Verifies telemetry pipeline integrity from apps through Collector to backends.",
        )
    )
    y += 8

    add(row_panel(nid, "Incident Troubleshooting — Logs, Traces & Probes", y))
    y += 1
    add(
        logs_panel(
            nid,
            "Error logs across all services (click View trace)",
            (0, y, 12, 9),
            [loki_target('{service_name=~".+"} |~ "(?i)(error|fail|timeout|exception|deadlock|panic|fatal|oom)"')],
            description="Live error logs from Loki. Expand any line to jump to its trace in Tempo.",
        )
    )
    add(
        table_panel(
            nid,
            "Recent failed traces (Tempo)",
            (12, y, 12, 9),
            [tempo_target("{ status = error }", limit=15)],
            description="Failed distributed traces across all services.",
            no_value="No failed traces in window",
        )
    )
    y += 9
    add(
        table_panel(
            nid,
            "Firing alerts",
            (0, y, 12, 7),
            [prom_target('ALERTS{alertstate="firing"}', instant=True, format="table")],
            transformations=[
                _organize(["Time", "Value", "__name__", "alertstate", "slo"], {"alertname": "Alert", "severity": "Severity", "service_name": "Service"}),
            ],
            description="Currently firing Prometheus alerts.",
            no_value="No alerts firing",
        )
    )
    add(
        table_panel(
            nid,
            "Synthetic probes & scrape targets",
            (12, y, 12, 7),
            [prom_target('probe_success{job=~"synthetic-health|synthetic-external"}', instant=True, format="table")],
            transformations=[
                _organize(["Time", "__name__", "job"], {"service_name": "Service", "instance": "Target", "Value": "Status"}),
            ],
            mappings=value_mappings({"0": ("DOWN", "red"), "1": ("UP", "green")}),
            description="Latest Blackbox probe status (1=UP, 0=DOWN).",
            no_value="No probes configured",
        )
    )

    return make_dashboard(
        "persona-devops",
        "Persona: DevOps Engineers",
        panels,
        description="DevOps persona view: host/container USE metrics, OTel Collector health, synthetic checks, error logs, and failed traces.",
        tags=["persona", "devops", "infrastructure", "otel"],
        links=_persona_links(s),
    )


# --------------------------------------------------------------------- 2. Platform Engineers / SREs
def build_persona_sre(s: Settings) -> dict[str, Any]:
    panels: list[dict[str, Any]] = []
    nid = 1

    def add(panel: dict[str, Any]) -> None:
        nonlocal nid
        panels.append(panel)
        nid += 1

    add(
        text_panel(
            nid,
            (0, 0, 24, 4),
            "**Persona: Platform Engineers / SREs** — Reliability, SLO burn rates, service & dependency RED, LLM/tool execution latency, rate limits (429), and active bottlenecks.\n\n"
            + _persona_nav_md(s),
        )
    )
    y = 4

    calls_sel = f'{s.metric_calls}{{service_name=~"$service", span_kind="SPAN_KIND_SERVER"}}'
    err_sel = f'{s.metric_calls}{{service_name=~"$service", span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}}'
    dur_sel = f'{s.metric_duration_bucket}{{service_name=~"$service", span_kind="SPAN_KIND_SERVER"}}'
    err_ratio_expr = f"(sum(rate({err_sel}[$__rate_interval])) or vector(0)) / sum(rate({calls_sel}[$__rate_interval]))"
    avail_expr = f"(1 - ((sum(rate({err_sel}[1h])) or vector(0)) / (sum(rate({calls_sel}[1h])) > 0))) * 100"
    burn_expr = f"({err_ratio_expr}) / ((100 - $slo_target) / 100)"

    stats = [
        ("Availability (1h)", avail_expr, False, "percent", 3, [("red", None), ("orange", 99.0), ("green", 99.5)], "1h server-span success percentage."),
        ("Error Ratio", err_ratio_expr, False, "percentunit", 2, SEV_STEPS, "Server error spans / total server spans."),
        ("p95 Latency", f"histogram_quantile(0.95, sum by (le) (rate({dur_sel}[$__rate_interval]))) / 1000", False, "s", 2, LATENCY_STEPS, "95th percentile latency across selected services."),
        ("p99 Latency", f"histogram_quantile(0.99, sum by (le) (rate({dur_sel}[$__rate_interval]))) / 1000", False, "s", 2, [("green", None), ("orange", 1.5), ("red", 2.5)], "99th percentile tail latency."),
        ("SLO Burn Rate", burn_expr, False, "short", 2, [("green", None), ("orange", 1.0), ("red", 6.0)], "Error budget burn multiple relative to $slo_target (>1x unsustainable)."),
        ("Firing Alerts", 'count(ALERTS{alertstate="firing", service_name=~"$service"}) or vector(0)', True, "none", 0, [("green", None), ("red", 1.0)], "Firing alerts matching selected services."),
    ]
    for idx, (title, expr, instant, unit, dec, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (idx * 4, y, 4, 6),
                [prom_target(expr, instant=instant, range=not instant)],
                unit=unit,
                decimals=dec,
                steps=steps,
                description=desc,
                graph_mode="none" if instant else "area",
                max_value=1 if unit == "percentunit" else (100 if unit == "percent" else None),
                no_value="No data",
            )
        )
    y += 6

    add(row_panel(nid, "Service RED & Dependency Bottlenecks", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Throughput & Error rate by service",
            (0, y, 12, 8),
            [
                prom_target(f'sum by (service_name) (rate({calls_sel}[$__rate_interval]))', ref_id="A", legend="{{service_name}} req/s"),
                prom_target(f'sum by (service_name) (rate({err_sel}[$__rate_interval]))', ref_id="B", legend="{{service_name}} err/s"),
            ],
            unit="reqps",
            description="Traffic vs errors per service.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "p95 & p99 latency by service",
            (12, y, 12, 8),
            [
                prom_target(f"histogram_quantile(0.95, sum by (le, service_name) (rate({dur_sel}[$__rate_interval]))) / 1000", ref_id="A", legend="{{service_name}} p95"),
                prom_target(f"histogram_quantile(0.99, sum by (le, service_name) (rate({dur_sel}[$__rate_interval]))) / 1000", ref_id="B", legend="{{service_name}} p99"),
            ],
            unit="s",
            steps=LATENCY_STEPS,
            description="Tail latency comparison across services.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Outbound dependency failures (SPAN_KIND_CLIENT)",
            (0, y, 12, 8),
            [
                prom_target(
                    f'topk(8, sum by (service_name, span_name, server_address) (rate({s.metric_calls}{{service_name=~"$service", span_kind="SPAN_KIND_CLIENT", status_code="STATUS_CODE_ERROR"}}[$__rate_interval])))',
                    legend="{{service_name}} -> {{server_address}} ({{span_name}})",
                )
            ],
            unit="reqps",
            description="Failing downstream HTTP/DB/MCP calls.",
            no_value="No dependency failures",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Service graph edges (traffic & failed edges)",
            (12, y, 12, 8),
            [
                prom_target(service_edges(s), ref_id="A", legend="{{client}} -> {{server}}"),
                prom_target(service_edge_failures(s), ref_id="B", legend="{{client}} -> {{server}} (failed)"),
            ],
            unit="reqps",
            description="Service-to-service call rates and failures derived by OTel service_graph connector.",
        )
    )
    y += 8

    add(row_panel(nid, "Agent / LLM Reliability & Active Alerts", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "LLM & Tool execution latency p95",
            (0, y, 12, 8),
            [
                prom_target("histogram_quantile(0.95, sum by (le, gen_ai_request_model) (rate(gen_ai_client_inference_duration_seconds_bucket[$__rate_interval])))", ref_id="A", legend="LLM {{gen_ai_request_model}}"),
                prom_target("histogram_quantile(0.95, sum by (le, gen_ai_tool_name) (rate(gen_ai_execute_tool_duration_seconds_bucket[$__rate_interval])))", ref_id="B", legend="Tool {{gen_ai_tool_name}}"),
            ],
            unit="s",
            description="GenAI model inference & MCP/agent tool execution latency p95 (when an LLM/Kagent service is connected).",
            no_value="No GenAI telemetry yet",
        )
    )
    add(
        timeseries_panel(
            nid,
            "HTTP 429 rate limits & 5xx provider errors",
            (12, y, 12, 8),
            [
                prom_target(f'sum by (service_name) (rate({s.metric_calls}{{service_name=~"$service", http_response_status_code="429"}}[$__rate_interval]))', ref_id="A", legend="{{service_name}} 429/s"),
                prom_target(f'sum by (service_name) (rate({s.metric_calls}{{service_name=~"$service", http_response_status_code=~"5.."}}[$__rate_interval]))', ref_id="B", legend="{{service_name}} 5xx/s"),
            ],
            unit="reqps",
            description="Upstream API rate-limiting (429) and server 5xx error rates.",
            no_value="No 429/5xx errors",
        )
    )
    y += 8
    add(
        table_panel(
            nid,
            "Active firing & pending alerts",
            (0, y, 24, 7),
            [prom_target('ALERTS{alertstate=~"firing|pending"}', instant=True, format="table")],
            transformations=[
                _organize(["Time", "Value", "__name__", "slo"], {"alertname": "Alert", "alertstate": "State", "severity": "Severity", "service_name": "Service"}),
            ],
            description="Live Alertmanager/Prometheus rule state.",
            no_value="No firing or pending alerts",
        )
    )

    variables = [
        query_variable(
            "service",
            "Service",
            f'label_values({s.metric_calls}{{span_kind="SPAN_KIND_SERVER"}}, service_name)',
            multi=True,
            include_all=True,
        ),
        custom_variable("slo_target", "SLO %", ["99", "99.5", "99.9"], current="99"),
    ]
    return make_dashboard(
        "persona-sre",
        "Persona: Platform Engineers & SREs",
        panels,
        description="SRE persona view: availability, SLO burn rates, RED, dependency/tool bottlenecks, LLM latency, and active alerts.",
        tags=["persona", "sre", "slo", "otel"],
        variables=variables,
        links=_persona_links(s),
    )


# --------------------------------------------------------------------- 3. Product Managers
def build_persona_pm(s: Settings) -> dict[str, Any]:
    panels: list[dict[str, Any]] = []
    nid = 1

    def add(panel: dict[str, Any]) -> None:
        nonlocal nid
        panels.append(panel)
        nid += 1

    add(
        text_panel(
            nid,
            (0, 0, 24, 4),
            "**Persona: Product Managers** — Customer experience, order/task completion rates, feature adoption, user-facing latency, synthetic uptime, and AI/agent usage.\n\n"
            + _persona_nav_md(s),
        )
    )
    y = 4

    order_success_ratio = (
        "(sum(rate(checkout_orders_total{result=\"ok\"}[5m])) or vector(0)) "
        "/ (sum(rate(checkout_orders_total[5m])) > 0)"
    )
    overall_success_ratio = (
        f'1 - ((sum(rate({s.metric_calls}{{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}}[5m])) or vector(0)) '
        f'/ sum(rate({s.metric_calls}{{span_kind="SPAN_KIND_SERVER"}}[5m])))'
    )

    stats = [
        ("User Requests / s", f'sum(rate({s.metric_calls}{{span_kind="SPAN_KIND_SERVER"}}[$__rate_interval]))', False, "reqps", 2, GREEN, "Total user-facing requests per second."),
        ("Checkout Success %", order_success_ratio, False, "percentunit", 2, [("red", None), ("orange", 0.95), ("green", 0.99)], "Successful orders divided by total checkout attempts (5m)."),
        ("Orders Completed (1h)", 'sum(increase(checkout_orders_total{result="ok"}[1h])) or vector(0)', True, "short", 0, GREEN, "Completed orders in the past hour."),
        ("Overall Task Success", overall_success_ratio, False, "percentunit", 2, [("red", None), ("orange", 0.95), ("green", 0.99)], "Successful non-error requests across all services (5m)."),
        ("User Latency p95", f'histogram_quantile(0.95, sum by (le) (rate({s.metric_duration_bucket}{{span_kind="SPAN_KIND_SERVER"}}[$__rate_interval]))) / 1000', False, "s", 2, LATENCY_STEPS, "95th percentile response time experienced by users."),
        ("Synthetic Uptime (5m)", 'avg_over_time(probe_success{job="synthetic-health"}[5m])', False, "percentunit", 2, [("red", None), ("orange", 0.95), ("green", 0.99)], "Customer-visible endpoint availability."),
    ]
    for idx, (title, expr, instant, unit, dec, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (idx * 4, y, 4, 6),
                [prom_target(expr, instant=instant, range=not instant)],
                unit=unit,
                decimals=dec,
                steps=steps,
                description=desc,
                graph_mode="none" if instant else "area",
                max_value=1 if unit == "percentunit" else None,
                no_value="No data",
            )
        )
    y += 6

    add(row_panel(nid, "Product Adoption & Business Funnel", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Orders & Reservations by outcome (success vs failed)",
            (0, y, 12, 8),
            [
                prom_target("sum by (result) (rate(checkout_orders_total[$__rate_interval]))", ref_id="A", legend="orders: {{result}}"),
                prom_target("sum by (result) (rate(inventory_reservations_total[$__rate_interval]))", ref_id="B", legend="inventory: {{result}}"),
            ],
            unit="reqps",
            description="Tracks business funnel throughput and failures across checkout and inventory.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Feature / Endpoint usage (top 8 operations)",
            (12, y, 12, 8),
            [
                prom_target(f'topk(8, sum by (span_name) (rate({s.metric_calls}{{span_kind="SPAN_KIND_SERVER"}}[$__rate_interval])))', legend="{{span_name}}"),
            ],
            unit="reqps",
            description="Most frequently used endpoints/features.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "User-facing latency p95 by endpoint (top 8)",
            (0, y, 12, 8),
            [
                prom_target(f'topk(8, histogram_quantile(0.95, sum by (le, span_name) (rate({s.metric_duration_bucket}{{span_kind="SPAN_KIND_SERVER"}}[$__rate_interval]))) / 1000)', legend="{{span_name}}"),
            ],
            unit="s",
            steps=LATENCY_STEPS,
            description="Identifies slow user journeys.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Payment stage latency p95 (checkout.payment.duration)",
            (12, y, 12, 8),
            [
                prom_target("histogram_quantile(0.95, sum by (le) (rate(checkout_payment_duration_seconds_bucket[$__rate_interval])))", legend="payment p95"),
            ],
            unit="s",
            steps=LATENCY_STEPS,
            description="Time spent in checkout payment processing.",
        )
    )
    y += 8

    add(row_panel(nid, "AI / Agent Adoption & Response Quality", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "AI Agent & LLM usage (calls/run & tokens/min)",
            (0, y, 12, 8),
            [
                prom_target("sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 60 + sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 60", ref_id="A", legend="LLM tokens/min"),
                prom_target("histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_tool_calls_bucket[$__rate_interval])))", ref_id="B", legend="p95 tool calls/run"),
            ],
            unit="short",
            description="Agent engagement and token demand (populates when GenAI agents report telemetry).",
            no_value="No GenAI telemetry yet",
        )
    )
    add(
        logs_panel(
            nid,
            "Customer-impacting errors & AI guardrail events",
            (12, y, 12, 8),
            [loki_target('{service_name=~".+"} |~ "(payment failed|AGENT_LOOP|PROMPT_INJECTION|RAG_EMPTY|ERROR)"')],
            description="Shows user-facing failures and AI quality/guardrail blocks from Loki.",
        )
    )

    return make_dashboard(
        "persona-pm",
        "Persona: Product Managers",
        panels,
        description="PM persona view: task/order completion rate, feature usage, user-facing latency, synthetic uptime, and AI adoption.",
        tags=["persona", "pm", "product", "otel"],
        links=_persona_links(s),
    )


# --------------------------------------------------------------------- 4. Engineering Managers / Leadership
def build_persona_leadership(s: Settings) -> dict[str, Any]:
    panels: list[dict[str, Any]] = []
    nid = 1

    def add(panel: dict[str, Any]) -> None:
        nonlocal nid
        panels.append(panel)
        nid += 1

    add(
        text_panel(
            nid,
            (0, 0, 24, 4),
            "**Persona: Engineering Managers / Leadership** — Fleet-wide SLA compliance, incident load, SLO budget breaches, operational resource footprint, and LLM token/cost trends.\n\n"
            + _persona_nav_md(s),
        )
    )
    y = 4

    fleet_avail = (
        f'(1 - ((sum(rate({s.metric_calls}{{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}}[1h])) or vector(0)) '
        f'/ (sum(rate({s.metric_calls}{{span_kind="SPAN_KIND_SERVER"}}[1h])) > 0))) * 100'
    )
    tokens_per_min = (
        "(sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 60 or vector(0)) "
        "+ (sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 60 or vector(0))"
    )
    est_cost_hr = (
        f"(sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 3600 * {INPUT_COST_PER_TOKEN} or vector(0)) "
        f"+ (sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 3600 * {OUTPUT_COST_PER_TOKEN} or vector(0))"
    )

    stats = [
        ("Fleet Availability (1h)", fleet_avail, False, "percent", 3, [("red", None), ("orange", 99.0), ("green", 99.5)], "Aggregate fleet success rate over 1h."),
        ("Active Services", f'count(count by (service_name) ({s.metric_calls}{{span_kind="SPAN_KIND_SERVER"}})) or vector(0)', True, "none", 0, GREEN, "Services emitting server telemetry."),
        ("Services Over Burn", "count(service:slo_error_budget_burn5m > 1) or vector(0)", True, "none", 0, [("green", None), ("red", 1.0)], "Services consuming error budget faster than 1x."),
        ("Critical Alerts", 'count(ALERTS{alertstate="firing", severity="critical"}) or vector(0)', True, "none", 0, [("green", None), ("red", 1.0)], "Critical incidents currently firing."),
        ("LLM Tokens / min", tokens_per_min, False, "short", 0, GREEN, "Total input + output token rate across all AI agents."),
        ("Est. LLM Spend / hr", est_cost_hr, False, "currencyUSD", 4, GREEN, "Estimated hourly token spend ($0.15/1M in, $0.60/1M out baseline)."),
    ]
    for idx, (title, expr, instant, unit, dec, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (idx * 4, y, 4, 6),
                [prom_target(expr, instant=instant, range=not instant)],
                unit=unit,
                decimals=dec,
                steps=steps,
                description=desc,
                graph_mode="none" if instant else "area",
                max_value=100 if unit == "percent" else None,
                no_value="No data",
            )
        )
    y += 6

    add(row_panel(nid, "SLA Compliance & Incident Trends", y))
    y += 1
    service_link = data_link("Open Service 360", "/d/service-360?var-service=${__value.raw}&${__url_time_range}")
    add(
        table_panel(
            nid,
            "Service SLA scorecard (Req/s · Error ratio · p95 · Burn)",
            (0, y, 14, 9),
            [
                prom_target("service:span_calls:rate5m", ref_id="A", instant=True, format="table"),
                prom_target("service:span_error_ratio:ratio5m", ref_id="B", instant=True, format="table"),
                prom_target("service:span_latency_p95:seconds5m", ref_id="C", instant=True, format="table"),
                prom_target("service:slo_error_budget_burn5m", ref_id="D", instant=True, format="table"),
            ],
            transformations=[
                {"id": "merge", "options": {}},
                _organize(
                    ["Time"],
                    {"service_name": "Service", "Value #A": "Req/s", "Value #B": "Error ratio", "Value #C": "p95 (s)", "Value #D": "SLO burn (x)"},
                    {"Service": 0, "Req/s": 1, "Error ratio": 2, "p95 (s)": 3, "SLO burn (x)": 4},
                ),
                _sort_by("SLO burn (x)"),
            ],
            overrides=[
                {"matcher": {"id": "byName", "options": "Service"}, "properties": [{"id": "links", "value": [service_link]}]},
                {"matcher": {"id": "byName", "options": "Req/s"}, "properties": [{"id": "unit", "value": "reqps"}, {"id": "decimals", "value": 2}]},
                {"matcher": {"id": "byName", "options": "Error ratio"}, "properties": [{"id": "unit", "value": "percentunit"}, {"id": "decimals", "value": 2}]},
                {"matcher": {"id": "byName", "options": "p95 (s)"}, "properties": [{"id": "unit", "value": "s"}, {"id": "decimals", "value": 2}]},
                {"matcher": {"id": "byName", "options": "SLO burn (x)"}, "properties": [{"id": "decimals", "value": 2}]},
            ],
            description="Team/service SLA matrix from Prometheus recording rules.",
            no_value="No service data yet",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Active incidents over time by severity",
            (14, y, 10, 9),
            [prom_target('count by (severity) (ALERTS{alertstate="firing"})', legend="{{severity}}")],
            unit="none",
            draw_style="bars",
            stack=True,
            description="Firing alerts grouped by severity.",
            no_value="0 firing alerts",
        )
    )
    y += 9
    add(
        timeseries_panel(
            nid,
            "Availability % by service (5m)",
            (0, y, 12, 8),
            [prom_target("(1 - service:span_error_ratio:ratio5m) * 100", legend="{{service_name}}")],
            unit="percent",
            min_value=90,
            max_value=100,
            steps=[("red", None), ("orange", 99.0), ("green", 99.5)],
            description="Realized 5-minute availability vs 99% / 99.5% SLA targets.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "SLO error budget burn rate by service",
            (12, y, 12, 8),
            [prom_target("service:span_error_ratio:ratio5m / ((100 - $slo_target) / 100)", legend="{{service_name}}")],
            unit="short",
            steps=[("green", None), ("orange", 1.0), ("red", 6.0)],
            description="Burn rate against $slo_target (>1x drains budget early).",
        )
    )
    y += 8

    add(row_panel(nid, "Operational & AI Cost Drivers", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Token consumption by model (tokens/min)",
            (0, y, 12, 8),
            [
                prom_target("sum by (gen_ai_request_model) (rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 60", ref_id="A", legend="{{gen_ai_request_model}} input"),
                prom_target("sum by (gen_ai_request_model) (rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 60", ref_id="B", legend="{{gen_ai_request_model}} output"),
            ],
            unit="short",
            description="Tracks which models drive token usage and spend.",
            no_value="No GenAI token metrics yet",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Compute footprint — Container memory by service (top 8)",
            (12, y, 12, 8),
            [prom_target('topk(8, container_memory_usage_total_bytes{service_name=~".+"})', legend="{{service_name}}")],
            unit="bytes",
            description="Memory footprint per service for capacity & cost planning.",
        )
    )

    return make_dashboard(
        "persona-leadership",
        "Persona: Engineering Managers & Leadership",
        panels,
        description="Leadership persona view: SLA compliance, SLO budget breaches, incident volume, token costs, and resource footprint.",
        tags=["persona", "leadership", "slo", "cost"],
        variables=[custom_variable("slo_target", "SLO %", ["99", "99.5", "99.9"], current="99")],
        links=_persona_links(s),
    )


# --------------------------------------------------------------------- 5. Agentic & LLM Observability
def build_agentic_llm(s: Settings) -> dict[str, Any]:
    panels: list[dict[str, Any]] = []
    nid = 1

    def add(panel: dict[str, Any]) -> None:
        nonlocal nid
        panels.append(panel)
        nid += 1

    add(
        text_panel(
            nid,
            (0, 0, 24, 4),
            "**Agentic & LLM Observability (OTel GenAI + Kagent)** — Token consumption, cost, agent tool-call loops, LLM/tool p95 latency, HTTP 429s, guardrail codes (`AGENT_LOOP`, `PROMPT_INJECTION`, `RAG_EMPTY`), and GenAI trace waterfalls.\n\n"
            + _persona_nav_md(s),
        )
    )
    y = 4

    in_tpm = "sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 60 or vector(0)"
    out_tpm = "sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 60 or vector(0)"
    total_tpm = f"({in_tpm}) + ({out_tpm})"
    est_cost = (
        f"(sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 3600 * {INPUT_COST_PER_TOKEN} or vector(0)) "
        f"+ (sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 3600 * {OUTPUT_COST_PER_TOKEN} or vector(0))"
    )

    stats = [
        ("Tokens / min", total_tpm, False, "short", 0, [("green", None), ("orange", 6000), ("red", 8000)], "Total input + output tokens/min (red at 8k free-tier ceiling)."),
        ("Est. Cost / hr", est_cost, False, "currencyUSD", 4, GREEN, "Estimated LLM spend/hr ($0.15/1M in, $0.60/1M out)."),
        ("Tool Calls / Run p95", "histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_tool_calls_bucket[$__rate_interval])))", False, "short", 1, [("green", None), ("orange", 5), ("red", 10)], "Spikes indicate an AGENT_LOOP."),
        ("LLM Calls / Run p95", "histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_inference_calls_bucket[$__rate_interval])))", False, "short", 1, [("green", None), ("orange", 5), ("red", 10)], "LLM reasoning steps per request."),
        ("LLM Latency p95", "histogram_quantile(0.95, sum by (le) (rate(gen_ai_client_inference_duration_seconds_bucket[$__rate_interval])))", False, "s", 2, [("green", None), ("orange", 2.0), ("red", 5.0)], "95th percentile LLM provider response latency."),
        ("HTTP 429 / sec", f'sum(rate({s.metric_calls}{{http_response_status_code="429"}}[$__rate_interval])) or vector(0)', False, "reqps", 2, [("green", None), ("red", 0.01)], "LLM or downstream rate-limit responses."),
    ]
    for idx, (title, expr, instant, unit, dec, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (idx * 4, y, 4, 6),
                [prom_target(expr, instant=instant, range=not instant)],
                unit=unit,
                decimals=dec,
                steps=steps,
                description=desc,
                no_value="No GenAI data",
            )
        )
    y += 6

    add(row_panel(nid, "Token Consumption & Agent Execution", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "LLM tokens per minute (Input vs Output)",
            (0, y, 12, 8),
            [
                prom_target("sum(rate(gen_ai_client_inference_usage_input_tokens_total[$__rate_interval])) * 60", ref_id="A", legend="input tokens/min"),
                prom_target("sum(rate(gen_ai_client_inference_usage_output_tokens_total[$__rate_interval])) * 60", ref_id="B", legend="output tokens/min"),
                prom_target("sum by (gen_ai_token_type) (rate(gen_ai_client_token_usage_sum[$__rate_interval])) * 60", ref_id="C", legend="otel semconv {{gen_ai_token_type}}"),
            ],
            unit="short",
            steps=[("green", None), ("orange", 6000), ("red", 8000)],
            description="Supports both ADK/Kagent counters and standard OTel gen_ai.client.token.usage.",
            no_value="No GenAI token metrics yet",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Calls per agent run (p95 tool & LLM calls — loop detector)",
            (12, y, 12, 8),
            [
                prom_target("histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_tool_calls_bucket[$__rate_interval])))", ref_id="A", legend="tool calls (p95)"),
                prom_target("histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_inference_calls_bucket[$__rate_interval])))", ref_id="B", legend="LLM calls (p95)"),
            ],
            unit="short",
            description="Sudden jumps reveal runaway tool loops before token quota exhausts.",
            no_value="No agent run metrics yet",
        )
    )
    y += 8

    add(row_panel(nid, "LLM & Tool Latency", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "LLM inference latency p95 by model",
            (0, y, 12, 8),
            [
                prom_target("histogram_quantile(0.95, sum by (le, gen_ai_request_model) (rate(gen_ai_client_inference_duration_seconds_bucket[$__rate_interval])))", ref_id="A", legend="{{gen_ai_request_model}}"),
                prom_target("histogram_quantile(0.95, sum by (le, gen_ai_request_model) (rate(gen_ai_client_operation_duration_seconds_bucket[$__rate_interval])))", ref_id="B", legend="op {{gen_ai_request_model}}"),
            ],
            unit="s",
            steps=[("green", None), ("orange", 2.0), ("red", 5.0)],
            description="Model latency per provider/model name.",
            no_value="No LLM latency metrics yet",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Tool execution latency p95 by tool",
            (12, y, 12, 8),
            [
                prom_target("histogram_quantile(0.95, sum by (le, gen_ai_tool_name) (rate(gen_ai_execute_tool_duration_seconds_bucket[$__rate_interval])))", legend="{{gen_ai_tool_name}}"),
            ],
            unit="s",
            steps=[("green", None), ("orange", 0.8), ("red", 2.0)],
            description="Latency per MCP/agent tool (RAG search, DB, web search).",
            no_value="No tool latency metrics yet",
        )
    )
    y += 8

    add(row_panel(nid, "Guardrails, Security & Agent Traces", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Agent error & guardrail codes over time (Loki)",
            (0, y, 12, 8),
            [
                loki_target(
                    'sum by (code) (count_over_time({service_name=~".+"} |= "code=" | regexp "code=(?P<code>[A-Z_]+)" [1m]))',
                    legend_format="{{code}}",
                )
            ],
            draw_style="bars",
            stack=True,
            description="Tracks AGENT_LOOP, PROMPT_INJECTION, LLM_AUTH_FAILED, RAG_EMPTY, TOOL_UNREACHABLE.",
        )
    )
    add(
        table_panel(
            nid,
            "Agent & LLM traces (Tempo)",
            (12, y, 12, 8),
            [tempo_target('{ name =~ ".*(invoke_agent|generate_content|execute_tool|chat).*" }', limit=15)],
            description="Click any trace ID to inspect the LLM + MCP tool span waterfall.",
            no_value="No GenAI traces yet",
        )
    )
    y += 8
    add(
        logs_panel(
            nid,
            "Agent guardrail & LLM error log lines (click View trace)",
            (0, y, 24, 8),
            [loki_target('{service_name=~".+"} |~ "(code=(AGENT_LOOP|PROMPT_INJECTION|LLM_AUTH_FAILED|LLM_RATE_LIMITED|RAG_EMPTY|RAG_UNREACHABLE|TOOL_UNREACHABLE)|openai|gen_ai)"')],
            description="Structured agent/guardrail logs with trace_id correlation.",
        )
    )

    return make_dashboard(
        "agentic-llm",
        "Agentic & LLM Observability — GenAI / Kagent",
        panels,
        description="LLM & Kagent observability: token burn, cost, tool loops, LLM/tool p95, guardrails (AGENT_LOOP, PROMPT_INJECTION), and trace waterfalls.",
        tags=["genai", "llm", "kagent", "agentic", "otel"],
        links=_persona_links(s),
    )
