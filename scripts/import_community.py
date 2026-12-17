#!/usr/bin/env python3
"""Optionally import verified community dashboards from grafana.com.

Dashboards are downloaded at runtime from grafana.com and imported into the
"Community (optional)" Grafana folder with rewritten datasource UIDs. Nothing
third-party is redistributed in this repository — review each upstream licence
before importing (see docs/COMMUNITY_DASHBOARDS.md).

Usage:
    python scripts/import_community.py --list
    python scripts/import_community.py --id 22035 --id 18812
    python scripts/import_community.py --id 15983 --dry-run
Environment:
    GRAFANA_URL (default http://localhost:3000)
    GRAFANA_USER / GRAFANA_PASSWORD (default admin / admin) or GRAFANA_TOKEN
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

GRAFANA = os.getenv("GRAFANA_URL", "http://localhost:3000").rstrip("/")
GRAFANA_USER = os.getenv("GRAFANA_USER", "admin")
GRAFANA_PASSWORD = os.getenv("GRAFANA_PASSWORD", "admin")
GRAFANA_TOKEN = os.getenv("GRAFANA_TOKEN", "")
FOLDER_UID = os.getenv("GRAFANA_COMMUNITY_FOLDER_UID", "community")
FOLDER_TITLE = os.getenv("GRAFANA_COMMUNITY_FOLDER_TITLE", "Community (optional)")

# Verified against grafana.com API / upstream repositories on 2026-12-17.
# Revisions move over time; pin the revision you reviewed.
CATALOG: dict[int, dict[str, Any]] = {
    15983: {
        "title": "OpenTelemetry Collector",
        "revision": 31,
        "license": "GPL-3.0 (upstream repo)",
        "fit": "Prometheus-only Collector self-monitoring. Uses a datasource variable and `job` filter; may need edits for 0.167 internal metric names. GPL: review before redistributing modified JSON.",
    },
    19419: {
        "title": "OpenTelemetry APM (span metrics)",
        "revision": 6,
        "license": "not declared upstream",
        "fit": "Expects traces_span_metrics_* and http_method/http_route/http_status_code dimensions. Our span_metrics allowlist uses stable http.request.method / http.response.status_code, so filter panels to route/duration or add those dimensions.",
    },
    18812: {
        "title": "JVM Overview (OpenTelemetry)",
        "revision": 4,
        "license": "not declared upstream",
        "fit": "Use with Java apps instrumented by the OpenTelemetry Java agent (jvm_* metrics). Our Runtime: JVM template covers the core signals natively.",
    },
    22035: {
        "title": "Go Runtime (OpenTelemetry)",
        "revision": 1,
        "license": "MIT",
        "fit": "Use with Go OTel runtime instrumentation (go_* metrics). Our Runtime: Go template covers core signals natively.",
    },
    13659: {
        "title": "Blackbox Exporter (HTTP prober)",
        "revision": 1,
        "license": "not declared upstream",
        "fit": "Minimal Blackbox view; adjust `job`/`instance` filters for synthetic-health / synthetic-external.",
    },
    16124: {
        "title": "Blackbox Exporter (2026 mixin)",
        "revision": 7,
        "license": "MIT",
        "fit": "Richer Blackbox view with optional cluster variable; works with our probe_success/probe_duration_seconds metrics after adjusting job names.",
    },
    4701: {
        "title": "JVM (Micrometer)",
        "revision": 10,
        "license": "Apache-2.0",
        "fit": "Only for apps exposing a classic Micrometer Prometheus endpoint (not OTLP). Needs the `application` label and datasource UID rewrite (handled by this importer).",
    },
    14114: {
        "title": "PostgreSQL Exporter Quickstart",
        "revision": 1,
        "license": "Apache-2.0",
        "fit": "Requires a postgres_exporter sidecar; not shipped by default.",
    },
    15757: {"title": "Kubernetes / Views / Global", "revision": 47, "license": "Apache-2.0", "fit": "Only for clusters with kube-state-metrics, cAdvisor and node-exporter scraped into Prometheus."},
    15758: {"title": "Kubernetes / Views / Namespaces", "revision": 48, "license": "Apache-2.0", "fit": "Kubernetes only (classic KSM/cAdvisor metrics)."},
    15759: {"title": "Kubernetes / Views / Nodes", "revision": 40, "license": "Apache-2.0", "fit": "Kubernetes only (node-exporter/KSM metrics)."},
    15760: {"title": "Kubernetes / Views / Pods", "revision": 43, "license": "Apache-2.0", "fit": "Kubernetes only (cAdvisor/KSM metrics)."},
}


def grafana_headers() -> dict[str, str]:
    if GRAFANA_TOKEN:
        return {"Authorization": f"Bearer {GRAFANA_TOKEN}"}
    raw = base64.b64encode(f"{GRAFANA_USER}:{GRAFANA_PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {raw}"}


def http_json(method: str, path: str, payload: Any = None, *, auth: bool = True, timeout: float = 30.0) -> tuple[int, Any]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(GRAFANA + path, data=data, method=method)
    if auth:
        for key, value in grafana_headers().items():
            req.add_header(key, value)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(body)
            except ValueError:
                return response.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, body


def download_dashboard(dashboard_id: int, revision: int) -> dict[str, Any]:
    url = f"https://grafana.com/api/dashboards/{dashboard_id}/revisions/{revision}/download"
    req = urllib.request.Request(url, headers={"User-Agent": "observability-hackathon-importer/1.0"})
    with urllib.request.urlopen(req, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or "panels" not in data:
        raise ValueError(f"unexpected dashboard payload for id {dashboard_id}")
    return data


def rewrite_datasources(value: Any) -> Any:
    if isinstance(value, str):
        # Common placeholders exported by grafana.com dashboards.
        return (
            value.replace("${DS_PROMETHEUS}", "prometheus")
            .replace("${DS_PROMETHEUS_DATA_SOURCE}", "prometheus")
            .replace("${DS_PROM}", "prometheus")
            .replace("${DS_LOKI}", "loki")
            .replace("${DS_TEMPO}", "tempo")
            .replace("${DS_ALERTMANAGER}", "alertmanager")
        )
    if isinstance(value, list):
        return [rewrite_datasources(item) for item in value]
    if isinstance(value, dict):
        return {key: rewrite_datasources(item) for key, item in value.items()}
    return value


def prepare_dashboard(raw: dict[str, Any], dashboard_id: int) -> dict[str, Any]:
    dashboard = rewrite_datasources(raw)
    dashboard.pop("__inputs", None)
    dashboard.pop("__requires", None)
    dashboard["id"] = None
    dashboard["uid"] = f"community-{dashboard_id}"
    dashboard["version"] = 1
    dashboard["editable"] = True
    dashboard["title"] = f"{dashboard.get('title') or CATALOG[dashboard_id]['title']} · community {dashboard_id}"
    return dashboard


def ensure_folder() -> None:
    status, payload = http_json("GET", f"/api/folders/{FOLDER_UID}")
    if status == 200:
        return
    if status == 404:
        create_status, create_payload = http_json("POST", "/api/folders", {"uid": FOLDER_UID, "title": FOLDER_TITLE})
        if create_status not in (200, 201, 409):
            raise RuntimeError(f"could not create folder: HTTP {create_status} {str(create_payload)[:200]}")
        return
    raise RuntimeError(f"could not check folder: HTTP {status} {str(payload)[:200]}")


def import_one(dashboard_id: int, *, revision: int | None = None, dry_run: bool = False) -> bool:
    meta = CATALOG.get(dashboard_id)
    rev = revision or (meta["revision"] if meta else None)
    if rev is None:
        raise SystemExit(f"dashboard {dashboard_id} is not in the catalog; pass --revision")
    title = meta["title"] if meta else str(dashboard_id)
    print(f"\n#{dashboard_id} {title} (revision {rev})")
    if meta:
        print(f"  licence: {meta['license']}")
        print(f"  fit: {meta['fit']}")
    raw = download_dashboard(dashboard_id, rev)
    dashboard = prepare_dashboard(raw, dashboard_id)
    if dry_run:
        out = os.path.join(os.getcwd(), f"community-{dashboard_id}.json")
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(dashboard, handle, indent=2)
        print(f"  dry-run: wrote {out} (not imported)")
        return True
    ensure_folder()
    status, payload = http_json(
        "POST",
        "/api/dashboards/db",
        {
            "dashboard": dashboard,
            "folderUid": FOLDER_UID,
            "overwrite": True,
            "message": f"community dashboard {dashboard_id} rev {rev}; datasource UIDs rewritten",
        },
    )
    if status not in (200, 201):
        print(f"  FAILED: HTTP {status}: {str(payload)[:300]}")
        return False
    url = payload.get("url") if isinstance(payload, dict) else ""
    print(f"  imported: {GRAFANA}{url} (uid={dashboard['uid']}, revision={rev})")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="list the verified community dashboard catalog and exit")
    parser.add_argument("--id", dest="ids", type=int, action="append", default=[], help="grafana.com dashboard ID to import (repeatable)")
    parser.add_argument("--revision", type=int, default=None, help="override the catalog revision")
    parser.add_argument("--dry-run", action="store_true", help="download and rewrite JSON locally without calling Grafana")
    args = parser.parse_args(argv)
    if args.list:
        for dashboard_id, meta in CATALOG.items():
            print(f"{dashboard_id:>6}  rev {meta['revision']:<3}  {meta['title']}  [{meta['license']}]")
            print(f"          {meta['fit']}")
        print("\nPages: https://grafana.com/grafana/dashboards/<id>/  ·  License notes: docs/COMMUNITY_DASHBOARDS.md")
        return 0
    if not args.ids:
        parser.print_help()
        return 2
    ok = True
    for dashboard_id in args.ids:
        try:
            ok = import_one(dashboard_id, revision=args.revision, dry_run=args.dry_run) and ok
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR importing {dashboard_id}: {type(exc).__name__}: {exc}")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
