"""Dashboard generators: the generic Service 360 template, AI-generated per-service
dashboards, and runtime dashboards.

All queries are plain PromQL/LogQL/TraceQL against the provisioned datasource UIDs
(prometheus, loki, tempo). No third-party panel plugins are used.
"""

from __future__ import annotations

import re
from typing import Any

from . import queries as q
from .config import Settings
from .panels import (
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

RUNTIME_TITLES = {
    "python": "Python",
    "nodejs": "Node.js",
    "jvm": "JVM",
    "go": "Go",
    "genai": "GenAI / LLM",
    "generic": "Generic",
}


# --------------------------------------------------------------------- helpers
def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-")
    return slug or "service"


def dashboard_uid(service: str, env: str | None) -> str:
    service_part = slugify(service)[:22]
    if env and env not in ("local", "dev", "development", "default"):
        uid = f"ai-{slugify(env)[:12]}-{service_part}"
    else:
        uid = f"ai-{service_part}"
    return uid[:40]


def runtime_from_metrics(metric_names: set[str]) -> str:
    names = {str(n) for n in metric_names}
    if any(n.startswith(("gen_ai_", "gen_ai.")) for n in names):
        return "genai"
    if any(n.startswith(("jvm_", "jvm.")) for n in names):
        return "jvm"
    if any(n.startswith(("nodejs_", "v8js_", "nodejs.", "v8js.")) for n in names):
        return "nodejs"
    if any(n.startswith(("cpython_", "cpython.", "process_runtime_cpython_")) for n in names):
        return "python"
    if any(n.startswith(("go_", "go.")) for n in names):
        return "go"
    return "generic"


def _default_links(s: Settings, service: str | None = None) -> list[dict[str, Any]]:
    links = [
        dashboard_link("Platform Overview", "/d/platform-overview"),
        dashboard_link("Service 360 (template)", "/d/service-360", include_vars=True),
        dashboard_link("Collector Health", "/d/collector-health"),
        dashboard_link("SLO & Alerts", "/d/slo-alerts"),
        dashboard_link("Infrastructure", "/d/infrastructure"),
        dashboard_link("Synthetic Monitoring", "/d/synthetic-monitoring"),
        dashboard_link("AIOps Console", s.public_aiops_url, include_vars=False, target_blank=True),
    ]
    return links


def _runtime_links(s: Settings, service_label: str, env_label: str, service: str | None) -> str:
    suffix = (
        f"?var-service={service_label}&var-environment={env_label}"
        if service is None
        else f"?var-service={service_label}&var-environment={env_label}"
    )
    parts = []
    for key, title in (("python", "Python"), ("nodejs", "Node.js"), ("jvm", "JVM"), ("go", "Go")):
        parts.append(f"[{title} runtime](/d/runtime-{key}{suffix})")
    return " · ".join(parts)


def _sev_steps() -> list[tuple[str, float | None]]:
    return [("green", None), ("orange", 0.01), ("red", 0.05)]


def _latency_steps() -> list[tuple[str, float | None]]:
    return [("green", None), ("orange", 0.8), ("red", 1.2)]


# --------------------------------------------------------------------- runtime panel packs
def _python_runtime_panels(
    s: Settings, svc: str, env: str, start_id: int, start_y: int, *, include_row: bool = True
) -> tuple[list[dict[str, Any]], int, int]:
    panels: list[dict[str, Any]] = []
    pid = start_id
    y = start_y
    base = f'service_name=~{svc}' if "$" in svc else f"service_name={svc}"
    env_filter = 'deployment_environment_name=~"$environment"' if env == "$environment" else f"deployment_environment_name={q.quote_label(env)}"
    sel = f"{base}, {env_filter}"
    if include_row:
        panels.append(row_panel(pid, "Runtime insights · Python", y))
        pid += 1
        y += 1
    stats = [
        (
            "Python process memory",
            f"max(process_memory_usage_bytes{{{sel}}})",
            "bytes",
            None,
            "RSS memory of the Python process from OTel system-metrics instrumentation (process.memory.usage).",
        ),
        (
            "Python threads",
            f"max(process_thread_count{{{sel}}})",
            "short",
            None,
            "OS threads in the Python process (process.thread.count).",
        ),
        (
            "Open file descriptors",
            f"max(process_open_file_descriptor_count{{{sel}}})",
            "short",
            [("green", None), ("orange", 500), ("red", 1000)],
            "Open file descriptors for the process; a leak here often precedes connection errors.",
        ),
        (
            "Python CPU (cores)",
            f"sum(rate(process_cpu_time_seconds_total{{{sel}}}[$__rate_interval]))",
            "short",
            None,
            "CPU time consumed per second (cores) from process.cpu.time.",
        ),
    ]
    for index, (title, expr, unit, steps, desc) in enumerate(stats):
        panels.append(
            stat_panel(
                pid,
                title,
                (index * 6, y, 6, 5),
                [q.prom_target(expr)],
                unit=unit,
                steps=steps,
                description=desc,
            )
        )
        pid += 1
    y += 5
    panels.append(
        timeseries_panel(
            pid,
            "Python CPU time by mode (process.cpu.time)",
            (0, y, 12, 8),
            [
                q.prom_target(
                    f"sum by (service_name, type) (rate(process_cpu_time_seconds_total{{{sel}}}[$__rate_interval]))",
                    legend="{{service_name}} {{type}}",
                )
            ],
            unit="short",
            description="CPU cores consumed per second (user/system), from process.cpu.time. Rule of thumb: compare against container CPU limits and container_cpu_utilization_ratio.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "Process CPU utilization (0–1)",
            (12, y, 12, 8),
            [
                q.prom_target(
                    f"max by (service_name) (process_cpu_utilization_ratio{{{sel}}})",
                    legend="{{service_name}}",
                )
            ],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.7), ("red", 0.9)],
            max_value=1,
            description="process.cpu.utilization as a ratio of one core (OTel system-metrics instrumentation).",
        )
    )
    pid += 1
    y += 8
    panels.append(
        timeseries_panel(
            pid,
            "Python process memory (RSS)",
            (0, y, 12, 8),
            [
                q.prom_target(
                    f"max by (service_name) (process_memory_usage_bytes{{{sel}}})",
                    legend="{{service_name}}",
                )
            ],
            unit="bytes",
            description="Physical memory in use by the Python process (process.memory.usage). Compare with container memory limits (Infrastructure dashboard).",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "CPython GC collections per second",
            (12, y, 12, 8),
            [
                q.prom_target(
                    f"sum by (service_name, generation) (rate(cpython_gc_collections_total{{{sel}}}[$__rate_interval]))",
                    legend="{{service_name}} gen {{generation}}",
                )
            ],
            description="Garbage-collection cycles per second by generation (cpython.gc.collections). Gen-2 spikes that align with latency or memory growth merit investigation.",
        )
    )
    pid += 1
    y += 8
    panels.append(
        timeseries_panel(
            pid,
            "HTTP server latency p95 by route (OTel HTTP semconv)",
            (0, y, 12, 8),
            [
                q.prom_target(
                    "histogram_quantile(0.95, sum by (le, service_name, http_route) "
                    f"(rate(http_server_request_duration_seconds_bucket{{{sel}}}[$__rate_interval])))",
                    legend="{{service_name}} {{http_route}}",
                )
            ],
            unit="s",
            steps=_latency_steps(),
            description="Stable HTTP semantic conventions: http.server.request.duration (seconds), split by http.route. Requires OTEL_SEMCONV_STABILITY_OPT_IN=http on Python auto-instrumentation.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "HTTP server request rate by status code",
            (12, y, 12, 8),
            [
                q.prom_target(
                    "sum by (service_name, http_response_status_code) "
                    f"(rate(http_server_request_duration_seconds_count{{{sel}}}[$__rate_interval]))",
                    legend="{{service_name}} HTTP {{http_response_status_code}}",
                )
            ],
            unit="reqps",
            description="Requests per second by HTTP response status code from stable OTel HTTP metrics.",
        )
    )
    pid += 1
    y += 8
    return panels, pid, y


