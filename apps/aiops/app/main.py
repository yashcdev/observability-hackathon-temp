"""AIOps sidecar HTTP service + background service discovery.

Endpoints:
  GET  /                       static operator UI
  GET  /health                 liveness (fast, no backend calls)
  GET  /ready                  readiness (checks Prometheus, Loki, Tempo, Grafana)
  GET  /api/status             configuration + backend health summary
  GET  /api/services           discovered services + generated dashboards
  POST /api/discover/refresh   re-run service discovery and dashboard generation
  POST /api/dashboards/generate  generate/update 360 dashboards on demand
  POST /api/triage             evidence-first RCA (heuristic + optional LLM)
  POST /api/ask                grounded Q&A over evidence
  GET  /api/triage/history     recent auto/manual triage results
  GET  /api/alerts             recent Alertmanager webhook notifications
  POST /api/alerts/webhook     Alertmanager receiver (auto-triage + annotation)
  GET  /api/explore-links      pre-filled Grafana Explore URLs for a service
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles

from . import queries as q
from .clients import BackendError, GrafanaClient, LokiClient, PrometheusClient, TempoClient
from .config import Settings
from .dashboards import RUNTIME_TITLES, build_service_dashboard, dashboard_uid, runtime_from_metrics
from .triage import AskRequest, TriageEngine, TriageRequest

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("aiops")

VERSION = "1.0.0"
STATIC_DIR = Path(__file__).resolve().parent / "static"
STARTED_AT = time.time()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    dt = dt or _utc_now()
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class ServiceRecord:
    name: str
    environment: str
    runtime: str
    metrics: list[str] = field(default_factory=list)
    signals: dict[str, bool] = field(default_factory=dict)
    profile_signature: str = ""
    dashboard_uid: str | None = None
    dashboard_url: str | None = None
    dashboard_error: str | None = None
    dashboard_signature: str = ""
    first_seen: str = field(default_factory=lambda: _iso())
    last_seen: str = field(default_factory=lambda: _iso())
    source: str = "prometheus_series"

    @property
    def key(self) -> tuple[str, str]:
        return (self.name, self.environment)

    def public(self, settings: Settings) -> dict[str, Any]:
        url = None
        if self.dashboard_url:
            url = self.dashboard_url if self.dashboard_url.startswith("http") else f"{settings.public_grafana_url}{self.dashboard_url}"
        return {
            "service": self.name,
            "environment": self.environment or "default",
            "environment_label": self.environment,
            "runtime": self.runtime,
            "runtime_title": RUNTIME_TITLES.get(self.runtime, "Generic"),
            "signals": self.signals,
            "metrics": self.metrics[:60],
            "metric_count": len(self.metrics),
            "dashboard_uid": self.dashboard_uid,
            "dashboard_url": url,
            "dashboard_error": self.dashboard_error,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
        }


class AppState:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=5.0),
            limits=httpx.Limits(max_connections=60, max_keepalive_connections=20),
        )
        self.prometheus = PrometheusClient(self.http, settings)
        self.loki = LokiClient(self.http, settings)
        self.tempo = TempoClient(self.http, settings)
        self.grafana = GrafanaClient(self.http, settings)
        self.engine = TriageEngine(settings, self.http, self.prometheus, self.loki, self.tempo, self.grafana)
        self.services: dict[tuple[str, str], ServiceRecord] = {}
        self.dashboards: dict[tuple[str, str], dict[str, Any]] = {}
        self.triage_history: deque[dict[str, Any]] = deque(maxlen=30)
        self.alerts: deque[dict[str, Any]] = deque(maxlen=120)
        self.last_auto_triage: dict[str, float] = {}
        self.last_discovery: str | None = None
        self.discovery_error: str | None = None
        self.discovery_cycle = 0
        self.discovery_lock = asyncio.Lock()
        self.triage_semaphore = asyncio.Semaphore(2)
        self.tasks: set[asyncio.Task] = set()
        self.loop_task: asyncio.Task | None = None

    def spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def close(self) -> None:
        if self.loop_task:
            self.loop_task.cancel()
            try:
                await self.loop_task
            except (asyncio.CancelledError, Exception):
                pass
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.http.aclose()


# --------------------------------------------------------------------- discovery
async def _discover_targets(state: AppState) -> list[tuple[str, str]]:
    series = await state.prometheus.series(
        'traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}', minutes=20
    )
    pairs: set[tuple[str, str]] = set()
    for row in series:
        name = str(row.get("service_name", "")).strip()
        if not name or name.startswith("unknown_service"):
            continue
        env = str(row.get("deployment_environment_name", "")).strip()
        pairs.add((name, env))
    if pairs:
        return sorted(pairs)

    # Fallback: OTel HTTP metrics may arrive slightly before span metrics flush.
    # Deliberately do NOT fall back to label_values(service_name): container/host
    # metrics also carry service_name and would pollute the app portfolio.
    try:
        http_series = await state.prometheus.series("http_server_request_duration_seconds_count", minutes=20)
    except BackendError:
        http_series = []
    for row in http_series:
        name = str(row.get("service_name", "")).strip()
        if not name or name.startswith("unknown_service"):
            continue
        env = str(row.get("deployment_environment_name", "")).strip()
        pairs.add((name, env))
    return sorted(pairs)


def _profile_metric_names(metric_names: list[str]) -> list[str]:
    noisy = ("container_", "system_", "scrape_", "up", "ALERTS", "target_info", "probe_", "otelcol_", "prometheus_", "loki_", "tempo_", "go_")
    return sorted(
        name
        for name in metric_names
        if not name.startswith(noisy) and name not in ("target_info",)
    )


async def _profile_service(
    state: AppState, service: str, environment: str, loki_services: set[str]
) -> tuple[str, list[str], dict[str, bool], str]:
    svc = q.quote_label(service)
    selectors = [f"service_name={svc}"]
    if environment:
        selectors.append(f"deployment_environment_name={q.quote_label(environment)}")
    series = await state.prometheus.series("{" + ", ".join(selectors) + "}", minutes=30)
    metric_names = sorted({str(row.get("__name__")) for row in series if row.get("__name__")})
    runtime = runtime_from_metrics(set(metric_names))
    app_metrics = _profile_metric_names(metric_names)
    signals = {
        "traces": any(name.startswith("traces_span_metrics") for name in metric_names),
        "metrics": any(not name.startswith("traces_") for name in metric_names),
        "logs": (not environment) or service in loki_services,
    }
    signature = "|".join(
        [
            runtime,
            json.dumps(signals, sort_keys=True),
            ",".join(app_metrics),
        ]
    )
    return runtime, app_metrics, signals, signature


async def _generate_dashboard(state: AppState, record: ServiceRecord) -> dict[str, Any] | None:
    settings = state.settings
    try:
        dashboard = build_service_dashboard(
            settings,
            service=record.name,
            env=record.environment,
            runtime=record.runtime,
            generated=True,
        )
        result = await state.grafana.upsert_dashboard(dashboard)
        uid = result.get("uid") or dashboard["uid"]
        url = result.get("url") or f"/d/{uid}"
        record.dashboard_uid = uid
        record.dashboard_url = url
        record.dashboard_error = None
        record.dashboard_signature = record.profile_signature
        state.dashboards[record.key] = {
            "uid": uid,
            "url": url,
            "title": dashboard["title"],
            "runtime": record.runtime,
            "service": record.name,
            "environment": record.environment,
            "version": result.get("version"),
            "updated_at": _iso(),
        }
        log.info("dashboard ready: %s (%s) -> %s", record.name, record.runtime, uid)
        return state.dashboards[record.key]
    except (BackendError, httpx.HTTPError, Exception) as exc:
        record.dashboard_error = str(exc)[:240]
        log.warning("dashboard generation failed for %s: %s", record.name, record.dashboard_error)
        return None


async def run_discovery(state: AppState, *, auto: bool = True, force: bool = False) -> dict[str, Any]:
    settings = state.settings
    async with state.discovery_lock:
        errors: list[str] = []
        try:
            targets = await _discover_targets(state)
        except BackendError as exc:
            state.discovery_error = str(exc)[:240]
            log.warning("service discovery failed: %s", exc)
            return {"services": [], "generated": [], "errors": [state.discovery_error], "last_discovery": state.last_discovery}

        try:
            loki_services = set(await state.loki.label_values("service_name"))
        except BackendError:
            loki_services = set()

        previous = dict(state.services)
        current: dict[tuple[str, str], ServiceRecord] = {}
        generated: list[dict[str, Any]] = []
        for service, environment in targets:
            try:
                runtime, metrics, signals, signature = await _profile_service(state, service, environment, loki_services)
            except BackendError as exc:
                errors.append(f"{service}: {str(exc)[:120]}")
                continue
            record = ServiceRecord(
                name=service,
                environment=environment,
                runtime=runtime,
                metrics=metrics,
                signals=signals,
                profile_signature=signature,
            )
            old = previous.pop((service, environment), None)
            if old:
                record.first_seen = old.first_seen
                record.dashboard_uid = old.dashboard_uid
                record.dashboard_url = old.dashboard_url
                record.dashboard_error = old.dashboard_error
                record.dashboard_signature = old.dashboard_signature
            current[(service, environment)] = record

        # Keep previously discovered services that temporarily vanish from the
        # 20m series window only if they reappear later; active UI shows current set.
        state.services = current
        # Remove AI-generated dashboards for services that are no longer present
        # (e.g., renamed or decommissioned services, or leftovers from a previous
        # run). Never prune when no services were discovered at all (Prometheus
        # may just be warming up). Only the dedicated AI Generated folder is touched.
        if current:
            active_uids = {
                dashboard_uid(record.name, record.environment) for record in current.values()
            } | {record.dashboard_uid for record in current.values() if record.dashboard_uid}
            for item in await state.grafana.list_folder_dashboards():
                uid = str(item.get("uid") or "")
                if uid and uid not in active_uids:
                    if await state.grafana.delete_dashboard(uid):
                        log.info("removed stale AI dashboard %s", uid)
            for key in [k for k, value in state.dashboards.items() if value.get("uid") not in active_uids]:
                state.dashboards.pop(key, None)
        if settings.auto_generate_dashboards or not auto:
            for record in state.services.values():
                needs_dashboard = (
                    force
                    or not record.dashboard_uid
                    or record.dashboard_signature != record.profile_signature
                )
                if not needs_dashboard:
                    continue
                if not record.dashboard_uid and auto and not settings.auto_generate_dashboards:
                    continue
                result = await _generate_dashboard(state, record)
                if result:
                    generated.append(result)
        state.last_discovery = _iso()
        state.discovery_error = errors[0] if errors else None
        state.discovery_cycle += 1
        log.info(
            "discovery cycle %s: %s service(s), %s dashboard(s) generated/updated, %s error(s)",
            state.discovery_cycle,
            len(state.services),
            len(generated),
            len(errors),
        )
        return {
            "services": [record.public(settings) for record in state.services.values()],
            "generated": generated,
            "errors": errors,
            "last_discovery": state.last_discovery,
            "cycle": state.discovery_cycle,
        }


async def discovery_loop(state: AppState) -> None:
    settings = state.settings
    while True:
        try:
            await run_discovery(state, auto=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep the loop alive through transient failures
            state.discovery_error = f"{type(exc).__name__}: {str(exc)[:180]}"
            log.exception("unexpected discovery loop failure")
        await asyncio.sleep(settings.discovery_interval_seconds)


# --------------------------------------------------------------------- auto-triage from alerts
def _normalize_alert(alert: dict[str, Any], received_at: str) -> dict[str, Any]:
    labels = alert.get("labels") or {}
    annotations = alert.get("annotations") or {}
    service = str(labels.get("service_name") or labels.get("service") or labels.get("app") or "")
    return {
        "fingerprint": str(alert.get("fingerprint") or ""),
        "status": str(alert.get("status") or "firing"),
        "alertname": str(labels.get("alertname") or "unknown"),
        "severity": str(labels.get("severity") or "warning"),
        "service_name": service,
        "job": str(labels.get("job") or ""),
        "summary": str(annotations.get("summary") or "")[:300],
        "description": str(annotations.get("description") or "")[:600],
        "starts_at": str(alert.get("startsAt") or ""),
        "ends_at": str(alert.get("endsAt") or ""),
        "received_at": received_at,
        "triage": None,
    }


async def _auto_triage(state: AppState, alert: dict[str, Any]) -> None:
    settings = state.settings
    service = alert["service_name"]
    try:
        async with state.triage_semaphore:
            info = next((r for r in state.services.values() if r.name == service), None)
            environment = (info.environment if info else "") or None
            request = TriageRequest(
                service=service,
                environment=environment,
                window_minutes=settings.triage_window_minutes,
                use_llm=True,
                symptom=f"{alert['alertname']}: {alert.get('summary', '')}"[:500],
            )
            result = await state.engine.triage(request)
            result["trigger"] = "alertmanager"
            result["alert"] = {
                "alertname": alert["alertname"],
                "severity": alert["severity"],
                "summary": alert.get("summary", ""),
                "received_at": alert.get("received_at"),
            }
            state.triage_history.appendleft(result)
            for entry in state.alerts:
                if (
                    entry.get("service_name") == service
                    and entry.get("status") == "firing"
                    and entry.get("triage") is None
                ):
                    entry["triage"] = {
                        "category": result["category"],
                        "likely_cause": result["likely_cause"],
                        "summary": result["summary"],
                        "confidence": result["confidence"],
                        "mode": result["mode"],
                        "generated_at": result["generated_at"],
                    }
            if settings.annotate_incidents:
                uid = info.dashboard_uid if info else None
                text = (
                    f"AI triage · {service} · {result['category']} · {result['likely_cause']} "
                    f"(confidence {result['confidence']:.0%}, {result['mode']})"
                )
                payload: dict[str, Any] = {
                    "text": text[:1800],
                    "tags": ["ai-triage", service, alert["alertname"]],
                    "time": int(time.time() * 1000),
                }
                if uid:
                    payload["dashboardUID"] = uid
                await state.grafana.create_annotation(payload)
            log.info(
                "auto-triage complete for %s via %s: %s (%s)",
                service,
                alert["alertname"],
                result["likely_cause"][:120],
                result["mode"],
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.exception("auto-triage failed for %s: %s", service, exc)


# --------------------------------------------------------------------- FastAPI app
@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()
    state = AppState(settings)
    app.state.ctx = state
    log.info(
        "AIOps starting: llm=%s, discovery_interval=%ss, auto_generate=%s, auto_triage=%s",
        settings.llm_status,
        settings.discovery_interval_seconds,
        settings.auto_generate_dashboards,
        settings.auto_triage,
    )
    state.loop_task = asyncio.create_task(discovery_loop(state))
    try:
        yield
    finally:
        await state.close()


app = FastAPI(
    title="AIOps Observability Sidecar",
    version=VERSION,
    description="Evidence-first AI triage and auto-generated service dashboards for the OTel observability stack.",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
        "img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'"
    )
    return response


def get_state(request: Request) -> AppState:
    return request.app.state.ctx


# --------------------------------------------------------------------- health & status
@app.get("/health")
async def health(request: Request) -> dict[str, Any]:
    state = get_state(request)
    return {
        "status": "ok",
        "service": "aiops",
        "version": VERSION,
        "llm": state.settings.llm_status,
        "services": len(state.services),
        "uptime_seconds": int(time.time() - STARTED_AT),
    }


@app.get("/ready")
async def ready(request: Request) -> Any:
    state = get_state(request)
    checks = await asyncio.gather(
        state.prometheus.ready(),
        state.loki.ready(),
        state.tempo.ready(),
        state.grafana.health(),
        return_exceptions=True,
    )
    names = ("prometheus", "loki", "tempo", "grafana")
    backends = {name: bool(value) if not isinstance(value, Exception) else False for name, value in zip(names, checks)}
    payload = {"status": "ready" if all(backends.values()) else "degraded", "backends": backends}
    from fastapi.responses import JSONResponse

    return JSONResponse(payload, status_code=200 if all(backends.values()) else 503)


@app.get("/api/status")
async def status(request: Request) -> dict[str, Any]:
    state = get_state(request)
    settings = state.settings
    checks = await asyncio.gather(
        state.prometheus.ready(),
        state.loki.ready(),
        state.tempo.ready(),
        state.grafana.health(),
        return_exceptions=True,
    )
    names = ("prometheus", "loki", "tempo", "grafana")
    backends = {name: bool(value) if not isinstance(value, Exception) else False for name, value in zip(names, checks)}
    return {
        "service": "aiops",
        "version": VERSION,
        "llm": {
            "enabled": settings.llm_enabled,
            "mode": settings.llm_status,
            "model": settings.ai_model if settings.llm_enabled else None,
        },
        "auto_generate_dashboards": settings.auto_generate_dashboards,
        "auto_triage": settings.auto_triage,
        "annotate_incidents": settings.annotate_incidents,
        "discovery_interval_seconds": settings.discovery_interval_seconds,
        "triage_window_minutes": settings.triage_window_minutes,
        "backends": backends,
        "services_discovered": len(state.services),
        "dashboards": len(state.dashboards),
        "last_discovery": state.last_discovery,
        "discovery_cycle": state.discovery_cycle,
        "discovery_error": state.discovery_error,
        "public_grafana_url": settings.public_grafana_url,
        "public_aiops_url": settings.public_aiops_url,
        "uptime_seconds": int(time.time() - STARTED_AT),
    }


# --------------------------------------------------------------------- services & dashboards
@app.get("/api/services")
async def services(request: Request) -> dict[str, Any]:
    state = get_state(request)
    settings = state.settings
    items = [record.public(settings) for record in state.services.values()]
    items.sort(key=lambda item: (item["environment"], item["service"]))
    return {
        "services": items,
        "count": len(items),
        "last_discovery": state.last_discovery,
        "discovery_error": state.discovery_error,
        "llm": {"enabled": settings.llm_enabled, "mode": settings.llm_status},
    }


@app.post("/api/discover/refresh")
async def refresh_discovery(request: Request, force: bool = Query(default=False)) -> dict[str, Any]:
    state = get_state(request)
    result = await run_discovery(state, auto=False, force=force)
    return result


from pydantic import BaseModel, Field  # noqa: E402


class DashboardGenerateRequest(BaseModel):
    service: str | None = Field(default=None, max_length=128)
    environment: str | None = Field(default=None, max_length=128)
    force: bool = True


@app.post("/api/dashboards/generate")
async def generate_dashboards(request: Request, body: DashboardGenerateRequest | None = None) -> dict[str, Any]:
    state = get_state(request)
    body = body or DashboardGenerateRequest()
    if not state.services:
        await run_discovery(state, auto=True, force=False)
    generated: list[dict[str, Any]] = []
    errors: list[str] = []
    if body.service:
        candidates = [
            record
            for record in state.services.values()
            if record.name == body.service
            and (body.environment is None or record.environment == body.environment)
        ]
        if not candidates:
            raise HTTPException(status_code=404, detail=f"service '{body.service}' is not currently discovered")
        record = candidates[0]
        record.profile_signature = record.profile_signature  # unchanged; force=True regenerates
        result = await _generate_dashboard(state, record)
        if result:
            generated.append(result)
        else:
            errors.append(record.dashboard_error or "dashboard generation failed")
    else:
        for record in state.services.values():
            result = await _generate_dashboard(state, record)
            if result:
                generated.append(result)
            else:
                errors.append(f"{record.name}: {record.dashboard_error or 'dashboard generation failed'}")
    return {
        "generated": generated,
        "errors": errors,
        "services": [record.public(state.settings) for record in state.services.values()],
    }


@app.get("/api/dashboards")
async def list_dashboards(request: Request) -> dict[str, Any]:
    state = get_state(request)
    return {"dashboards": list(state.dashboards.values()), "count": len(state.dashboards)}


# --------------------------------------------------------------------- triage & ask
@app.post("/api/triage")
async def triage(request: Request, body: TriageRequest) -> dict[str, Any]:
    state = get_state(request)
    result = await state.engine.triage(body)
    result["trigger"] = "manual"
    state.triage_history.appendleft(result)
    return result


@app.post("/api/ask")
async def ask(request: Request, body: AskRequest) -> dict[str, Any]:
    state = get_state(request)
    return await state.engine.ask(body)


@app.get("/api/triage/history")
async def triage_history(request: Request, limit: int = Query(default=10, ge=1, le=30)) -> dict[str, Any]:
    state = get_state(request)
    return {"history": list(state.triage_history)[:limit]}


# --------------------------------------------------------------------- alerts
@app.get("/api/alerts")
async def list_alerts(request: Request, limit: int = Query(default=40, ge=1, le=120)) -> dict[str, Any]:
    state = get_state(request)
    active: dict[str, dict[str, Any]] = {}
    for entry in state.alerts:
        key = entry.get("fingerprint") or f"{entry.get('alertname')}:{entry.get('service_name')}:{entry.get('status')}"
        if key not in active:
            active[key] = entry
    return {
        "alerts": list(state.alerts)[:limit],
        "active": [entry for entry in active.values() if entry.get("status") == "firing"],
        "count": len(state.alerts),
    }


@app.post("/api/alerts/webhook")
async def alerts_webhook(request: Request) -> dict[str, Any]:
    """Alertmanager webhook receiver. Returns immediately; triage runs in background."""
    state = get_state(request)
    settings = state.settings
    try:
        payload = await request.json()
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="invalid JSON payload")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="expected a JSON object")
    alerts = payload.get("alerts")
    if not isinstance(alerts, list):
        alerts = []
    received_at = _iso()
    normalized = [_normalize_alert(alert, received_at) for alert in alerts if isinstance(alert, dict)]
    scheduled: list[str] = []
    now = time.monotonic()
    for alert in normalized:
        state.alerts.appendleft(alert)
        service = alert["service_name"]
        if alert["status"] != "firing" or not service or not settings.auto_triage:
            continue
        last = state.last_auto_triage.get(service, 0.0)
        if now - last < settings.auto_triage_cooldown_seconds:
            continue
        state.last_auto_triage[service] = now
        state.spawn(_auto_triage(state, alert))
        scheduled.append(service)
    return {
        "status": "received",
        "alerts": len(normalized),
        "firing": sum(1 for a in normalized if a["status"] == "firing"),
        "scheduled_triages": scheduled,
    }


# --------------------------------------------------------------------- explore links
def _explore_url(settings: Settings, ds_uid: str, ds_type: str, query_obj: dict[str, Any], start: str = "now-1h", end: str = "now") -> str:
    pane = {
        "a": {
            "datasource": ds_uid,
            "queries": [{"refId": "A", "datasource": {"uid": ds_uid, "type": ds_type}, **query_obj}],
            "range": {"from": start, "to": end},
        }
    }
    panes = quote(json.dumps(pane, separators=(",", ":")), safe="")
    return f"{settings.public_grafana_url}/explore?orgId=1&schemaVersion=1&panes={panes}"


@app.get("/api/explore-links")
async def explore_links(
    request: Request,
    service: str = Query(min_length=1, max_length=128),
    environment: str | None = Query(default=None, max_length=128),
) -> dict[str, Any]:
    state = get_state(request)
    settings = state.settings
    svc = q.quote_label(service)
    env = environment or None
    if env in ("default", ""):
        env = None
    return {
        "service": service,
        "environment": env,
        "prometheus": _explore_url(
            settings,
            "prometheus",
            "prometheus",
            {"expr": q.error_ratio(settings, svc, "5m", env), "queryType": "range"},
        ),
        "loki": _explore_url(
            settings,
            "loki",
            "loki",
            {"expr": q.log_error_selector(svc, env), "queryType": "range"},
        ),
        "tempo": _explore_url(
            settings,
            "tempo",
            "tempo",
            {"queryType": "traceql", "query": q.tempo_errors(service)},
        ),
    }


if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="ui")
