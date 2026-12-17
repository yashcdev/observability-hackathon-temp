"""PromQL / LogQL / TraceQL builders shared by dashboards and triage.

All core dashboards read the Collector's span_metrics and service_graph metrics
(see configs/otel-collector/config.yaml). Duration buckets are milliseconds.
Change metric names via METRIC_* env vars in Settings if you customize the
collector pipeline.

`svc` is an already-quoted label value, e.g. '"checkout-api"' or the dashboard
variable '"$service"'. `env` is None (no filter), the literal "$environment"
(dashboard variable) or an environment name such as "local".
"""

from __future__ import annotations

import json

from .config import Settings

# Grafana datasource UIDs (provisioned in configs/grafana/provisioning/datasources).
PROM_DS = {"type": "prometheus", "uid": "prometheus"}
LOKI_DS = {"type": "loki", "uid": "loki"}
TEMPO_DS = {"type": "tempo", "uid": "tempo"}
ALERTMANAGER_DS = {"type": "alertmanager", "uid": "alertmanager"}


def quote_label(value: str) -> str:
    """PromQL string literal for a label value (service names are slugs)."""
    return json.dumps(value)


def svc_ref(service: str | None) -> str:
    """Quoted service_name label value; None emits the dashboard variable."""
    return '"$service"' if service is None else quote_label(service)


def env_ref(env: str | None) -> str:
    """Quoted environment value; None means no environment filter."""
    return '"$environment"' if env == "$environment" else quote_label(env or "")


def selector(s: Settings, metric: str, svc: str, env: str | None, extra: str = "") -> str:
    """Build a metric selector with optional span_kind/status filters."""
    return _selector(s, metric, svc, env, extra)


def _selector(s: Settings, metric: str, svc: str, env: str | None, extra: str = "") -> str:
    labels = [f"service_name={svc}"]
    if env is not None and env != "":
        if env == "$environment":
            labels.append('deployment_environment_name=~"$environment"')
        else:
            labels.append(f"deployment_environment_name={quote_label(env)}")
    if extra:
        labels.append(extra)
    return f"{metric}{{{', '.join(labels)}}}"


def server_selector(s: Settings, svc: str, env: str | None = None) -> str:
    return _selector(s, s.metric_calls, svc, env, 'span_kind="SPAN_KIND_SERVER"')


def server_error_selector(s: Settings, svc: str, env: str | None = None) -> str:
    return _selector(
        s, s.metric_calls, svc, env, 'span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"'
    )


def client_selector(s: Settings, svc: str, env: str | None = None) -> str:
    return _selector(s, s.metric_calls, svc, env, 'span_kind="SPAN_KIND_CLIENT"')


def client_error_selector(s: Settings, svc: str, env: str | None = None) -> str:
    return _selector(
        s, s.metric_calls, svc, env, 'span_kind="SPAN_KIND_CLIENT", status_code="STATUS_CODE_ERROR"'
    )


def duration_selector(
    s: Settings, svc: str, env: str | None = None, kind: str = "SPAN_KIND_SERVER"
) -> str:
    return _selector(s, s.metric_duration_bucket, svc, env, f'span_kind="{kind}"')


def throughput(s: Settings, svc: str, window: str = "$__rate_interval", env: str | None = None) -> str:
    return f"sum(rate({server_selector(s, svc, env)}[{window}]))"


def error_ratio(
    s: Settings, svc: str, window: str = "$__rate_interval", env: str | None = None
) -> str:
    return (
        f"(sum(rate({server_error_selector(s, svc, env)}[{window}])) or vector(0))"
        f" / sum(rate({server_selector(s, svc, env)}[{window}]))"
    )


def error_rate_by_operation(
    s: Settings, svc: str, window: str = "$__rate_interval", env: str | None = None, top: int = 8
) -> str:
    return f"topk({top}, sum by (span_name) (rate({server_error_selector(s, svc, env)}[{window}])))"


def request_rate_by_operation(
    s: Settings, svc: str, window: str = "$__rate_interval", env: str | None = None, top: int = 8
) -> str:
    return f"topk({top}, sum by (span_name) (rate({server_selector(s, svc, env)}[{window}])))"


def latency_quantile(
    s: Settings,
    svc: str,
    quantile: float,
    window: str = "$__rate_interval",
    env: str | None = None,
    kind: str = "SPAN_KIND_SERVER",
    by: str = "",
    top: int | None = None,
) -> str:
    selector = duration_selector(s, svc, env, kind)
    if by:
        inner = f"sum by (le, {by}) (rate({selector}[{window}]))"
    else:
        inner = f"sum by (le) (rate({selector}[{window}]))"
    expr = f"histogram_quantile({quantile}, {inner}) / 1000"
    if by and top:
        return f"topk({top}, {expr})"
    return expr


def client_rate_by_operation(
    s: Settings, svc: str, window: str = "$__rate_interval", env: str | None = None, top: int = 8
) -> str:
    return (
        f"topk({top}, sum by (span_name, server_address) "
        f"(rate({client_selector(s, svc, env)}[{window}])))"
    )