def _node_runtime_panels(
    s: Settings, svc: str, env: str, start_id: int, start_y: int, *, include_row: bool = True
) -> tuple[list[dict[str, Any]], int, int]:
    panels: list[dict[str, Any]] = []
    pid = start_id
    y = start_y
    base = f'service_name=~{svc}' if "$" in svc else f"service_name={svc}"
    env_filter = 'deployment_environment_name=~"$environment"' if env == "$environment" else f"deployment_environment_name={q.quote_label(env)}"
    sel = f"{base}, {env_filter}"
    if include_row:
        panels.append(row_panel(pid, "Runtime insights · Node.js", y))
        pid += 1
        y += 1
    stats = [
        (
            "Event loop delay p99",
            f"max(nodejs_eventloop_delay_p99_seconds{{{sel}}})",
            "s",
            [("green", None), ("orange", 0.05), ("red", 0.2)],
            "99th percentile event-loop delay (nodejs.eventloop.delay.p99). High values mean the event loop is blocked and requests queue up.",
        ),
        (
            "Event loop utilization",
            f"avg(nodejs_eventloop_utilization_ratio{{{sel}}})",
            "percentunit",
            [("green", None), ("orange", 0.7), ("red", 0.9)],
            "Fraction of time the event loop is active (nodejs.eventloop.utilization). Sustained >0.9 indicates saturation.",
        ),
        (
            "V8 heap used",
            f"sum(v8js_memory_heap_used_bytes{{{sel}}})",
            "bytes",
            [("green", None), ("orange", 268435456), ("red", 536870912)],
            "Total V8 heap used across spaces (v8js.memory.heap.used). Watch the trend rather than a single sample; set thresholds to your heap limit.",
        ),
        (
            "Process RSS memory",
            f"max(process_memory_usage{{{sel}}})",
            "bytes",
            None,
            "Resident memory of the Node.js process from @opentelemetry/host-metrics.",
        ),
    ]
    for index, (title, expr, unit, steps, desc) in enumerate(stats):
        panels.append(
            stat_panel(
                pid,
                title,
                (index * 6, y, 6, 5),
                [q.prom_target(expr)],
                unit=unit,
                steps=steps,
                description=desc,
            )
        )
        pid += 1
    y += 5
    panels.append(
        timeseries_panel(
            pid,
            "Event loop delay percentiles",
            (0, y, 12, 8),
            [
                q.prom_target(f"max by (service_name) (nodejs_eventloop_delay_p50_seconds{{{sel}}})", ref_id="A", legend="p50"),
                q.prom_target(f"max by (service_name) (nodejs_eventloop_delay_p90_seconds{{{sel}}})", ref_id="B", legend="p90"),
                q.prom_target(f"max by (service_name) (nodejs_eventloop_delay_p99_seconds{{{sel}}})", ref_id="C", legend="p99"),
            ],
            unit="s",
            steps=[("green", None), ("orange", 0.05), ("red", 0.2)],
            description="Event-loop delay percentiles in seconds. p99 >50ms is visible to users; >200ms usually indicates blocking CPU work or synchronous I/O.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "Event loop utilization",
            (12, y, 12, 8),
            [
                q.prom_target(
                    f"avg by (service_name) (nodejs_eventloop_utilization_ratio{{{sel}}})",
                    legend="{{service_name}}",
                )
            ],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.7), ("red", 0.9)],
            max_value=1,
            description="Event loop utilization ratio (0–1). Sustained values above 0.9 mean the runtime has little idle capacity.",
        )
    )
    pid += 1
    y += 8
    panels.append(
        timeseries_panel(
            pid,
            "V8 heap used by space",
            (0, y, 12, 8),
            [
                q.prom_target(
                    f"sum by (service_name, v8js_heap_space_name) (v8js_memory_heap_used_bytes{{{sel}}})",
                    legend="{{v8js_heap_space_name}}",
                )
            ],
            unit="bytes",
            stack=True,
            fill=30,
            description="V8 heap composition by space. Growth concentrated in old_space that never returns after GC suggests a memory leak.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "V8 GC pause p95 & GC time per second",
            (12, y, 12, 8),
            [
                q.prom_target(
                    "histogram_quantile(0.95, sum by (le, service_name) "
                    f"(rate(v8js_gc_duration_seconds_bucket{{{sel}}}[$__rate_interval])))",
                    ref_id="A",
                    legend="GC pause p95 (s)",
                ),
                q.prom_target(
                    f"sum by (service_name) (rate(v8js_gc_duration_seconds_sum{{{sel}}}[$__rate_interval]))",
                    ref_id="B",
                    legend="GC seconds per second",
                ),
            ],
            unit="s",
            description="V8 garbage collection pause p95 and GC seconds per wall-clock second. Spikes that line up with latency increases point to GC pressure.",
        )
    )
    pid += 1
    y += 8
    panels.append(
        timeseries_panel(
            pid,
            "Node.js process CPU (cores)",
            (0, y, 12, 8),
            [
                q.prom_target(
                    f"sum by (service_name) (rate(process_cpu_time_seconds_total{{{sel}}}[$__rate_interval]))",
                    legend="{{service_name}}",
                )
            ],
            unit="short",
            description="Process CPU time per second from the Go/Node process metrics exposed via @opentelemetry/host-metrics.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "HTTP server latency p95 by route (OTel HTTP semconv)",
            (12, y, 12, 8),
            [
                q.prom_target(
                    "histogram_quantile(0.95, sum by (le, service_name, http_route) "
                    f"(rate(http_server_request_duration_seconds_bucket{{{sel}}}[$__rate_interval])))",
                    legend="{{service_name}} {{http_route}}",
                )
            ],
            unit="s",
            steps=_latency_steps(),
            description="Stable HTTP semantic conventions: http.server.request.duration (seconds) by route.",
        )
    )
    pid += 1
    y += 8
    return panels, pid, y


