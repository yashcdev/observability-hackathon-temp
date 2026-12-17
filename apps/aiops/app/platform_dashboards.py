"""Static portfolio dashboards: platform overview, collector health, infrastructure,
synthetic monitoring, and SLO & alerts."""

from __future__ import annotations

from typing import Any

from .config import Settings
from .panels import (
    GREEN,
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
    LOKI_DS,
    PROM_DS,
    TEMPO_DS,
    availability_percent,
    error_ratio,
    error_rate_by_operation,
    latency_quantile,
    log_all_selector,
    log_error_selector,
    loki_target,
    prom_target,
    service_edges,
    tempo_target,
    throughput,
)

SEV_STEPS = [("green", None), ("orange", 0.01), ("red", 0.05)]
LATENCY_STEPS = [("green", None), ("orange", 0.8), ("red", 1.2)]


def _links(s: Settings) -> list[dict[str, Any]]:
    return [
        dashboard_link("Platform Overview", "/d/platform-overview"),
        dashboard_link("Service 360 (template)", "/d/service-360", include_vars=True),
        dashboard_link("Collector Health", "/d/collector-health"),
        dashboard_link("Infrastructure", "/d/infrastructure"),
        dashboard_link("Synthetic Monitoring", "/d/synthetic-monitoring"),
        dashboard_link("SLO & Alerts", "/d/slo-alerts"),
        dashboard_link("AIOps Console", s.public_aiops_url, target_blank=True),
    ]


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


