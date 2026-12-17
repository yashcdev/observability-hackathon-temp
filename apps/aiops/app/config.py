"""Environment-driven settings for the AIOps sidecar."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    prometheus_url: str = "http://prometheus:9090"
    loki_url: str = "http://loki:3100"
    tempo_url: str = "http://tempo:3200"
    grafana_url: str = "http://grafana:3000"
    grafana_user: str = "admin"
    grafana_password: str = "admin"
    grafana_token: str = ""
    grafana_folder_uid: str = "ai-generated"
    grafana_folder_title: str = "AI Generated"
    ai_api_key: str = ""
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = ""
    ai_timeout_seconds: float = 25.0
    discovery_interval_seconds: int = 20
    auto_generate_dashboards: bool = True
    auto_triage: bool = True
    auto_triage_cooldown_seconds: int = 90
    annotate_incidents: bool = True
    triage_window_minutes: int = 30
    max_log_samples: int = 10
    max_traces_per_query: int = 4
    redact_evidence: bool = True
    # Metric names are configurable so a custom collector pipeline can be adopted
    # without code changes. Defaults match configs/otel-collector/config.yaml.
    metric_calls: str = "traces_span_metrics_calls_total"
    # Duration histogram values are milliseconds in the default connector unit.
    metric_duration_bucket: str = "traces_span_metrics_duration_milliseconds_bucket"
    metric_duration_sum: str = "traces_span_metrics_duration_milliseconds_sum"
    metric_duration_count: str = "traces_span_metrics_duration_milliseconds_count"
    metric_graph_request: str = "traces_service_graph_request_total"
    metric_graph_failed: str = "traces_service_graph_request_failed_total"
    metric_graph_duration_bucket: str = "traces_service_graph_request_server_seconds_bucket"
    public_grafana_url: str = "http://localhost:3000"
    public_aiops_url: str = "http://localhost:8088"

    @classmethod
    def from_env(cls) -> "Settings":
        base = cls()
        return cls(
            prometheus_url=os.getenv("PROMETHEUS_URL", base.prometheus_url).rstrip("/"),
            loki_url=os.getenv("LOKI_URL", base.loki_url).rstrip("/"),
            tempo_url=os.getenv("TEMPO_URL", base.tempo_url).rstrip("/"),
            grafana_url=os.getenv("GRAFANA_URL", base.grafana_url).rstrip("/"),
            grafana_user=os.getenv("GRAFANA_USER", base.grafana_user),
            grafana_password=os.getenv("GRAFANA_PASSWORD", base.grafana_password),
            grafana_token=os.getenv("GRAFANA_TOKEN", ""),
            grafana_folder_uid=os.getenv("GRAFANA_FOLDER_UID", base.grafana_folder_uid),
            grafana_folder_title=os.getenv("GRAFANA_FOLDER_TITLE", base.grafana_folder_title),
            ai_api_key=os.getenv("AI_API_KEY", ""),
            ai_base_url=os.getenv("AI_BASE_URL", base.ai_base_url).rstrip("/"),
            ai_model=os.getenv("AI_MODEL", ""),
            ai_timeout_seconds=_env_float("AI_TIMEOUT_SECONDS", base.ai_timeout_seconds),
            discovery_interval_seconds=max(5, _env_int("DISCOVERY_INTERVAL_SECONDS", base.discovery_interval_seconds)),
            auto_generate_dashboards=_env_bool("AUTO_GENERATE_DASHBOARDS", base.auto_generate_dashboards),
            auto_triage=_env_bool("AUTO_TRIAGE", base.auto_triage),
            auto_triage_cooldown_seconds=max(
                5, _env_int("AUTO_TRIAGE_COOLDOWN_SECONDS", base.auto_triage_cooldown_seconds)
            ),
            annotate_incidents=_env_bool("ANNOTATE_INCIDENTS", base.annotate_incidents),
            triage_window_minutes=min(180, max(5, _env_int("TRIAGE_WINDOW_MINUTES", base.triage_window_minutes))),
            max_log_samples=min(25, max(1, _env_int("MAX_LOG_SAMPLES", base.max_log_samples))),
            max_traces_per_query=min(10, max(1, _env_int("MAX_TRACES_PER_QUERY", base.max_traces_per_query))),
            redact_evidence=_env_bool("REDACT_EVIDENCE", base.redact_evidence),
            metric_calls=os.getenv("METRIC_CALLS", base.metric_calls),
            metric_duration_bucket=os.getenv("METRIC_DURATION_BUCKET", base.metric_duration_bucket),
            metric_duration_sum=os.getenv("METRIC_DURATION_SUM", base.metric_duration_sum),
            metric_duration_count=os.getenv("METRIC_DURATION_COUNT", base.metric_duration_count),
            metric_graph_request=os.getenv("METRIC_GRAPH_REQUEST", base.metric_graph_request),
            metric_graph_failed=os.getenv("METRIC_GRAPH_FAILED", base.metric_graph_failed),
            metric_graph_duration_bucket=os.getenv(
                "METRIC_GRAPH_DURATION_BUCKET", base.metric_graph_duration_bucket
            ),
            public_grafana_url=os.getenv("PUBLIC_GRAFANA_URL", base.public_grafana_url).rstrip("/"),
            public_aiops_url=os.getenv("PUBLIC_AIOPS_URL", base.public_aiops_url).rstrip("/"),
        )

    @property
    def llm_enabled(self) -> bool:
        return bool(self.ai_api_key and self.ai_model)

    @property
    def llm_status(self) -> str:
        if self.llm_enabled:
            return f"llm:{self.ai_model}"
        return "heuristic-offline"
