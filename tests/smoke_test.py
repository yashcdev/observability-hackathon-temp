#!/usr/bin/env python3
"""End-to-end smoke test against a running stack (Docker Compose).

Usage:
    python tests/smoke_test.py                 # fast checks (~30-90s with retries)
    python tests/smoke_test.py --incident      # also inject a fault and verify alert -> AIOps auto-triage -> Grafana annotation
    python tests/smoke_test.py --json          # machine-readable summary

Endpoints default to http://localhost:<port>; override with env vars:
GRAFANA_URL, PROMETHEUS_URL, ALERTMANAGER_URL, LOKI_URL, TEMPO_URL,
COLLECTOR_URL, AIOPS_URL, CHECKOUT_URL, INVENTORY_URL,
GRAFANA_USER, GRAFANA_PASSWORD, SMOKE_TIMEOUT_SECONDS.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

GRAFANA = os.getenv("GRAFANA_URL", "http://localhost:3000").rstrip("/")
PROMETHEUS = os.getenv("PROMETHEUS_URL", "http://localhost:9090").rstrip("/")
ALERTMANAGER = os.getenv("ALERTMANAGER_URL", "http://localhost:9093").rstrip("/")
LOKI = os.getenv("LOKI_URL", "http://localhost:3100").rstrip("/")
TEMPO = os.getenv("TEMPO_URL", "http://localhost:3200").rstrip("/")
COLLECTOR = os.getenv("COLLECTOR_URL", "http://localhost:13133").rstrip("/")
AIOPS = os.getenv("AIOPS_URL", "http://localhost:8088").rstrip("/")
CHECKOUT = os.getenv("CHECKOUT_URL", "http://localhost:8089").rstrip("/")
INVENTORY = os.getenv("INVENTORY_URL", "http://localhost:8082").rstrip("/")
GRAFANA_USER = os.getenv("GRAFANA_USER", "admin")
GRAFANA_PASSWORD = os.getenv("GRAFANA_PASSWORD", "admin")
DEFAULT_TIMEOUT = float(os.getenv("SMOKE_TIMEOUT_SECONDS", "180"))
GRAFANA_AUTH = "Basic " + base64.b64encode(f"{GRAFANA_USER}:{GRAFANA_PASSWORD}".encode()).decode()

STATIC_DASHBOARDS = {
    "platform-overview",
    "service-360",
    "collector-health",
    "infrastructure",
    "synthetic-monitoring",
    "slo-alerts",
    "runtime-python",
    "runtime-nodejs",
    "runtime-jvm",
    "runtime-go",
}
EXPECTED_JOBS = {
    "prometheus",
    "alertmanager",
    "blackbox",
    "loki",
    "tempo",
    "otel-collector-internal",
    "otel-collector-metrics",
    "synthetic-health",
}


class SmokeFailure(AssertionError):
    pass


def request(
    method: str,
    url: str,
    *,
    json_body: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, str], str]:
    data = json.dumps(json_body).encode() if json_body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Accept": "application/json", **(headers or {})})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def get_json(url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0) -> tuple[int, Any]:
    status, _, text = request("GET", url, headers=headers, timeout=timeout)
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def grafana_headers() -> dict[str, str]:
    return {"Authorization": GRAFANA_AUTH}


def prom_query(expr: str) -> list[dict[str, Any]]:
    status, data = get_json(f"{PROMETHEUS}/api/v1/query?{urllib.parse.urlencode({'query': expr})}")
    if status != 200 or not isinstance(data, dict) or data.get("status") != "success":
        raise SmokeFailure(f"Prometheus query failed ({status}): {str(data)[:200]}")
    return data["data"]["result"]


def prom_scalar(expr: str) -> float | None:
    result = prom_query(expr)
    if not result:
        return None
    try:
        return float(result[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def loki_entries(query: str, minutes: int = 15, limit: int = 200) -> list[dict[str, Any]]:
    end_ns = time.time_ns()
    start_ns = end_ns - minutes * 60 * 1_000_000_000
    params = {"query": query, "limit": str(limit), "start": str(start_ns), "end": str(end_ns), "direction": "backward"}
    status, data = get_json(f"{LOKI}/loki/api/v1/query_range?{urllib.parse.urlencode(params)}")
    if status != 200 or not isinstance(data, dict) or data.get("status") != "success":
        raise SmokeFailure(f"Loki query failed ({status}): {str(data)[:200]}")
    entries: list[dict[str, Any]] = []
    for stream in data.get("data", {}).get("result", []) or []:
        labels = stream.get("stream") or {}
        for raw in stream.get("values") or []:
            metadata = raw[2] if len(raw) > 2 and isinstance(raw[2], dict) else {}
            entries.append(
                {
                    "timestamp": raw[0],
                    "line": raw[1],
                    "labels": labels,
                    "metadata": metadata,
                    "trace_id": metadata.get("trace_id") or labels.get("trace_id"),
                    "severity": metadata.get("severity_text") or labels.get("severity_text"),
                }
            )
    return entries


def tempo_search(traceql: str, minutes: int = 30, limit: int = 10) -> list[dict[str, Any]]:
    end = int(time.time())
    params = {"q": traceql, "start": str(end - minutes * 60), "end": str(end), "limit": str(limit)}
    status, data = get_json(f"{TEMPO}/api/search?{urllib.parse.urlencode(params)}")
    if status != 200 or not isinstance(data, dict):
        raise SmokeFailure(f"Tempo search failed ({status}): {str(data)[:200]}")
    return data.get("traces") or []


def wait_for(
    description: str,
    predicate: Callable[[], tuple[bool, str]],
    *,
    timeout: float,
    interval: float = 3.0,
) -> tuple[bool, str]:
    deadline = time.time() + timeout
    last_detail = ""
    while True:
        try:
            ok, detail = predicate()
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        if ok:
            return True, detail
        last_detail = detail
        if time.time() >= deadline:
            return False, f"{description} not satisfied within {int(timeout)}s: {last_detail}"
        time.sleep(interval)


def run_smoke(incident: bool = False) -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        results.append({"name": name, "ok": bool(condition), "detail": detail})
        status = "PASS" if condition else "FAIL"
        print(f"[{status}] {name}" + (f" — {detail}" if detail and not condition else ""))

    def checked_wait(name: str, fn: Callable[[], tuple[bool, str]], timeout: float = DEFAULT_TIMEOUT) -> bool:
        ok, detail = wait_for(name, fn, timeout=timeout)
        check(name, ok, detail)
        return ok

    # ---- 1. Health endpoints
    for name, url, extra in [
        ("Grafana /api/health", f"{GRAFANA}/api/health", None),
        ("Prometheus /-/ready", f"{PROMETHEUS}/-/ready", None),
        ("Alertmanager /-/ready", f"{ALERTMANAGER}/-/ready", None),
        ("Loki /ready", f"{LOKI}/ready", None),
        ("Tempo /ready", f"{TEMPO}/ready", None),
        ("OTel Collector /healthz", f"{COLLECTOR}/healthz", None),
        ("AIOps /health", f"{AIOPS}/health", None),
        ("AIOps /ready", f"{AIOPS}/ready", None),
        ("checkout-api /health", f"{CHECKOUT}/health", None),
        ("inventory-api /health", f"{INVENTORY}/health", None),
    ]:
        status, _, body = request("GET", url)
        ok = status == 200
        if name == "Grafana /api/health":
            ok = ok and '"database":"ok"' in body.replace(" ", "")
        if name == "AIOps /ready":
            ok = ok and '"status":"ready"' in body.replace(" ", "")
        check(name, ok, f"HTTP {status}: {body[:120]}")

    status, headers, body = request("GET", f"{AIOPS}/")
    csp = {k.lower(): v for k, v in headers.items()}.get("content-security-policy", "")
    check("AIOps UI serves HTML with CSP", status == 200 and "AIOps Console" in body and "default-src 'self'" in csp, f"HTTP {status}")

    # ---- 2. Prometheus targets
    def targets_ready() -> tuple[bool, str]:
        status, data = get_json(f"{PROMETHEUS}/api/v1/targets")
        if status != 200 or not isinstance(data, dict):
            return False, f"HTTP {status}"
        active = data.get("data", {}).get("activeTargets", [])
        up_jobs = {t["labels"].get("job") for t in active if t.get("health") == "up"}
        down = [(t["labels"].get("job"), t.get("lastError", "")[:80]) for t in active if t.get("health") != "up"]
        missing = EXPECTED_JOBS - up_jobs
        return (not missing and not down), f"missing={sorted(missing)} down={down}"

    checked_wait("Prometheus scrape targets all UP", targets_ready)

    # ---- 3. Telemetry flow: span metrics, service graph, recording rules
    def telemetry_ready() -> tuple[bool, str]:
        checkout = prom_scalar('sum(traces_span_metrics_calls_total{service_name="checkout-api", span_kind="SPAN_KIND_SERVER"})') or 0
        inventory = prom_scalar('sum(traces_span_metrics_calls_total{service_name="inventory-api", span_kind="SPAN_KIND_SERVER"})') or 0
        edge = prom_scalar('sum(traces_service_graph_request_total{client="checkout-api", server="inventory-api"})') or 0
        db_edge = prom_scalar('sum(traces_service_graph_request_total{client="inventory-api", server="inventory"})') or 0
        ratio = prom_scalar("service:span_error_ratio:ratio2m")
        return (
            checkout > 0 and inventory > 0 and edge > 0 and db_edge > 0 and ratio is not None,
            f"calls checkout={checkout:.0f} inventory={inventory:.0f} edges={edge:.0f} db_edges={db_edge:.0f}",
        )

    checked_wait("Span metrics + service graph flowing for both demo services", telemetry_ready)

    rules_status, rules_data = get_json(f"{PROMETHEUS}/api/v1/rules")
    rule_names: set[str] = set()
    if rules_status == 200 and isinstance(rules_data, dict):
        for group in rules_data.get("data", {}).get("groups", []):
            for rule in group.get("rules", []):
                rule_names.add(rule.get("name") or "")
    expected_rules = {
        "service:span_error_ratio:ratio2m",
        "service:slo_error_budget_burn5m",
        "ServiceHighErrorRate",
        "ServiceHighLatencyP95",
        "NoServiceSpansFlowing",
        "CollectorExporterQueueNearCapacity",
        "CollectorExporterDroppingData",
        "SyntheticProbeFailing",
    }
    check("Prometheus recording + alert rules loaded", expected_rules.issubset(rule_names), f"missing={sorted(expected_rules - rule_names)}")

    # ---- 4. Loki logs + cross-service trace correlation
    def logs_ready() -> tuple[bool, str]:
        checkout_logs = loki_entries('{service_name="checkout-api"}', minutes=15, limit=200)
        inventory_logs = loki_entries('{service_name="inventory-api"}', minutes=15, limit=200)
        checkout_traces = {e["trace_id"] for e in checkout_logs if e.get("trace_id")}
        inventory_traces = {e["trace_id"] for e in inventory_logs if e.get("trace_id")}
        common = checkout_traces & inventory_traces
        severities = {e.get("severity") for e in checkout_logs + inventory_logs if e.get("severity")}
        return (
            bool(common) and bool(severities),
            f"checkout_logs={len(checkout_logs)} inventory_logs={len(inventory_logs)} common_trace_ids={len(common)} severities={sorted(str(s) for s in severities)}",
        )

    checked_wait("Loki OTLP logs for both services with shared trace_id (log↔trace correlation)", logs_ready)

    # ---- 5. Tempo traces
    def tempo_ready() -> tuple[bool, str]:
        slow = tempo_search('{ resource.service.name = "checkout-api" && duration > 1s }', minutes=20, limit=5)
        any_trace = tempo_search('{ resource.service.name = "inventory-api" }', minutes=20, limit=5)
        return bool(slow) and bool(any_trace), f"slow_checkout={len(slow)} inventory_traces={len(any_trace)}"

    checked_wait("Tempo TraceQL search returns traces for demo services", tempo_ready)

    # ---- 6. Grafana provisioning, generated dashboards, datasources
    for uid in ("prometheus", "loki", "tempo"):
        status, data = get_json(f"{GRAFANA}/api/datasources/uid/{uid}/health", headers=grafana_headers())
        check(f"Grafana datasource health: {uid}", status == 200 and isinstance(data, dict) and data.get("status") == "OK", f"HTTP {status}: {str(data)[:120]}")
    status, _, body = request("GET", f"{GRAFANA}/api/datasources/proxy/uid/alertmanager/api/v2/status", headers=grafana_headers())
    check("Grafana Alertmanager datasource proxy works", status == 200 and "cluster" in body, f"HTTP {status}")

    status, data = get_json(f"{GRAFANA}/api/search?type=dash-db&limit=500", headers=grafana_headers())
    found = {item.get("uid"): item for item in data} if status == 200 and isinstance(data, list) else {}
    check("Static dashboards provisioned", STATIC_DASHBOARDS.issubset(found), f"missing={sorted(STATIC_DASHBOARDS - set(found))}")
    provisioned_ok = True
    provisioned_detail = []
    for uid in sorted(STATIC_DASHBOARDS):
        status, payload = get_json(f"{GRAFANA}/api/dashboards/uid/{uid}", headers=grafana_headers())
        if status != 200 or not isinstance(payload, dict) or not (payload.get("meta") or {}).get("provisioned"):
            provisioned_ok = False
            provisioned_detail.append(f"{uid}:HTTP{status}")
    check("Static dashboards are file-provisioned", provisioned_ok, ",".join(provisioned_detail))

    generated_ok = {"ai-checkout-api", "ai-inventory-api"}.issubset(found)
    if not generated_ok:
        generated_ok, generated_detail = wait_for(
            "AI generated dashboards",
            lambda: (
                {"ai-checkout-api", "ai-inventory-api"}.issubset(
                    {x.get("uid") for x in (get_json(f"{GRAFANA}/api/search?type=dash-db&limit=500", headers=grafana_headers())[1] or [])}
                ),
                "waiting for AIOps discovery",
            ),
            timeout=90,
        )
    else:
        generated_detail = ""
    check("AI-generated per-service dashboards exist", generated_ok, generated_detail)

    # ---- 7. AIOps API
    status, aiops_status = get_json(f"{AIOPS}/api/status")
    check(
        "AIOps status reports ready backends",
        status == 200 and isinstance(aiops_status, dict) and all(aiops_status.get("backends", {}).values()),
        str(aiops_status.get("backends") if isinstance(aiops_status, dict) else aiops_status)[:160],
    )
    status, services_payload = get_json(f"{AIOPS}/api/services")
    services = {item["service"]: item for item in (services_payload.get("services", []) if isinstance(services_payload, dict) else [])}
    demo_ok = (
        status == 200
        and services.get("checkout-api", {}).get("runtime") == "python"
        and services.get("inventory-api", {}).get("runtime") == "nodejs"
        and all(services.get(name, {}).get("signals", {}).get("traces") for name in ("checkout-api", "inventory-api"))
        and all(services.get(name, {}).get("signals", {}).get("logs") for name in ("checkout-api", "inventory-api"))
        and bool(services.get("checkout-api", {}).get("dashboard_url"))
    )
    check("AIOps discovers demo services, runtimes and dashboards", demo_ok, f"services={sorted(services)}")

    triage_ok = False
    triage_detail = ""
    for _ in range(8):
        status, triage = get_json_post(f"{AIOPS}/api/triage", {"service": "checkout-api", "environment": "local", "window_minutes": 30, "use_llm": True})
        if status == 200 and isinstance(triage, dict):
            required = {"summary", "likely_cause", "category", "confidence", "evidence", "next_steps", "generated_queries", "mode"}
            triage_ok = (
                required.issubset(triage)
                and triage["mode"] in ("heuristic", "llm")
                and len(triage["evidence"]) >= 4
                and bool(triage["likely_cause"])
                and {q["kind"] for q in triage["generated_queries"]} >= {"promql", "logql", "traceql"}
                and 0 <= float(triage["confidence"]) <= 1
            )
            triage_detail = f"mode={triage.get('mode')} category={triage.get('category')} confidence={triage.get('confidence')}"
            if triage_ok:
                break
        else:
            triage_detail = f"HTTP {status}: {str(triage)[:160]}"
        time.sleep(3)
    check("AIOps triage returns evidence-backed RCA", triage_ok, triage_detail)

    status, answer = get_json_post(f"{AIOPS}/api/ask", {"question": "Where is latency coming from?", "service": "checkout-api", "environment": "local", "window_minutes": 30, "use_llm": True})
    check(
        "AIOps ask answers from telemetry evidence",
        status == 200 and isinstance(answer, dict) and bool(answer.get("answer")) and bool(answer.get("cited_evidence_ids")),
        f"HTTP {status}: {str(answer)[:160]}",
    )

    status, links = get_json(f"{AIOPS}/api/explore-links?service=checkout-api&environment=local")
    check(
        "AIOps explore links built for Prometheus/Loki/Tempo",
        status == 200 and isinstance(links, dict) and all(str(links.get(k, "")).startswith(GRAFANA + "/explore") for k in ("prometheus", "loki", "tempo")),
        f"HTTP {status}",
    )

    # Alertmanager webhook path (resolved alert is stored, no auto-triage scheduled)
    fingerprint = f"smoke-{int(time.time())}"
    status, _, body = request(
        "POST",
        f"{AIOPS}/api/alerts/webhook",
        json_body={
            "receiver": "aiops-webhook",
            "status": "resolved",
            "alerts": [
                {
                    "status": "resolved",
                    "labels": {"alertname": "SmokeTestResolved", "severity": "warning", "service_name": "checkout-api"},
                    "annotations": {"summary": "smoke test synthetic resolved alert"},
                    "startsAt": "2026-01-01T00:00:00Z",
                    "endsAt": "2026-01-01T00:05:00Z",
                    "fingerprint": fingerprint,
                }
            ],
        },
    )
    status2, alerts_payload = get_json(f"{AIOPS}/api/alerts?limit=40")
    stored = any(a.get("fingerprint") == fingerprint for a in (alerts_payload.get("alerts", []) if isinstance(alerts_payload, dict) else []))
    check("Alertmanager webhook accepted and alert stored", status == 200 and status2 == 200 and stored, f"HTTP {status}: {body[:120]}")

    # ---- 8. Optional incident flow
    if incident:
        request("POST", f"{CHECKOUT}/admin/fault", json_body={"payment_error_rate": 0.5, "payment_delay_ms": 200, "duration_seconds": 90})
        try:
            def triage_shows_failure() -> tuple[bool, str]:
                status, data = get_json_post(
                    f"{AIOPS}/api/triage",
                    {"service": "checkout-api", "environment": "local", "window_minutes": 30, "use_llm": True},
                )
                if status != 200 or not isinstance(data, dict):
                    return False, f"HTTP {status}"
                ok = data.get("category") == "dependency_failure" and ("timeout" in str(data.get("likely_cause", "")).lower() or "timeout" in str(data.get("summary", "")).lower())
                return ok, f"category={data.get('category')} cause={str(data.get('likely_cause'))[:80]}"

            checked_wait("Incident: triage classifies payment timeout as dependency_failure", triage_shows_failure, timeout=120)

            def alert_firing() -> tuple[bool, str]:
                status, alerts = get_json(f"{ALERTMANAGER}/api/v2/alerts")
                if status != 200 or not isinstance(alerts, list):
                    return False, f"HTTP {status}"
                names = [a.get("labels", {}).get("alertname") for a in alerts if a.get("labels", {}).get("service_name") == "checkout-api"]
                return "ServiceHighErrorRate" in names, f"active={names}"

            checked_wait("Incident: ServiceHighErrorRate reaches Alertmanager", alert_firing, timeout=180)

            def auto_triaged() -> tuple[bool, str]:
                status, history = get_json(f"{AIOPS}/api/triage/history?limit=10")
                if status != 200 or not isinstance(history, dict):
                    return False, f"HTTP {status}"
                auto = [h for h in history.get("history", []) if h.get("trigger") == "alertmanager"]
                return bool(auto), f"auto_triage_entries={len(auto)}"

            checked_wait("Incident: Alertmanager webhook triggers AIOps auto-triage", auto_triaged, timeout=90)

            def annotation_created() -> tuple[bool, str]:
                status, annotations = get_json(f"{GRAFANA}/api/annotations?limit=50&type=annotation", headers=grafana_headers())
                if status != 200 or not isinstance(annotations, list):
                    return False, f"HTTP {status}"
                hits = [a for a in annotations if "ai-triage" in (a.get("tags") or []) and "checkout-api" in (a.get("tags") or [])]
                return bool(hits), f"matching_annotations={len(hits)}"

            checked_wait("Incident: Grafana annotation posted with AI triage result", annotation_created, timeout=60)
        finally:
            request("POST", f"{CHECKOUT}/admin/fault", json_body={"reset": True})

    failures = [r for r in results if not r["ok"]]
    summary = {
        "ok": not failures,
        "passed": len(results) - len(failures),
        "failed": len(failures),
        "results": results,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    print(f"\nSmoke test: {summary['passed']}/{len(results)} checks passed")
    if failures:
        print("Failures:")
        for item in failures:
            print(f"  - {item['name']}: {item['detail']}")
    return summary


def get_json_post(url: str, payload: Any, timeout: float = 60.0) -> tuple[int, Any]:
    status, _, text = request("POST", url, json_body=payload, timeout=timeout)
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--incident", action="store_true", help="inject a fault and verify alert -> auto-triage -> annotation")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON only")
    args = parser.parse_args(argv)
    summary = run_smoke(incident=args.incident)
    if args.json:
        print(json.dumps(summary, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