# --------------------------------------------------------------------- Platform Overview
def build_platform_overview(s: Settings) -> dict[str, Any]:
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
            "**Audience: on-call engineers and demo reviewers** — is the platform healthy, which service needs attention, where do I drill down? "
            "Service metrics are derived from OpenTelemetry spans (span_metrics + service_graph), so any OTLP-instrumented app appears automatically.\n\n"
            f"[Service 360](/d/service-360) · [SLO & Alerts](/d/slo-alerts) · [Collector Health](/d/collector-health) · "
            f"[Infrastructure](/d/infrastructure) · [Synthetic Monitoring](/d/synthetic-monitoring) · [Agentic & LLM](/d/agentic-llm) · "
            f"Personas: [DevOps](/d/persona-devops) · [SRE](/d/persona-sre) · [PM](/d/persona-pm) · [Leadership](/d/persona-leadership) · "
            f"[AIOps Console]({s.public_aiops_url})",
        )
    )
    y = 4
    stats = [
        (
            "Services",
            'count(count by (service_name) (traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"})) or vector(0)',
            True,
            "none",
            0,
            GREEN,
            "Distinct service.name values with server spans in the last 5 minutes. New OTel-instrumented services appear automatically.",
        ),
        (
            "Req/s",
            'sum(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))',
            False,
            "reqps",
            2,
            GREEN,
            "Server spans per second across all services.",
        ),
        (
            "Error rate",
            '(sum(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[$__rate_interval])) or vector(0)) / sum(rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))',
            False,
            "percentunit",
            2,
            SEV_STEPS,
            "Failed server spans divided by all server spans. Thresholds: 1% warning, 5% critical — aligned with alert rules.",
        ),
        (
            "p95",
            'histogram_quantile(0.95, sum by (le) (rate(traces_span_metrics_duration_milliseconds_bucket{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))) / 1000',
            False,
            "s",
            2,
            LATENCY_STEPS,
            "95th percentile server-span latency across all services (converted from ms to seconds).",
        ),
        (
            "Alerts",
            'count(ALERTS{alertstate="firing", severity="critical"}) or vector(0)',
            True,
            "none",
            0,
            [("green", None), ("red", 1.0)],
            "Critical-severity alerts currently firing (severity=critical). Open SLO & Alerts to see all firing and pending rules.",
        ),
        (
            "Synthetic",
            'avg(probe_success{job="synthetic-health"})',
            False,
            "percentunit",
            2,
            [("red", None), ("orange", 0.8), ("green", 0.99)],
            "Average success ratio of inside-out Blackbox health probes for the platform and demo services.",
        ),
    ]
    for index, (title, expr, instant, unit, decimals, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (index * 4, y, 4, 6),
                [prom_target(expr, instant=instant, range=not instant)],
                unit=unit,
                decimals=decimals,
                steps=steps,
                description=desc,
                graph_mode="none" if instant else "area",
                max_value=1 if unit == "percentunit" else None,
                no_value="No data",
            )
        )
    y += 6

    add(row_panel(nid, "Service health matrix", y))
    y += 1
    service_link = data_link(
        "Open Service 360",
        "/d/service-360?var-service=${__value.raw}&var-environment=$environment&${__url_time_range}",
    )
    add(
        table_panel(
            nid,
            "Service health matrix — click a service to open Service 360",
            (0, y, 16, 10),
            [
                prom_target(
                    'sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))',
                    ref_id="A",
                    instant=True,
                    format="table",
                ),
                prom_target(
                    '(sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[$__rate_interval])) or 0 * sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))) / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))',
                    ref_id="B",
                    instant=True,
                    format="table",
                ),
                prom_target(
                    'histogram_quantile(0.95, sum by (le, service_name) (rate(traces_span_metrics_duration_milliseconds_bucket{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))) / 1000',
                    ref_id="C",
                    instant=True,
                    format="table",
                ),
            ],
            transformations=[
                {"id": "merge", "options": {}},
                _organize(
                    ["Time"],
                    {
                        "service_name": "Service",
                        "Value #A": "Rate (req/s)",
                        "Value #B": "Error ratio",
                        "Value #C": "p95",
                    },
                    {"Service": 0, "Rate (req/s)": 1, "Error ratio": 2, "p95": 3},
                ),
                _sort_by("Rate (req/s)"),
            ],
            overrides=[
                {
                    "matcher": {"id": "byName", "options": "Service"},
                    "properties": [{"id": "links", "value": [service_link]}],
                },
                {
                    "matcher": {"id": "byName", "options": "Rate (req/s)"},
                    "properties": [
                        {"id": "unit", "value": "reqps"},
                        {"id": "decimals", "value": 2},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "Error ratio"},
                    "properties": [
                        {"id": "unit", "value": "percentunit"},
                        {"id": "decimals", "value": 2},
                        {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in SEV_STEPS]}},
                        {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "p95"},
                    "properties": [
                        {"id": "unit", "value": "s"},
                        {"id": "decimals", "value": 2},
                        {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in LATENCY_STEPS]}},
                        {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                    ],
                },
            ],
            description="Per-service RED from the span_metrics connector. Rate is server spans/sec; error ratio uses status_code=STATUS_CODE_ERROR; p95 is in seconds. Click a Service cell to drill into Service 360 with time range preserved.",
            no_value="No services reporting spans yet",
        )
    )
    add(
        table_panel(
            nid,
            "Firing alerts",
            (16, y, 8, 10),
            [prom_target('ALERTS{alertstate="firing"}', instant=True, format="table")],
            transformations=[
                _organize(
                    ["Time", "Value", "__name__", "alertstate", "slo"],
                    {
                        "alertname": "Alert",
                        "severity": "Severity",
                        "service_name": "Service",
                    },
                    {"Alert": 0, "Severity": 1, "Service": 2},
                ),
                _sort_by("Alert", desc=False),
            ],
            overrides=[
                {
                    "matcher": {"id": "byName", "options": "Service"},
                    "properties": [
                        {
                            "id": "links",
                            "value": [
                                data_link(
                                    "Open Service 360",
                                    "/d/service-360?var-service=${__value.raw}&${__url_time_range}",
                                )
                            ],
                        }
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "Severity"},
                    "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}],
                },
            ],
            description="Currently firing alerts evaluated by Prometheus. Alertmanager groups and routes them to the AIOps webhook; see SLO & Alerts for thresholds and the runbook.",
            no_value="No firing alerts",
        )
    )
    y += 10

    add(row_panel(nid, "Traffic, errors & latency — all services", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Request rate by service (top 8)",
            (0, y, 8, 8),
            [
                prom_target(
                    'topk(8, sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval])))',
                    legend="{{service_name}}",
                )
            ],
            unit="reqps",
            description="Server spans per second by service. Top 8 by current rate.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Error ratio by service",
            (8, y, 8, 8),
            [
                prom_target(
                    'sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[$__rate_interval])) / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))',
                    legend="{{service_name}}",
                )
            ],
            unit="percentunit",
            steps=SEV_STEPS,
            max_value=1,
            description="Failed server spans / all server spans per service. Thresholds: 1% warning, 5% critical.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "p95 latency by service",
            (16, y, 8, 8),
            [
                prom_target(
                    'topk(8, histogram_quantile(0.95, sum by (le, service_name) (rate(traces_span_metrics_duration_milliseconds_bucket{span_kind="SPAN_KIND_SERVER"}[$__rate_interval]))) / 1000)',
                    legend="{{service_name}}",
                )
            ],
            unit="s",
            steps=LATENCY_STEPS,
            description="95th percentile server-span latency in seconds per service. Use Service 360 to split by operation.",
        )
    )
    y += 8

    add(row_panel(nid, "Dependencies, synthetic checks & failed traces", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Service graph — request rate by edge",
            (0, y, 12, 8),
            [prom_target(service_edges(s), legend="{{client}} → {{server}}")],
            unit="reqps",
            description="Request rate between services and virtual nodes (databases, queues, external peers) from the service_graph connector. Edges appear automatically for any instrumented client/server span pair.",
        )
    )
    add(
        table_panel(
            nid,
            "Synthetic checks — latest result",
            (12, y, 12, 8),
            [prom_target('probe_success{job=~"synthetic-health|synthetic-external"}', instant=True, format="table")],
            transformations=[
                _organize(
                    ["Time", "check", "__name__", "job"],
                    {"service_name": "Service", "instance": "Target", "Value": "Result"},
                    {"Service": 0, "Target": 1, "Result": 2},
                ),
                _sort_by("Service", desc=False),
            ],
            overrides=[
                {
                    "matcher": {"id": "byName", "options": "Result"},
                    "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}],
                }
            ],
            mappings=value_mappings({"1": ("UP", "green"), "0": ("DOWN", "red")}),
            description="Latest Blackbox synthetic probe result for platform health endpoints and any external targets in configs/prometheus/targets/external.yml. 1 = UP, 0 = DOWN.",
        )
    )
    y += 8
    add(
        table_panel(
            nid,
            "Recent failed traces across all services (Tempo)",
            (0, y, 24, 9),
            [tempo_target("{ status = error }", limit=10)],
            description="TraceQL: { status = error }. Newest failed traces across services; click a row to inspect the waterfall and failing span.",
            no_value="No failed traces in range",
        )
    )
    y += 9

    return make_dashboard(
        "platform-overview",
        "OTel Platform Overview",
        panels,
        description="Fleet-wide golden signals for every OTel-instrumented service, with synthetic checks, firing alerts, service graph, and failed traces.",
        tags=["otel", "platform", "overview", "golden-signals"],
        variables=[
            query_variable(
                "environment",
                "Environment",
                "label_values(traces_span_metrics_calls_total, deployment_environment_name)",
                include_all=True,
                all_value=".*",
                description="Global environment filter (deployment.environment.name).",
            )
        ],
        links=_links(s),
        refresh="30s",
    )