def _jvm_runtime_panels(
    s: Settings, svc: str, env: str, start_id: int, start_y: int, *, include_row: bool = True
) -> tuple[list[dict[str, Any]], int, int]:
    panels: list[dict[str, Any]] = []
    pid = start_id
    y = start_y
    base = f'service_name=~{svc}' if "$" in svc else f"service_name={svc}"
    env_filter = 'deployment_environment_name=~"$environment"' if env == "$environment" else f"deployment_environment_name={q.quote_label(env)}"
    sel = f"{base}, {env_filter}"
    if include_row:
        panels.append(row_panel(pid, "Runtime insights · JVM", y))
        pid += 1
        y += 1
    stats = [
        (
            "JVM heap used",
            f'sum({{__name__=~"jvm_memory_used_bytes|jvm_memory_used", jvm_memory_type="heap", {sel}}})',
            "bytes",
            None,
            "Heap memory used across pools (jvm.memory.used, jvm.memory.type=heap).",
        ),
        (
            "JVM CPU (recent utilization)",
            f'max by (service_name) ({{__name__=~"jvm_cpu_recent_utilization_ratio|jvm_cpu_recent_utilization", {sel}}})',
            "percentunit",
            [("green", None), ("orange", 0.7), ("red", 0.9)],
            "Recent CPU utilization of the JVM process (jvm.cpu.recent_utilization).",
        ),
        (
            "JVM live threads",
            f'sum({{__name__=~"jvm_thread_count", {sel}}})',
            "short",
            None,
            "Live JVM threads (jvm.thread.count).",
        ),
        (
            "JVM GC p95 pause",
            'histogram_quantile(0.95, sum by (le) (rate({__name__=~"jvm_gc_duration_seconds_bucket|jvm_gc_duration_bucket", '
            f'{sel}}}[$__rate_interval])))',
            "s",
            [("green", None), ("orange", 0.1), ("red", 0.5)],
            "p95 GC pause duration from jvm.gc.duration. Long pauses correlate with tail-latency spikes.",
        ),
    ]
    for index, (title, expr, unit, steps, desc) in enumerate(stats):
        panels.append(
            stat_panel(pid, title, (index * 6, y, 6, 5), [q.prom_target(expr)], unit=unit, steps=steps, description=desc)
        )
        pid += 1
    y += 5
    panels.append(
        timeseries_panel(
            pid,
            "JVM heap used by pool",
            (0, y, 12, 8),
            [
                q.prom_target(
                    'sum by (jvm_memory_pool_name, jvm_memory_type) ({__name__=~"jvm_memory_used_bytes|jvm_memory_used", '
                    f'jvm_memory_type="heap", {sel}}})',
                    legend="{{jvm_memory_pool_name}}",
                )
            ],
            unit="bytes",
            description="Heap usage by memory pool (jvm.memory.used). Compare with jvm_memory_limit_bytes / committed to see headroom.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "JVM GC pause p95 by collector",
            (12, y, 12, 8),
            [
                q.prom_target(
                    'histogram_quantile(0.95, sum by (le, jvm_gc_name) (rate({__name__=~"jvm_gc_duration_seconds_bucket|jvm_gc_duration_bucket", '
                    f'{sel}}}[$__rate_interval])))',
                    legend="{{jvm_gc_name}}",
                )
            ],
            unit="s",
            steps=[("green", None), ("orange", 0.1), ("red", 0.5)],
            description="p95 GC pause by GC name; pair with latency and CPU panels to distinguish GC pressure from downstream slowness.",
        )
    )
    pid += 1
    y += 8
    panels.append(
        timeseries_panel(
            pid,
            "JVM GC time per second",
            (0, y, 12, 8),
            [
                q.prom_target(
                    'sum by (service_name, jvm_gc_name) (rate({__name__=~"jvm_gc_duration_seconds_sum|jvm_gc_duration_sum", '
                    f'{sel}}}[$__rate_interval]))',
                    legend="{{jvm_gc_name}}",
                )
            ],
            unit="s",
            description="GC seconds elapsed per wall-clock second. Values above ~0.1 s/s mean the JVM spends >10% of elapsed time collecting garbage.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "JVM threads by state",
            (12, y, 12, 8),
            [
                q.prom_target(
                    f'sum by (service_name, jvm_thread_state) ({{__name__=~"jvm_thread_count", {sel}}})',
                    legend="{{jvm_thread_state}}",
                )
            ],
            description="Thread count by state (runnable, blocked, waiting, timed-waiting). A growing blocked pool often indicates lock contention or an exhausted executor.",
        )
    )
    pid += 1
    y += 8
    return panels, pid, y