def client_error_rate_by_operation(
    s: Settings, svc: str, window: str = "$__rate_interval", env: str | None = None, top: int = 8
) -> str:
    return (
        f"topk({top}, sum by (span_name, server_address) "
        f"(rate({client_error_selector(s, svc, env)}[{window}])))"
    )


def slo_burn_rate_promql(
    s: Settings, svc: str, window: str = "1h", env: str | None = None, slo_percent: float = 99.0
) -> str:
    allowed = max(0.0001, (100.0 - slo_percent) / 100.0)
    return f"({error_ratio(s, svc, window, env)}) / {allowed}"


def slo_burn_rate_expr(
    s: Settings, svc: str, window: str = "1h", env: str | None = None, slo_var: str = "$slo_target"
) -> str:
    """Burn rate against a dashboard variable holding SLO percent (e.g. 99, 99.5)."""
    return f"({error_ratio(s, svc, window, env)}) / ((100 - {slo_var}) / 100)"


def availability_percent(
    s: Settings, svc: str, window: str = "1h", env: str | None = None
) -> str:
    calls = f"sum(rate({server_selector(s, svc, env)}[{window}]))"
    errors = f"sum(rate({server_error_selector(s, svc, env)}[{window}]))"
    return f"(1 - ({errors} or vector(0)) / ({calls} > 0)) * 100"


def firing_alerts_for(svc: str, env: str | None = None) -> str:
    if env and env != "$environment":
        return f'ALERTS{{alertstate="firing", service_name={svc}, environment={quote_label(env)}}}'
    if env == "$environment":
        return f'ALERTS{{alertstate="firing", service_name={svc}, environment="$environment"}}'
    return f'ALERTS{{alertstate="firing", service_name={svc}}}'


def firing_alert_count(svc: str | None = None, env: str | None = None) -> str:
    labels = ['alertstate="firing"']
    if svc is not None:
        labels.append(f"service_name={svc}")
    if env and env != "$environment":
        labels.append(f"environment={quote_label(env)}")
    return f"count(ALERTS{{{', '.join(labels)}}}) or vector(0)"


def service_edges(s: Settings, window: str = "$__rate_interval") -> str:
    return f"sum by (client, server) (rate({s.metric_graph_request}[{window}]))"


def service_edge_failures(s: Settings, window: str = "$__rate_interval") -> str:
    return f"sum by (client, server) (rate({s.metric_graph_failed}[{window}]))"


def _log_stream(svc: str, env: str | None) -> str:
    labels = [f"service_name={svc}"]
    if env is not None and env != "":
        if env == "$environment":
            labels.append('deployment_environment_name=~"$environment"')
        else:
            labels.append(f"deployment_environment_name={quote_label(env)}")
    return "{" + ", ".join(labels) + "}"


def log_error_selector(svc: str, env: str | None = None) -> str:
    return (
        f'{_log_stream(svc, env)} |~ "(?i)(error|fail|timeout|exception|deadlock|panic|fatal|unavailable)"'
    )


def log_all_selector(svc: str, env: str | None = None) -> str:
    return _log_stream(svc, env)


def tempo_errors(service: str) -> str:
    return f'{{ resource.service.name = {json.dumps(service)} && status = error }}'


def tempo_slow(service: str, min_duration: str = "1s") -> str:
    return f'{{ resource.service.name = {json.dumps(service)} && duration > {min_duration} }}'


# --------------------------------------------------------------------- Grafana targets
def prom_target(
    expr: str,
    *,
    ref_id: str = "A",
    legend: str = "",
    instant: bool = False,
    exemplar: bool = False,
    format: str | None = None,
    range: bool | None = None,
    interval: str | None = None,
) -> dict:
    if range is None:
        range = not instant
    target: dict = {
        "datasource": PROM_DS,
        "editorMode": "code",
        "expr": expr,
        "legendFormat": legend,
        "range": range,
        "refId": ref_id,
    }
    if instant:
        target["instant"] = True
        target["format"] = format or "time_series"
    if exemplar:
        target["exemplar"] = True
    if interval:
        target["interval"] = interval
    return target


def loki_target(
    expr: str, *, ref_id: str = "A", query_type: str = "range", legend_format: str | None = None
) -> dict:
    target: dict = {
        "datasource": LOKI_DS,
        "editorMode": "code",
        "expr": expr,
        "queryType": query_type,
        "refId": ref_id,
    }
    if legend_format is not None:
        target["legendFormat"] = legend_format
    return target


def tempo_target(query: str, *, ref_id: str = "A", limit: int = 10) -> dict:
    return {
        "datasource": TEMPO_DS,
        "filters": [],
        "limit": limit,
        "query": query,
        "queryType": "traceql",
        "refId": ref_id,
        "spanScope": [],
        "tableType": "traces",
    }