# --------------------------------------------------------------------- Collector Health
def build_collector_health(s: Settings) -> dict[str, Any]:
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
            "**Audience: platform/SRE on-call** — is the OTLP gateway accepting, processing, and delivering telemetry without loss? "
            "Watch accepted vs sent rates, refusals, exporter queues, and Collector resources. Alerts: `CollectorMetricsEndpointDown`, "
            "`CollectorExporterQueueNearCapacity`, `CollectorExporterDroppingData`, `CollectorRefusingTelemetry`.\n\n"
            "[Alertmanager](http://localhost:9093) · [Prometheus targets](http://localhost:9090/targets)",
        )
    )
    y = 4
    add(
        stat_panel(
            nid,
            "Metrics :8889",
            (0, y, 4, 6),
            [prom_target('up{job="otel-collector-metrics"}', instant=True)],
            mappings=value_mappings({"1": ("UP", "green"), "0": ("DOWN", "red")}),
            decimals=0,
            graph_mode="none",
            description="Prometheus scrape health of the Collector's Prometheus exporter (app metrics + span_metrics + service_graph + host/container metrics).",
            no_value="No data",
        )
    )
    add(
        stat_panel(
            nid,
            "Internal :8888",
            (4, y, 4, 6),
            [prom_target('up{job="otel-collector-internal"}', instant=True)],
            mappings=value_mappings({"1": ("UP", "green"), "0": ("DOWN", "red")}),
            decimals=0,
            graph_mode="none",
            description="Prometheus scrape health of Collector self-metrics (queues, refusals, drops, process memory).",
            no_value="No data",
        )
    )
    add(
        stat_panel(
            nid,
            "Uptime",
            (8, y, 4, 6),
            [prom_target("otelcol_process_uptime")],
            unit="s",
            decimals=0,
            description="Process uptime of the OTel Collector (restarts reset this baseline and flush in-memory state).",
        )
    )
    add(
        stat_panel(
            nid,
            "Memory RSS",
            (12, y, 4, 6),
            [prom_target("otelcol_process_memory_rss")],
            unit="bytes",
            steps=[("green", None), ("orange", 367001600), ("red", 471859200)],
            description="Collector process RSS. Container limit is 512 MiB and memory_limiter refuses data at 400 MiB (320 soft + 80 spike).",
        )
    )
    add(
        stat_panel(
            nid,
            "Queue peak",
            (16, y, 4, 6),
            [prom_target("max(otelcol_exporter_queue_size / (otelcol_exporter_queue_capacity > 0))")],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.5), ("red", 0.8)],
            max_value=1,
            decimals=2,
            description="Highest queue utilization across exporters. Persistent >80% means the downstream backend (Tempo/Loki) is slow or unavailable and data will eventually drop.",
            no_value="No exporters",
        )
    )
    add(
        stat_panel(
            nid,
            "Graph edges",
            (20, y, 4, 6),
            [prom_target("otelcol_connector_servicegraph_total_edges")],
            decimals=0,
            description="Edges currently tracked by the service_graph connector's in-memory store (TTL 2s, max 5000).",
            no_value="No data",
        )
    )
    y += 6

    add(row_panel(nid, "Throughput — accepted vs sent", y))
    y += 1
    for index, (title, signal) in enumerate(
        [("Spans per second", "spans"), ("Log records per second", "log_records"), ("Metric points per second", "metric_points")]
    ):
        x = (index % 2) * 12
        yy = y + (index // 2) * 8
        add(
            timeseries_panel(
                nid,
                title,
                (x, yy, 12, 8),
                [
                    prom_target(
                        f"sum by (receiver) (rate(otelcol_receiver_accepted_{signal}[$__rate_interval]))",
                        ref_id="A",
                        legend="accepted · {{receiver}}",
                    ),
                    prom_target(
                        f"sum by (exporter) (rate(otelcol_exporter_sent_{signal}[$__rate_interval]))",
                        ref_id="B",
                        legend="sent · {{exporter}}",
                    ),
                ],
                unit="ops",
                description=f"Accepted vs sent {signal.replace('_', ' ')} per second. A widening gap between accepted and sent indicates retries, backlog, or dropped data — check refused/dropped and queue panels.",
            )
        )
    # Failure panel next to metric points
    add(
        timeseries_panel(
            nid,
            "Refused, failed & dropped telemetry",
            (12, y + 8, 12, 8),
            [
                prom_target(
                    'sum by (__name__, receiver, exporter) (rate({__name__=~"otelcol_receiver_refused_.*|otelcol_exporter_send_failed_.*|otelcol_exporter_enqueue_failed_.*", job="otel-collector-internal"}[$__rate_interval]))',
                    legend="{{__name__}}",
                )
            ],
            unit="ops",
            steps=[("green", None), ("red", 0.0001)],
            description="Refused receiver items, failed exporter sends, and queue enqueue failures per second. No lines = no failures in range. Any sustained value above zero is alert-worthy (CollectorRefusingTelemetry / CollectorExporterDroppingData).",
            no_value="No failures in range",
        )
    )
    y += 16

    add(row_panel(nid, "Exporter queues (Tempo & Loki)", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Exporter queue utilization",
            (0, y, 12, 8),
            [
                prom_target(
                    "otelcol_exporter_queue_size / (otelcol_exporter_queue_capacity > 0)",
                    legend="{{exporter}} · {{data_type}}",
                )
            ],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.5), ("red", 0.8)],
            max_value=1,
            description="Queue utilization per exporter and signal. Persistent growth means Tempo/Loki cannot keep up or is unreachable; the exporter retries with exponential backoff.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Exporter queue size (items)",
            (12, y, 12, 8),
            [prom_target("otelcol_exporter_queue_size", legend="{{exporter}} · {{data_type}}")],
            unit="short",
            description="Items waiting in each exporter queue (capacity 50,000, persisted on the otelcol-queue volume across Collector restarts).",
        )
    )
    y += 8

    add(row_panel(nid, "Collector resources & service graph", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Collector CPU (cores)",
            (0, y, 12, 8),
            [prom_target("sum(rate(otelcol_process_cpu_seconds[$__rate_interval]))", legend="cpu cores")],
            unit="short",
            show_legend=False,
            description="CPU cores consumed by the Collector process. Container CPU limit is 1.0 core.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Collector memory",
            (12, y, 12, 8),
            [
                prom_target("otelcol_process_memory_rss", ref_id="A", legend="RSS"),
                prom_target("otelcol_process_runtime_heap_alloc_bytes", ref_id="B", legend="Go heap alloc"),
                prom_target("otelcol_process_runtime_total_sys_memory_bytes", ref_id="C", legend="Go sys memory"),
            ],
            unit="bytes",
            description="RSS and Go runtime memory. memory_limiter starts refusing data at 400 MiB; container limit is 512 MiB.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Service graph — tracked and expired edges per second",
            (0, y, 12, 8),
            [
                prom_target("otelcol_connector_servicegraph_total_edges", ref_id="A", legend="edges tracked"),
                prom_target("rate(otelcol_connector_servicegraph_expired_edges[$__rate_interval])", ref_id="B", legend="expired edges/s"),
            ],
            description="service_graph connector memory-store activity. A high expiration rate is expected when client spans have no matching server span within the 2s TTL (e.g., external or uninstrumented dependencies).",
        )
    )
    add(
        table_panel(
            nid,
            "Observability backends — scrape health",
            (12, y, 12, 8),
            [
                prom_target(
                    'up{job=~"loki|tempo|prometheus|alertmanager|blackbox|otel-collector.*"}',
                    instant=True,
                    format="table",
                )
            ],
            transformations=[
                _organize(
                    ["Time", "__name__"],
                    {"job": "Job", "instance": "Target", "Value": "State"},
                    {"Job": 0, "Target": 1, "State": 2},
                ),
                _sort_by("Job", desc=False),
            ],
            mappings=value_mappings({"1": ("UP", "green"), "0": ("DOWN", "red")}),
            overrides=[
                {
                    "matcher": {"id": "byName", "options": "State"},
                    "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}],
                }
            ],
            description="Prometheus `up` for each observability backend and Collector scrape target. `ObservabilityBackendDown` / `CollectorMetricsEndpointDown` alerts page on the same signal.",
        )
    )
    y += 8

    return make_dashboard(
        "collector-health",
        "OTel Collector Health",
        panels,
        description="Pipeline health for the OTel Collector gateway: accepted/sent telemetry, refusals, exporter queues, memory/CPU, service graph, and backend scrape health.",
        tags=["otel", "collector", "platform-health"],
        links=_links(s),
        refresh="30s",
    )