def _go_runtime_panels(
    s: Settings, svc: str, env: str, start_id: int, start_y: int, *, include_row: bool = True
) -> tuple[list[dict[str, Any]], int, int]:
    panels: list[dict[str, Any]] = []
    pid = start_id
    y = start_y
    base = f'service_name=~{svc}' if "$" in svc else f"service_name={svc}"
    env_filter = 'deployment_environment_name=~"$environment"' if env == "$environment" else f"deployment_environment_name={q.quote_label(env)}"
    sel = f"{base}, {env_filter}"
    if include_row:
        panels.append(row_panel(pid, "Runtime insights · Go", y))
        pid += 1
        y += 1
    stats = [
        (
            "Goroutines",
            f"max by (service_name) (go_goroutine_count{{{sel}}})",
            "short",
            None,
            "Current goroutine count (go.goroutine.count). Sustained growth under steady load can indicate goroutine leaks.",
        ),
        (
            "Go heap used",
            f"sum(go_memory_used_bytes{{{sel}}})",
            "bytes",
            None,
            "Go runtime memory used (go.memory.used).",
        ),
        (
            "Go memory limit",
            f"sum(go_memory_limit_bytes{{{sel}}})",
            "bytes",
            None,
            "Configured Go runtime memory limit (go.memory.limit), when emitted.",
        ),
        (
            "GC cycles/sec",
            f"sum(rate(go_memory_gc_cycles_total{{{sel}}}[$__rate_interval]))",
            "short",
            None,
            "Garbage-collection cycles per second (go.memory.gc.cycles).",
        ),
    ]
    for index, (title, expr, unit, steps, desc) in enumerate(stats):
        panels.append(
            stat_panel(pid, title, (index * 6, y, 6, 5), [q.prom_target(expr)], unit=unit, steps=steps, description=desc)
        )
        pid += 1
    y += 5
    panels.append(
        timeseries_panel(
            pid,
            "Go memory used by type",
            (0, y, 12, 8),
            [
                q.prom_target(
                    f"sum by (service_name, go_memory_type) (go_memory_used_bytes{{{sel}}})",
                    legend="{{go_memory_type}}",
                )
            ],
            unit="bytes",
            stack=True,
            fill=30,
            description="Go memory used split by go.memory.type (heap/stack/other).",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "Go goroutines",
            (12, y, 12, 8),
            [q.prom_target(f"max by (service_name) (go_goroutine_count{{{sel}}})", legend="{{service_name}}")],
            description="Goroutine count over time (go.goroutine.count).",
        )
    )
    pid += 1
    y += 8
    panels.append(
        timeseries_panel(
            pid,
            "Scheduler delay p95 (go.schedule.duration)",
            (0, y, 12, 8),
            [
                q.prom_target(
                    "histogram_quantile(0.95, sum by (le, service_name) "
                    f"(rate(go_schedule_duration_seconds_bucket{{{sel}}}[$__rate_interval])))",
                    legend="{{service_name}}",
                )
            ],
            unit="s",
            steps=[("green", None), ("orange", 0.01), ("red", 0.05)],
            description="p95 time goroutines waited to be scheduled. Spikes indicate CPU starvation or too many runnable goroutines for GOMAXPROCS.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "GC pause p95 (opt-in go.memory.gc.pause.duration)",
            (12, y, 12, 8),
            [
                q.prom_target(
                    "histogram_quantile(0.95, sum by (le, service_name) "
                    f"(rate(go_memory_gc_pause_duration_seconds_bucket{{{sel}}}[$__rate_interval])))",
                    legend="{{service_name}}",
                )
            ],
            unit="s",
            steps=[("green", None), ("orange", 0.01), ("red", 0.05)],
            description="p95 GC pause when the Go instrumentation enables the opt-in go.memory.gc.pause.duration metric (OTEL_GO_X_RUNTIME_METRICS_OPTIN).",
        )
    )
    pid += 1
    y += 8
    return panels, pid, y


def _genai_runtime_panels(
    s: Settings, svc: str, env: str, start_id: int, start_y: int, *, include_row: bool = True
) -> tuple[list[dict[str, Any]], int, int]:
    panels: list[dict[str, Any]] = []
    pid = start_id
    y = start_y
    base = f"service_name=~{svc}" if "$" in svc else f"service_name={svc}"
    env_filter = (
        'deployment_environment_name=~"$environment"'
        if env == "$environment"
        else f"deployment_environment_name={q.quote_label(env)}"
    )
    sel = f"{base}, {env_filter}" if env else base
    if include_row:
        panels.append(row_panel(pid, "Runtime insights · GenAI / LLM", y))
        pid += 1
        y += 1
    panels.append(
        timeseries_panel(
            pid,
            "LLM tokens per minute (input & output)",
            (0, y, 12, 8),
            [
                q.prom_target(
                    f"sum(rate(gen_ai_client_inference_usage_input_tokens_total{{{sel}}}[$__rate_interval])) * 60",
                    ref_id="A",
                    legend="input tokens/min",
                ),
                q.prom_target(
                    f"sum(rate(gen_ai_client_inference_usage_output_tokens_total{{{sel}}}[$__rate_interval])) * 60",
                    ref_id="B",
                    legend="output tokens/min",
                ),
            ],
            unit="short",
            description="GenAI token burn rate from OTel gen_ai.client.inference.usage.* metrics.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "LLM & tool calls per agent run (p95)",
            (12, y, 12, 8),
            [
                q.prom_target(
                    f"histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_tool_calls_bucket{{{sel}}}[$__rate_interval])))",
                    ref_id="A",
                    legend="tool calls (p95)",
                ),
                q.prom_target(
                    f"histogram_quantile(0.95, sum by (le) (rate(gen_ai_invoke_agent_inference_calls_bucket{{{sel}}}[$__rate_interval])))",
                    ref_id="B",
                    legend="LLM calls (p95)",
                ),
            ],
            unit="short",
            description="Detects runaway tool loops (AGENT_LOOP) per agent invocation.",
        )
    )
    pid += 1
    y += 8
    panels.append(
        timeseries_panel(
            pid,
            "LLM inference latency p95 by model",
            (0, y, 12, 8),
            [
                q.prom_target(
                    "histogram_quantile(0.95, sum by (le, gen_ai_request_model) "
                    f"(rate(gen_ai_client_inference_duration_seconds_bucket{{{sel}}}[$__rate_interval])))",
                    legend="{{gen_ai_request_model}}",
                )
            ],
            unit="s",
            steps=[("green", None), ("orange", 2.0), ("red", 5.0)],
            description="95th percentile LLM response latency.",
        )
    )
    pid += 1
    panels.append(
        timeseries_panel(
            pid,
            "Tool execution latency p95 by tool",
            (12, y, 12, 8),
            [
                q.prom_target(
                    "histogram_quantile(0.95, sum by (le, gen_ai_tool_name) "
                    f"(rate(gen_ai_execute_tool_duration_seconds_bucket{{{sel}}}[$__rate_interval])))",
                    legend="{{gen_ai_tool_name}}",
                )
            ],
            unit="s",
            steps=[("green", None), ("orange", 0.8), ("red", 2.0)],
            description="95th percentile MCP/agent tool latency.",
        )
    )
    pid += 1
    y += 8
    return panels, pid, y


RUNTIME_PANEL_BUILDERS = {
    "python": _python_runtime_panels,
    "nodejs": _node_runtime_panels,
    "jvm": _jvm_runtime_panels,
    "go": _go_runtime_panels,
    "genai": _genai_runtime_panels,
}

RUNTIME_VARIABLE_QUERIES = {
    "python": "label_values(process_memory_usage_bytes, service_name)",
    "nodejs": "label_values(nodejs_eventloop_delay_p99_seconds, service_name)",
    "jvm": "label_values(jvm_memory_used_bytes, service_name)",
    "go": "label_values(go_goroutine_count, service_name)",
}