# --------------------------------------------------------------------- Infrastructure
def build_infrastructure(s: Settings) -> dict[str, Any]:
    panels: list[dict[str, Any]] = []
    nid = 1

    def add(panel: dict[str, Any]) -> None:
        nonlocal nid
        panels.append(panel)
        nid += 1

    host_cpu_util = (
        '1 - sum(rate(system_cpu_time_seconds_total{service_name="", state="idle"}[$__rate_interval])) '
        '/ sum(rate(system_cpu_time_seconds_total{service_name=""}[$__rate_interval]))'
    )
    host_mem_ratio = (
        'sum(system_memory_usage_bytes{service_name="", state="used"}) '
        '/ sum(system_memory_usage_bytes{service_name=""})'
    )
    add(
        text_panel(
            nid,
            (0, 0, 24, 4),
            "**Audience: platform/SRE on-call** — USE view (Utilization, Saturation, Errors) for the Docker host and every container, including "
            "uninstrumented workloads. Data comes from the Collector `host_metrics` and `docker_stats` receivers; Compose labels map containers to `service_name`. "
            "Host metrics describe the Docker Linux VM (mount `/hostfs` and set `root_path` in production).\n\n"
            "[Collector Health](/d/collector-health) · [Platform Overview](/d/platform-overview)",
        )
    )
    y = 4
    stats = [
        (
            "Host CPU",
            host_cpu_util,
            "percentunit",
            [("green", None), ("orange", 0.7), ("red", 0.9)],
            2,
            "Host CPU busy ratio: 1 − idle/total across all states (host_metrics receiver, host series only).",
        ),
        (
            "Host memory",
            host_mem_ratio,
            "percentunit",
            [("green", None), ("orange", 0.8), ("red", 0.9)],
            2,
            "Used host memory divided by the sum of memory states reported by host_metrics.",
        ),
        (
            "Load 1m",
            'max(system_cpu_load_average_1m{service_name=""})',
            "none",
            None,
            2,
            "1-minute load average from host_metrics. Compare with system_cpu_logical_count (12 logical CPUs in the demo environment).",
        ),
        (
            "Containers",
            'count(container_cpu_utilization_ratio{service_name=~".+"})',
            "none",
            None,
            0,
            "Containers with Compose service labels seen by the docker_stats receiver. Uninstrumented apps are covered automatically.",
        ),
        (
            "Targets up",
            'sum(up{job=~"loki|tempo|prometheus|alertmanager|blackbox|otel-collector.*"}) / count(up{job=~"loki|tempo|prometheus|alertmanager|blackbox|otel-collector.*"})',
            "percentunit",
            [("orange", None), ("green", 1.0)],
            2,
            "Fraction of observability backend scrape targets that are UP. Below 100% means part of the monitoring stack is unavailable.",
        ),
        (
            "Free memory",
            'sum(system_memory_usage_bytes{service_name="", state="free"})',
            "bytes",
            [("red", None), ("orange", 536870912), ("green", 1073741824)],
            None,
            "Host memory currently free. Sustained values below 512 MiB alongside rising `used`/paging indicate memory pressure.",
        ),
    ]
    for index, (title, expr, unit, steps, decimals, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (index * 4, y, 4, 6),
                [prom_target(expr)],
                unit=unit,
                steps=steps,
                decimals=decimals,
                max_value=1 if unit == "percentunit" else None,
                description=desc,
                no_value="No data",
            )
        )
    y += 6

    add(row_panel(nid, "Containers — docker_stats receiver", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Container CPU utilization by service",
            (0, y, 12, 8),
            [
                prom_target(
                    'topk(10, container_cpu_utilization_ratio{service_name=~".+"})',
                    legend="{{service_name}}",
                )
            ],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.7), ("red", 0.9)],
            description="CPU utilization per container (0–1 of one CPU, can exceed 1 on multi-core busy services). Label `service_name` is mapped from the Compose service label.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Container memory usage by service",
            (12, y, 12, 8),
            [
                prom_target(
                    'topk(10, container_memory_usage_total_bytes{service_name=~".+"})',
                    legend="{{service_name}}",
                )
            ],
            unit="bytes",
            description="Memory usage per container. Top 10 by current usage. Compare against memory limits configured in docker-compose.yml.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Container memory % of limit",
            (0, y, 12, 8),
            [
                prom_target(
                    'topk(10, container_memory_percent_ratio{service_name=~".+"})',
                    legend="{{service_name}}",
                )
            ],
            unit="percent",
            steps=[("green", None), ("orange", 70), ("red", 90)],
            max_value=100,
            description="Container memory as a percentage of its limit (docker_stats container.memory.percent). Approaching the limit risks OOM kills and restarts.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Container network throughput",
            (12, y, 12, 8),
            [
                prom_target(
                    'topk(8, sum by (service_name) (rate(container_network_io_usage_rx_bytes_total{service_name=~".+"}[$__rate_interval])))',
                    ref_id="A",
                    legend="{{service_name}} rx",
                ),
                prom_target(
                    'topk(8, sum by (service_name) (rate(container_network_io_usage_tx_bytes_total{service_name=~".+"}[$__rate_interval])))',
                    ref_id="B",
                    legend="{{service_name}} tx",
                ),
            ],
            unit="Bps",
            description="Container network receive/transmit bytes per second. Unexpected spikes often accompany retry storms or large payloads.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Container block I/O",
            (0, y, 12, 8),
            [
                prom_target(
                    'topk(10, sum by (service_name, operation) (rate(container_blockio_io_service_bytes_recursive_total{service_name=~".+"}[$__rate_interval])))',
                    legend="{{service_name}} {{operation}}",
                )
            ],
            unit="Bps",
            description="Block device bytes read/written per second by container. High read/write rates with rising latency can indicate disk saturation.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Container network drops",
            (12, y, 12, 8),
            [
                prom_target(
                    'sum by (service_name) (rate(container_network_io_usage_rx_dropped_total{service_name=~".+"}[$__rate_interval]))',
                    ref_id="A",
                    legend="{{service_name}} rx dropped",
                ),
                prom_target(
                    'sum by (service_name) (rate(container_network_io_usage_tx_dropped_total{service_name=~".+"}[$__rate_interval]))',
                    ref_id="B",
                    legend="{{service_name}} tx dropped",
                ),
            ],
            unit="ops",
            description="Dropped network packets per second per container. Non-zero sustained values indicate saturation or interface limits.",
        )
    )
    y += 8

    add(row_panel(nid, "Host — host_metrics receiver (Docker Linux VM)", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Host CPU utilization",
            (0, y, 12, 8),
            [prom_target(host_cpu_util, legend="host CPU")],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.7), ("red", 0.9)],
            max_value=1,
            show_legend=False,
            description="Host CPU utilization over time: 1 − idle/total. Host series are selected with service_name=\"\" so per-process app metrics do not double count.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Host CPU time by state (normalized)",
            (12, y, 12, 8),
            [
                prom_target(
                    'sum by (state) (rate(system_cpu_time_seconds_total{service_name=""}[$__rate_interval])) / max(system_cpu_logical_count{service_name=""})',
                    legend="{{state}}",
                )
            ],
            unit="percentunit",
            max_value=1,
            description="CPU time per second by state, normalized by logical CPU count (0–1 of total capacity). User+system rising while idle falls = CPU pressure.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Host memory by state",
            (0, y, 12, 8),
            [
                prom_target(
                    'sum by (state) (system_memory_usage_bytes{service_name=""})',
                    legend="{{state}}",
                )
            ],
            unit="bytes",
            description="Host memory by state (used/free/cached/buffered/slab). Rising used memory with falling cached memory is normal pressure; used+near-total is saturation.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Host disk throughput",
            (12, y, 12, 8),
            [
                prom_target(
                    'topk(8, sum by (device, direction) (rate(system_disk_io_bytes_total{service_name="", device!~"loop.*|ram.*|sr.*"}[$__rate_interval])))',
                    legend="{{device}} {{direction}}",
                )
            ],
            unit="Bps",
            description="Disk bytes read/written per second by device (loop/ram devices excluded).",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Host network throughput",
            (0, y, 12, 8),
            [
                prom_target(
                    'sum by (direction) (rate(system_network_io_bytes_total{service_name="", device!~"lo"}[$__rate_interval]))',
                    legend="{{direction}}",
                )
            ],
            unit="Bps",
            description="Host network bytes per second by direction (loopback excluded).",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Host network errors & drops",
            (12, y, 12, 8),
            [
                prom_target('sum(rate(system_network_errors_total{service_name="", device!~"lo"}[$__rate_interval]))', ref_id="A", legend="receive + transmit errors/s"),
                prom_target('sum(rate(system_network_dropped_total{service_name="", device!~"lo"}[$__rate_interval]))', ref_id="B", legend="receive + transmit drops/s"),
            ],
            unit="ops",
            description="Host network errors and dropped packets per second (loopback excluded). Any sustained non-zero rate warrants investigation.",
        )
    )
    y += 8

    add(row_panel(nid, "Scrape targets", y))
    y += 1
    add(
        table_panel(
            nid,
            "Platform scrape targets",
            (0, y, 24, 8),
            [
                prom_target(
                    'up{job=~"loki|tempo|prometheus|alertmanager|blackbox|otel-collector.*"}',
                    instant=True,
                    format="table",
                )
            ],
            transformations=[
                _organize(
                    ["Time", "__name__"],
                    {"job": "Job", "instance": "Target", "Value": "State"},
                    {"Job": 0, "Target": 1, "State": 2},
                ),
                _sort_by("Job", desc=False),
            ],
            mappings=value_mappings({"1": ("UP", "green"), "0": ("DOWN", "red")}),
            overrides=[
                {
                    "matcher": {"id": "byName", "options": "State"},
                    "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}],
                }
            ],
            description="Prometheus target health for backend services and the Collector. Synthetic probe failures are on the Synthetic Monitoring dashboard.",
        )
    )
    y += 8

    return make_dashboard(
        "infrastructure",
        "Infrastructure — Docker & Host (USE)",
        panels,
        description="Utilization, saturation and errors for the Docker host and all containers, including uninstrumented workloads, from OTel host_metrics and docker_stats receivers.",
        tags=["otel", "infrastructure", "use", "docker"],
        links=_links(s),
        refresh="30s",
    )