# --------------------------------------------------------------------- Service 360
def build_service_dashboard(
    s: Settings,
    service: str | None = None,
    env: str | None = None,
    runtime: str = "generic",
    *,
    generated: bool = False,
) -> dict[str, Any]:
    """Build the Service 360 dashboard.

    service=None/env=None -> generic provisioned template using $service and
    $environment variables. Otherwise the values are baked into the queries for an
    AI-generated per-service dashboard in the AI Generated folder.
    """
    svc = q.svc_ref(service)
    env_sel = "$environment" if env is None else env
    service_label = "$service" if service is None else service
    env_label = "$environment" if env is None else (env or "default")
    svc_regex = '"$service"' if service is None else q.quote_label(service)
    env_regex = '"$environment"' if env is None else q.quote_label(env)
    env_prom = f'deployment_environment_name=~{env_regex}'
    uid = dashboard_uid(service, env) if generated else "service-360"
    title = f"{service_label} · Service 360" if generated else "Service 360 — RED, Logs & Traces"
    window = "$__rate_interval"

    panels: list[dict[str, Any]] = []
    next_id = 1
    y = 0

    def add(panel: dict[str, Any]) -> None:
        nonlocal next_id
        panels.append(panel)
        next_id += 1

    header = (
        f"**Service owner / on-call · `{service_label}` · env `{env_label}`** — is it healthy, where is it failing, and what do I open next? "
        "Top row: uptime (1h availability), error ratio, p95, SLO burn, alerts, request rate. Below: RED by operation, dependencies, logs, traces, resources"
        + (" and runtime insights." if generated else ".")
        + "\n\n"
        f"[Platform Overview](/d/platform-overview) · {_runtime_links(s, service_label, env_label, service)} · "
        f"[AIOps Console]({s.public_aiops_url}/?service={service_label}) · [SLO & Alerts](/d/slo-alerts)"
    )
    add(text_panel(next_id, (0, y, 24, 4), header))
    y += 4

    stats = [
        (
            "Uptime",
            q.availability_percent(s, svc, "1h", env_sel),
            "percent",
            [("red", None), ("orange", 99.0), ("green", 99.5)],
            2,
            "Successful server-span ratio over 1 hour: (1 − error spans / all server spans) × 100. No data means no traffic.",
            "No traffic",
        ),
        (
            "Error ratio",
            q.error_ratio(s, svc, window, env_sel),
            "percentunit",
            _sev_steps(),
            2,
            "Rate of server spans with status ERROR divided by all server spans (span_metrics connector). Alert fires above 5% for 1m.",
            None,
        ),
        (
            "p95",
            q.latency_quantile(s, svc, 0.95, window, env_sel),
            "s",
            _latency_steps(),
            2,
            "95th percentile server span duration in seconds (span_metrics duration histogram). Alert warns above 1.2s for 2m.",
            None,
        ),
        (
            "SLO burn",
            q.slo_burn_rate_expr(s, svc, "1h", env_sel, "$slo_target"),
            "none",
            [("green", None), ("orange", 1.0), ("red", 6.0)],
            2,
            "1h error ratio divided by the SLO error budget ((100 − slo_target)/100). 1× = on track to exhaust the budget over the SLO period; >6× is fast burn.",
            None,
        ),
        (
            "Alerts",
            q.firing_alert_count(svc),
            "none",
            [("green", None), ("red", 1.0)],
            0,
            "Prometheus alert rules currently firing for this service (Alertmanager routes them to the AIOps console).",
            "0",
        ),
        (
            "Req/s",
            q.throughput(s, svc, window, env_sel),
            "reqps",
            None,
            2,
            "Server spans per second (all routes; health endpoints excluded by instrumentation).",
            None,
        ),
    ]
    for index, (stat_title, expr, unit, steps, decimals, desc, no_value) in enumerate(stats):
        is_alert_count = stat_title == "Alerts"
        add(
            stat_panel(
                next_id,
                stat_title,
                (index * 4, y, 4, 6),
                [q.prom_target(expr, instant=is_alert_count, range=not is_alert_count)],
                unit=unit,
                steps=steps,
                decimals=decimals,
                description=desc,
                no_value=no_value,
                graph_mode="none" if is_alert_count else "area",
            )
        )
    y += 6

    # ---- RED by operation
    add(row_panel(next_id, "RED by operation", y))
    y += 1
    add(
        timeseries_panel(
            next_id,
            "Request rate by operation (top 10)",
            (0, y, 12, 8),
            [q.prom_target(q.request_rate_by_operation(s, svc, window, env_sel, top=10), legend="{{span_name}}")],
            unit="reqps",
            description="Server spans per second by span_name, top 10. Server-side RED from the span_metrics connector; no per-language metric names required.",
        )
    )
    add(
        timeseries_panel(
            next_id,
            "Latency percentiles — p50 / p95 / p99",
            (12, y, 12, 8),
            [
                q.prom_target(q.latency_quantile(s, svc, 0.50, window, env_sel), ref_id="A", legend="p50"),
                q.prom_target(q.latency_quantile(s, svc, 0.95, window, env_sel), ref_id="B", legend="p95", exemplar=True),
                q.prom_target(q.latency_quantile(s, svc, 0.99, window, env_sel), ref_id="C", legend="p99"),
            ],
            unit="s",
            steps=_latency_steps(),
            description="Server span duration percentiles in seconds from the span_metrics histogram. Enable exemplars and click an exemplar dot to jump to the matching Tempo trace.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            next_id,
            "Error rate by operation",
            (0, y, 12, 8),
            [q.prom_target(q.error_rate_by_operation(s, svc, window, env_sel, top=8), legend="{{span_name}}")],
            unit="reqps",
            description="Failed server spans per second (status_code=STATUS_CODE_ERROR) by operation. Empty panel = no failures in range.",
        )
    )
    add(
        timeseries_panel(
            next_id,
            "Slowest operations — p95 latency (top 8)",
            (12, y, 12, 8),
            [
                q.prom_target(
                    q.latency_quantile(s, svc, 0.95, window, env_sel, by="span_name", top=8),
                    legend="{{span_name}}",
                )
            ],
            unit="s",
            steps=_latency_steps(),
            description="Top 8 operations by p95 server-span latency. Use this to pick which trace to inspect next.",
        )
    )
    y += 8

    # ---- Dependencies
    add(row_panel(next_id, "Dependencies & service graph", y))
    y += 1
    add(
        timeseries_panel(
            next_id,
            "Outbound dependency calls",
            (0, y, 12, 8),
            [
                q.prom_target(
                    q.client_rate_by_operation(s, svc, window, env_sel, top=8),
                    legend="{{span_name}} {{server_address}}",
                )
            ],
            unit="reqps",
            description="Client spans per second from this service (HTTP calls, database queries, messaging). Shows which downstream systems this service calls.",
        )
    )
    add(
        timeseries_panel(
            next_id,
            "Outbound dependency latency p95",
            (12, y, 12, 8),
            [
                q.prom_target(
                    q.latency_quantile(
                        s, svc, 0.95, window, env_sel, kind="SPAN_KIND_CLIENT", by="span_name, server_address", top=8
                    ),
                    legend="{{span_name}} {{server_address}}",
                )
            ],
            unit="s",
            steps=_latency_steps(),
            description="p95 client-span duration by operation. A slow downstream dependency shows up here before it shows up in your own runtime metrics.",
        )
    )
    y += 8
    add(
        timeseries_panel(
            next_id,
            "Service graph — edge request rate",
            (0, y, 12, 8),
            [q.prom_target(q.service_edges(s, window), legend="{{client}} → {{server}}")],
            unit="reqps",
            description="Request rate between services and virtual nodes (databases, queues) from the service_graph connector.",
        )
    )
    add(
        timeseries_panel(
            next_id,
            "Service graph — edge p95 latency",
            (12, y, 12, 8),
            [
                q.prom_target(
                    f"histogram_quantile(0.95, sum by (le, client, server) "
                    f"(rate({s.metric_graph_duration_bucket}[{window}])))",
                    legend="{{client}} → {{server}}",
                )
            ],
            unit="s",
            steps=_latency_steps(),
            description="p95 server-side latency per client→server edge (seconds). Use with the edge rate panel to see which hop is slow.",
        )
    )
    y += 8

    # ---- Logs
    add(row_panel(next_id, "Logs · Loki (OTLP + structured trace metadata)", y))
    y += 1
    err_logql = q.log_error_selector(svc, env_sel)
    all_logql = q.log_all_selector(svc, env_sel)
    add(
        timeseries_panel(
            next_id,
            "Error-like logs per minute",
            (0, y, 24, 6),
            [
                q.loki_target(
                    f"sum(count_over_time({err_logql} [1m]))", legend_format="error-like logs/min"
                ),
                q.loki_target(
                    f"sum(count_over_time({all_logql} [1m]))",
                    ref_id="B",
                    legend_format="all logs/min",
                ),
            ],
            unit="short",
            description="Log lines per minute matching error/fail/timeout/exception/deadlock/panic/fatal/unavailable. LogQL runs against the service_name index label written by Loki's native OTLP receiver.",
            show_legend=True,
        )
    )
    y += 6
    add(
        logs_panel(
            next_id,
            "Error & warning logs (click a line → TraceID → View trace)",
            (0, y, 24, 10),
            [q.loki_target(err_logql)],
            description="Recent error-like log lines for the selected service. Click a line to expand fields; OTLP logs carry trace_id/span_id as structured metadata and the Loki datasource turns trace_id into a clickable View trace link to Tempo.",
            show_labels=False,
        )
    )
    y += 10

    # ---- Traces
    add(row_panel(next_id, "Traces · Tempo (TraceQL)", y))
    y += 1
    add(
        table_panel(
            next_id,
            "Failed traces — click a row to open",
            (0, y, 12, 9),
            [q.tempo_target(q.tempo_errors(service_label), limit=8)],
            description="TraceQL: { resource.service.name = \"<service>\" && status = error }. Open a trace to see which span failed first, then use 'Logs for this span' to jump back to Loki.",
            no_value="No failed traces in range",
        )
    )
    add(
        table_panel(
            next_id,
            "Slow traces (> 1s) — click a row to open",
            (12, y, 12, 9),
            [q.tempo_target(q.tempo_slow(service_label), limit=8)],
            description="TraceQL: { resource.service.name = \"<service>\" && duration > 1s }. Compare the root span with child spans to find where the time went.",
            no_value="No traces slower than 1s in range",
        )
    )
    y += 9

    # ---- Resources
    add(row_panel(next_id, "Resources · container and process", y))
    y += 1
    add(
        timeseries_panel(
            next_id,
            "Container CPU utilization",
            (0, y, 12, 7),
            [
                q.prom_target(
                    f"topk(8, sum by (service_name) (container_cpu_utilization_ratio{{service_name=~{svc_regex}}}))",
                    legend="{{service_name}}",
                )
            ],
            unit="percentunit",
            steps=[("green", None), ("orange", 0.7), ("red", 0.9)],
            max_value=1,
            description="CPU utilization per container from the Collector docker_stats receiver (0–1 of one CPU; may exceed 1 with multiple cores). Maps to the same service_name as traces via Compose labels.",
        )
    )
    add(
        timeseries_panel(
            next_id,
            "Container memory usage",
            (12, y, 12, 7),
            [
                q.prom_target(
                    f"topk(8, sum by (service_name) (container_memory_usage_total_bytes{{service_name=~{svc_regex}}}))",
                    legend="{{service_name}}",
                )
            ],
            unit="bytes",
            description="Memory usage per container from docker_stats. Compare with container_memory_usage_limit_bytes on the Infrastructure dashboard.",
        )
    )
    y += 7
    add(
        timeseries_panel(
            next_id,
            "Process CPU (cores)",
            (0, y, 12, 7),
            [
                q.prom_target(
                    f"topk(8, sum by (service_name) (rate(process_cpu_time_seconds_total{{service_name=~{svc_regex}, {env_prom}}}[{window}])))",
                    legend="{{service_name}}",
                )
            ],
            unit="short",
            description="CPU time consumed per second by the instrumented process (process.cpu.time, supported by Python, Node.js, Java, Go OTel instrumentation).",
        )
    )
    add(
        timeseries_panel(
            next_id,
            "Process memory (RSS)",
            (12, y, 12, 7),
            [
                q.prom_target(
                    f'topk(8, max by (service_name) ({{__name__=~"process_memory_usage_bytes|process_memory_usage", service_name=~{svc_regex}, {env_prom}}}))',
                    legend="{{service_name}}",
                )
            ],
            unit="bytes",
            description="Resident memory of the instrumented process (process.memory.usage from OTel runtime/system metrics). Node.js emits process_memory_usage; Python emits process_memory_usage_bytes.",
        )
    )
    y += 7

    # ---- Runtime insights (generated dashboards only; static links to runtime dashboards)
    if generated and runtime in RUNTIME_PANEL_BUILDERS:
        builder = RUNTIME_PANEL_BUILDERS[runtime]
        runtime_panels, next_id, y = builder(s, svc, env_sel, next_id, y, include_row=True)
        panels.extend(runtime_panels)

    variables = [
        custom_variable(
            "slo_target",
            "SLO target (%)",
            ["99", "99.5", "99.9"],
            current="99",
            description="Availability SLO used by the burn-rate panel. 99 → 1% error budget; warning at 1× burn, critical at 6×.",
        )
    ]
    if not generated:
        variables = [
            query_variable(
                "service",
                "Service",
                "label_values(traces_span_metrics_calls_total, service_name)",
                description="Service name from OTel span metrics (service.name). Populated automatically as applications send traces.",
            ),
            query_variable(
                "environment",
                "Environment",
                "label_values(traces_span_metrics_calls_total, deployment_environment_name)",
                description="deployment.environment.name from OTel resource attributes.",
                include_all=True,
                all_value=".*",
            ),
            *variables,
        ]

    description = (
        f"Auto-generated Service 360 dashboard for {service_label} ({env_label}). Managed by the AIOps sidecar."
        if generated
        else "Generic OTel-native service dashboard: RED from span_metrics, service graph, correlated Loki logs, Tempo traces, resources and links to runtime dashboards."
    )
    return make_dashboard(
        uid,
        title,
        panels,
        description=description,
        tags=(
            ["otel", "service-360", "ai-generated"]
            if generated
            else ["otel", "service-360", "template", "golden-signals"]
        ),
        variables=variables,
        links=_default_links(s, service),
        refresh="30s",
        time_from="now-1h",
        time_to="now",
        editable=True,
    )