# --------------------------------------------------------------------- Synthetic Monitoring
def build_synthetic_monitoring(s: Settings) -> dict[str, Any]:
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
            "**Audience: on-call / SRE** — can users reach each service from outside, and how fast is it? Blackbox probes health endpoints inside the "
            "Compose network; add public URLs to `configs/prometheus/targets/external.yml` (hot-reloaded via `file_sd`) for user-facing checks.\n\n"
            "Probes are independent of application telemetry: compare failing checks with server-side RED on [Service 360](/d/service-360) to separate "
            "networking/DNS/TLS problems from application errors.",
        )
    )
    y = 4
    svc_filter = 'service_name=~"$service"'
    stats = [
        (
            "Checks passing now",
            f'avg(probe_success{{job=~"synthetic-health|synthetic-external", {svc_filter}}})',
            "percentunit",
            2,
            [("red", None), ("orange", 0.8), ("green", 0.99)],
            "Share of configured synthetic checks that succeeded on the latest probe run.",
        ),
        (
            "Failing checks",
            f'count(probe_success{{job=~"synthetic.*", {svc_filter}}} == 0) or vector(0)',
            "none",
            0,
            [("green", None), ("red", 1.0)],
            "Number of checks whose latest result is DOWN (probe_success = 0).",
        ),
        (
            "Checks configured",
            f'count(probe_success{{job=~"synthetic.*", {svc_filter}}})',
            "none",
            0,
            None,
            "Number of active Blackbox probe targets matching the selected service(s).",
        ),
        (
            "Slowest probe duration",
            f'max(probe_duration_seconds{{job=~"synthetic.*", {svc_filter}}})',
            "s",
            2,
            [("green", None), ("orange", 1.0), ("red", 3.0)],
            "Longest current probe duration. Blackbox timeout is 4s; alert synthetic-external targets that approach it.",
        ),
    ]
    for index, (title, expr, unit, decimals, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (index * 6, y, 6, 6),
                [prom_target(expr, instant=title in ("Failing checks", "Checks configured"), range=title not in ("Failing checks", "Checks configured"))],
                unit=unit,
                decimals=decimals,
                steps=steps,
                max_value=1 if unit == "percentunit" else None,
                description=desc,
                graph_mode="none" if title in ("Failing checks", "Checks configured") else "area",
                no_value="No checks",
            )
        )
    y += 6

    add(row_panel(nid, "Current status", y))
    y += 1
    add(
        table_panel(
            nid,
            "Synthetic check results — click a Service to open Service 360",
            (0, y, 24, 8),
            [
                prom_target(
                    f'probe_success{{job=~"synthetic-health|synthetic-external", {svc_filter}}}',
                    instant=True,
                    format="table",
                )
            ],
            transformations=[
                _organize(
                    ["Time", "check", "__name__", "job"],
                    {
                        "service_name": "Service",
                        "instance": "Target",
                        "Value": "Result",
                    },
                    {"Service": 0, "Target": 1, "Result": 2},
                ),
                _sort_by("Service", desc=False),
            ],
            mappings=value_mappings({"1": ("UP", "green"), "0": ("DOWN", "red")}),
            overrides=[
                {
                    "matcher": {"id": "byName", "options": "Service"},
                    "properties": [
                        {
                            "id": "links",
                            "value": [
                                data_link(
                                    "Open Service 360",
                                    "/d/service-360?var-service=${__value.raw}&${__url_time_range}",
                                )
                            ],
                        }
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "Result"},
                    "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}],
                },
            ],
            description="Latest Blackbox probe per target. `synthetic-health` covers the platform's own health endpoints; `synthetic-external` covers URLs added to configs/prometheus/targets/external.yml.",
            no_value="No synthetic targets",
        )
    )
    y += 8

    add(row_panel(nid, "Availability & latency over time", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Probe success (1 = UP, 0 = DOWN)",
            (0, y, 12, 8),
            [
                prom_target(
                    f'probe_success{{job=~"synthetic-health|synthetic-external", {svc_filter}}}',
                    legend="{{service_name}}",
                )
            ],
            unit="none",
            min_value=0,
            max_value=1,
            steps=[("red", None), ("green", 1.0)],
            description="Latest probe success per service over time. One line per service/target. Dips to 0 explain SyntheticProbeFailing alerts.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Probe duration",
            (12, y, 12, 8),
            [
                prom_target(
                    f'probe_duration_seconds{{job=~"synthetic.*", {svc_filter}}}',
                    legend="{{service_name}}",
                )
            ],
            unit="s",
            steps=[("green", None), ("orange", 1.0), ("red", 3.0)],
            description="Total probe duration per check (seconds), including DNS, connect, TLS, request, and response. Blackbox timeout is 4s.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "HTTP status code returned",
            (0, y, 12, 8),
            [
                prom_target(
                    f'probe_http_status_code{{job=~"synthetic.*", {svc_filter}}}',
                    legend="{{service_name}}",
                )
            ],
            unit="none",
            description="HTTP status code observed by the probe. 0 usually means connection/DNS/TLS failure or timeout; 5xx means the endpoint is reachable but failing.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "HTTP probe phase breakdown",
            (12, y, 12, 8),
            [
                prom_target(
                    f'probe_http_duration_seconds{{job=~"synthetic.*", {svc_filter}}}',
                    legend="{{service_name}} · {{phase}}",
                )
            ],
            unit="s",
            stack=True,
            fill=30,
            show_legend=False,
            description="Duration per HTTP probe phase (resolve, connect, tls, processing, transfer). Stacked to show where probe latency accumulates; hover for per-service breakdown.",
        )
    )
    y += 8

    return make_dashboard(
        "synthetic-monitoring",
        "Synthetic Monitoring — Blackbox Probes",
        panels,
        description="Outside-in HTTP availability, latency, status codes, and phase breakdown for platform and external targets.",
        tags=["otel", "synthetic", "blackbox", "slo"],
        variables=[
            query_variable(
                "service",
                "Service",
                "label_values(probe_success, service_name)",
                include_all=True,
                all_value=".*",
                description="Filter synthetic checks by service_name (derived from the probed URL host).",
            )
        ],
        links=_links(s),
        refresh="30s",
    )