# --------------------------------------------------------------------- runtime dashboards
def build_runtime_dashboard(s: Settings, runtime: str) -> dict[str, Any]:
    if runtime not in RUNTIME_PANEL_BUILDERS:
        raise ValueError(f"unknown runtime: {runtime}")
    title = f"{RUNTIME_TITLES[runtime]} Runtime — OTel Runtime Metrics"
    uid = f"runtime-{runtime}"
    variable_query = RUNTIME_VARIABLE_QUERIES[runtime]
    variables = [
        query_variable(
            "service",
            "Service",
            variable_query,
            description=(
                "Service name discovered from OTel runtime metrics. Empty until an application of this runtime sends telemetry. "
                "If your instrumentation uses different metric names, edit this variable query."
            ),
        ),
        query_variable(
            "environment",
            "Environment",
            "label_values(traces_span_metrics_calls_total, deployment_environment_name)",
            include_all=True,
            all_value=".*",
            description="deployment.environment.name.",
        ),
    ]
    header = (
        f"**{RUNTIME_TITLES[runtime]} runtime** — CPU, memory, GC/event-loop, threads and HTTP latency for OpenTelemetry-instrumented services. "
        "Pair with [Service 360](/d/service-360) (same `service` and `environment` variables) and [Infrastructure](/d/infrastructure).\n\n"
        f"Service variable query: `{variable_query}`"
    )
    panels: list[dict[str, Any]] = [text_panel(1, (0, 0, 24, 4), header)]
    runtime_panels, _, end_y = RUNTIME_PANEL_BUILDERS[runtime](
        s, '"$service"', "$environment", 2, 4, include_row=False
    )
    panels.extend(runtime_panels)
    return make_dashboard(
        uid,
        title,
        panels,
        description=(
            f"{RUNTIME_TITLES[runtime]} runtime dashboard built on OpenTelemetry runtime/system metrics. "
            "Select a service seen in runtime metrics; panels without data indicate signals not emitted by that instrumentation version."
        ),
        tags=["otel", "runtime", runtime],
        variables=variables,
        links=_default_links(s),
        refresh="30s",
        time_from="now-1h",
        time_to="now",
    )


def build_runtime_panels_only(
    s: Settings, runtime: str, svc: str, env: str, start_id: int, start_y: int
) -> tuple[list[dict[str, Any]], int, int]:
    builder = RUNTIME_PANEL_BUILDERS.get(runtime)
    if not builder:
        return [], start_id, start_y
    return builder(s, svc, env, start_id, start_y, include_row=True)