# --------------------------------------------------------------------- SLO & Alerts
def build_slo_alerts(s: Settings) -> dict[str, Any]:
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
            "**Audience: SRE / incident commander** — are we meeting the 99% availability SLO, and what is burning the error budget? "
            "SLI = non-error server spans ÷ all server spans. Burn rate = error ratio ÷ 1%; 1× is on plan, >6× is fast burn. The demo records over 5m "
            "for fast feedback (production: multi-window burn rates, see docs/SLO.md).\n\n"
            "**Alert flow:** Prometheus rules → Alertmanager → AIOps webhook (auto-triage + Grafana annotation). "
            "[Alertmanager](http://localhost:9093) · [Prometheus rules](http://localhost:9090/rules) · [Service 360](/d/service-360)",
        )
    )
    y = 4
    stats = [
        (
            "Critical alerts firing",
            'count(ALERTS{alertstate="firing", severity="critical"}) or vector(0)',
            [("green", None), ("red", 1.0)],
            "Prometheus alerts with severity=critical currently firing. Page-worthy symptom alerts (errors, backend down, collector drops).",
        ),
        (
            "Warning alerts firing",
            'count(ALERTS{alertstate="firing", severity="warning"}) or vector(0)',
            [("green", None), ("orange", 1.0)],
            "Prometheus alerts with severity=warning currently firing (fast burn, latency, queue pressure, synthetic failures).",
        ),
        (
            "Services over 1× burn",
            'count(service:slo_error_budget_burn5m > 1) or vector(0)',
            [("green", None), ("orange", 1.0)],
            "Services whose 5m error ratio exceeds their 99% SLO error budget (1% of requests).",
        ),
        (
            "Worst 5m burn rate",
            "max(service:slo_error_budget_burn5m)",
            [("green", None), ("orange", 1.0), ("red", 6.0)],
            "Highest 5m error-budget burn rate across services. >1× = over budget for the window; >6× = fast burn alert threshold.",
        ),
    ]
    for index, (title, expr, steps, desc) in enumerate(stats):
        add(
            stat_panel(
                nid,
                title,
                (index * 6, y, 6, 6),
                [prom_target(expr, instant=True)],
                steps=steps,
                decimals=2 if index == 3 else 0,
                graph_mode="none",
                description=desc,
                no_value="0" if "alerts" in title.lower() or "Services" in title else "No data",
            )
        )
    y += 6

    add(row_panel(nid, "SLO & RED recording rules across services", y))
    y += 1
    add(
        timeseries_panel(
            nid,
            "Error-budget burn rate (5m, 99% SLO)",
            (0, y, 12, 8),
            [prom_target("service:slo_error_budget_burn5m", legend="{{service_name}}")],
            unit="none",
            steps=[("green", None), ("orange", 1.0), ("red", 6.0)],
            decimals=2,
            axis_label="burn rate (×)",
            description="service:slo_error_budget_burn5m = 5m error ratio ÷ 1% budget. 1× = consuming exactly the budget allowed by a 99% SLO; >6× for 2m triggers ServiceErrorBudgetFastBurn; >5% error ratio for 1m triggers ServiceHighErrorRate.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "Availability (from 5m error ratio)",
            (12, y, 12, 8),
            [prom_target("(1 - service:span_error_ratio:ratio5m) * 100", legend="{{service_name}}")],
            unit="percent",
            min_value=90,
            max_value=100,
            steps=[("red", None), ("orange", 99.0), ("green", 99.5)],
            decimals=2,
            description="Instant availability derived from service:span_error_ratio:ratio5m. Axis starts at 90% to make small SLO deviations visible; values below 90% are clamped visually.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            nid,
            "Error ratio by service (5m)",
            (0, y, 12, 8),
            [prom_target("service:span_error_ratio:ratio5m", legend="{{service_name}}")],
            unit="percentunit",
            steps=SEV_STEPS,
            max_value=1,
            description="service:span_error_ratio:ratio5m = failed server spans ÷ all server spans. Warning 1%, critical 5%.",
        )
    )
    add(
        timeseries_panel(
            nid,
            "p95 latency by service (5m)",
            (12, y, 12, 8),
            [prom_target("service:span_latency_p95:seconds5m", legend="{{service_name}}")],
            unit="s",
            steps=LATENCY_STEPS,
            description="service:span_latency_p95:seconds5m from the span_metrics duration histogram (milliseconds converted to seconds). Alert: >1.2s for 2m.",
        )
    )
    y += 8

    add(row_panel(nid, "Active alerts", y))
    y += 1
    add(
        table_panel(
            nid,
            "Firing and pending alerts (Prometheus)",
            (0, y, 24, 9),
            [prom_target('ALERTS{alertstate=~"firing|pending"}', instant=True, format="table")],
            transformations=[
                _organize(
                    ["Time", "Value", "__name__", "alertstate", "slo"],
                    {
                        "alertname": "Alert",
                        "severity": "Severity",
                        "service_name": "Service",
                    },
                    {"Alert": 0, "Severity": 1, "Service": 2},
                ),
                _sort_by("Alert", desc=False),
            ],
            overrides=[
                {
                    "matcher": {"id": "byName", "options": "Service"},
                    "properties": [
                        {
                            "id": "links",
                            "value": [
                                data_link(
                                    "Open Service 360",
                                    "/d/service-360?var-service=${__value.raw}&${__url_time_range}",
                                )
                            ],
                        }
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "Severity"},
                    "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}],
                },
            ],
            description="Active alerts across all rule groups. Pending alerts are within their `for:` window. Firing alerts are also sent to Alertmanager → AIOps webhook for auto-triage and Grafana annotations.",
            no_value="No active alerts",
        )
    )
    y += 9
    add(
        text_panel(
            nid,
            (0, y, 24, 4),
            "**Runbook quick links (`docs/RUNBOOK.md`):** `ServiceHighErrorRate` → failing operations, logs, traces on Service 360 · "
            "`NoServiceSpansFlowing` → loadgen, Collector health, `otel-collector-metrics` target · "
            "`CollectorExporterDroppingData` / `QueueNearCapacity` → Tempo/Loki health · `SyntheticProbeFailing` → Synthetic Monitoring vs server-side RED.",
        )
    )
    y += 4

    return make_dashboard(
        "slo-alerts",
        "SLO & Alerts — Error Budget and Rule State",
        panels,
        description="Availability SLO burn rate, RED recording rules across services, and active alert state with runbook links.",
        tags=["otel", "slo", "alerting", "error-budget"],
        links=_links(s),
        refresh="30s",
    )
