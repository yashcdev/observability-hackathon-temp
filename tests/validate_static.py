#!/usr/bin/env python3
"""Static repository checks that do not need Docker or network access.

Run: python tests/validate_static.py
     python tests/validate_static.py --json
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "aiops"))

from app.config import Settings  # noqa: E402
from app.dashboards import build_runtime_dashboard, build_service_dashboard  # noqa: E402

DASHBOARD_DIR = ROOT / "grafana" / "dashboards"
EXPECTED_STATIC = {
    "platform-overview",
    "service-360",
    "collector-health",
    "infrastructure",
    "synthetic-monitoring",
    "slo-alerts",
    "persona-devops",
    "persona-sre",
    "persona-pm",
    "persona-leadership",
    "agentic-llm",
    "runtime-python",
    "runtime-nodejs",
    "runtime-jvm",
    "runtime-go",
}
ALLOWED_PANEL_TYPES = {"row", "stat", "timeseries", "table", "logs", "text", "state-timeline", "gauge", "bargauge", "heatmap"}
ALLOWED_DATASOURCES = {"prometheus", "loki", "tempo", "-- Grafana --", "grafana"}
BUILTIN_VARIABLES = {
    "__rate_interval",
    "__interval",
    "__interval_ms",
    "__range",
    "__range_s",
    "__range_ms",
    "__from",
    "__to",
    "__all",
    "__value",
    "__data",
    "__url_time_range",
    "__dashboard",
    "__org",
    "__user",
    "__tags",
    "__series",
}
VAR_PATTERN = re.compile(r"\$([a-zA-Z_][a-zA-Z0-9_]*)")


def validate_dashboard(document: dict, *, name: str, expect_vars: set[str] | None = None, allowed_vars: set[str] | None = None) -> list[str]:
    issues: list[str] = []
    if not isinstance(document.get("uid"), str) or not document["uid"]:
        issues.append(f"{name}: missing uid")
    if len(str(document.get("uid", ""))) > 40:
        issues.append(f"{name}: uid longer than 40 chars")
    if not document.get("title"):
        issues.append(f"{name}: missing title")
    if not document.get("description"):
        issues.append(f"{name}: missing description")
    if not isinstance(document.get("tags"), list) or not document["tags"]:
        issues.append(f"{name}: missing tags")
    panels = document.get("panels")
    if not isinstance(panels, list) or not panels:
        issues.append(f"{name}: not a classic dashboard (panels[] missing) or empty")
        return issues
    if "elements" in document or "layout" in document:
        issues.append(f"{name}: V2 dashboard model is not supported by the validator")
    variables = {v.get("name") for v in document.get("templating", {}).get("list", []) if isinstance(v, dict)}
    if expect_vars is not None and not expect_vars.issubset(variables):
        issues.append(f"{name}: missing variables {sorted(expect_vars - variables)}")
    if allowed_vars is not None:
        extra = variables - allowed_vars
        if extra:
            issues.append(f"{name}: unexpected variables {sorted(extra)}")
    seen_ids: set[int] = set()
    boxes: list[tuple[int, int, int, int, int]] = []
    for panel in panels:
        pid = panel.get("id")
        if pid in seen_ids:
            issues.append(f"{name}: duplicate panel id {pid}")
        seen_ids.add(pid)
        ptype = panel.get("type")
        if ptype not in ALLOWED_PANEL_TYPES:
            issues.append(f"{name}: panel {pid} uses unsupported/non-core type {ptype!r}")
        grid = panel.get("gridPos") or {}
        x, y, w, h = grid.get("x", -1), grid.get("y", -1), grid.get("w", 0), grid.get("h", 0)
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > 24:
            issues.append(f"{name}: panel {pid} has invalid gridPos {grid}")
        for px, py, pw, ph, other in boxes:
            if x < px + pw and px < x + w and y < py + ph and py < y + h:
                issues.append(f"{name}: panel {pid} overlaps panel {other}")
        boxes.append((x, y, w, h, pid))
        datasource = panel.get("datasource")
        if isinstance(datasource, dict) and datasource.get("uid") not in ALLOWED_DATASOURCES:
            issues.append(f"{name}: panel {pid} references unknown datasource {datasource}")
        for target in panel.get("targets", []) or []:
            ds = target.get("datasource")
            if isinstance(ds, dict) and ds.get("uid") not in ALLOWED_DATASOURCES:
                issues.append(f"{name}: panel {pid} target {target.get('refId')} references unknown datasource {ds}")
            query_text = " ".join(str(target.get(k, "")) for k in ("expr", "query"))
            for variable in VAR_PATTERN.findall(query_text):
                if variable in BUILTIN_VARIABLES or variable.startswith("__"):
                    continue
                if variable not in variables:
                    issues.append(
                        f"{name}: panel {pid} ({panel.get('title')}) query references undefined variable ${variable}"
                    )
        if ptype == "text":
            content = str((panel.get("options") or {}).get("content", ""))
            if "${DS_" in content:
                issues.append(f"{name}: panel {pid} contains unresolved datasource placeholder")
    raw = json.dumps(document)
    if "${DS_" in raw:
        issues.append(f"{name}: contains an unresolved DS_* datasource placeholder")
    return issues


def check_yaml_if_available() -> tuple[list[str], list[str]]:
    try:
        import yaml  # type: ignore
    except ImportError:
        return [], ["PyYAML not installed; skipped YAML parsing (install requirements-dev.txt)"]
    issues: list[str] = []
    notes: list[str] = []
    yaml_files = sorted((ROOT / "configs").rglob("*.yml")) + sorted((ROOT / "configs").rglob("*.yaml"))
    for path in yaml_files:
        try:
            yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:  # pragma: no cover - only triggers on broken YAML
            issues.append(f"YAML parse error in {path.relative_to(ROOT)}: {exc}")
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = set(compose.get("services", {}))
    expected_services = {
        "postgres", "inventory-api", "checkout-api", "loadgen", "otel-collector", "alloy",
        "prometheus", "alertmanager", "blackbox", "loki-init", "loki", "tempo", "grafana", "aiops",
    }
    if services != expected_services:
        issues.append(f"docker-compose services mismatch: missing={sorted(expected_services - services)} extra={sorted(services - expected_services)}")
    for service_name, service in compose.get("services", {}).items():
        image = service.get("image", "")
        if image.endswith(":latest"):
            issues.append(f"compose service {service_name} uses floating :latest tag for image {image}")
        if service_name not in ("loki-init",) and "restart" not in service and "restart" not in (service.get("deploy") or {}):
            issues.append(f"compose service {service_name} has no restart policy")
        if "mem_limit" not in service and service_name != "loki-init":
            issues.append(f"compose service {service_name} has no mem_limit")
    # Prometheus rules: counts must match what the docs/runbooks claim.
    recording = yaml.safe_load((ROOT / "configs/prometheus/rules/10-recording.yml").read_text(encoding="utf-8"))
    alerts = yaml.safe_load((ROOT / "configs/prometheus/rules/20-alerts.yml").read_text(encoding="utf-8"))
    n_rec = sum(len(group.get("rules", [])) for group in recording.get("groups", []))
    n_alert = sum(len(group.get("rules", [])) for group in alerts.get("groups", []))
    if n_rec < 8:
        issues.append(f"expected at least 8 recording rules, found {n_rec}")
    if n_alert != 12:
        issues.append(f"expected 12 alert rules, found {n_alert}")
    alert_names = {rule.get("alert") for group in alerts.get("groups", []) for rule in group.get("rules", [])}
    for rule in alerts.get("groups", []):
        for item in rule.get("rules", []):
            annotations = item.get("annotations") or {}
            if not item.get("runbook_url") and "runbook_url" not in annotations:
                issues.append(f"alert {item.get('alert')} has no runbook_url annotation")
            if "dashboard_url" not in annotations:
                issues.append(f"alert {item.get('alert')} has no dashboard_url annotation")
    # Every alert runbook URL should resolve to a heading in docs/RUNBOOK.md.
    runbook_path = ROOT / "docs" / "RUNBOOK.md"
    if runbook_path.exists():
        runbook_text = runbook_path.read_text(encoding="utf-8")
        for name in alert_names:
            if f"## {name}" not in runbook_text:
                issues.append(f"docs/RUNBOOK.md is missing a section for alert {name}")
    else:
        issues.append("docs/RUNBOOK.md is missing")
    # Grafana datasource UIDs referenced by dashboard targets must be provisioned.
    ds_text = (ROOT / "configs/grafana/provisioning/datasources/datasources.yaml").read_text(encoding="utf-8")
    for uid in ("prometheus", "loki", "tempo", "alertmanager"):
        if f"uid: {uid}" not in ds_text:
            issues.append(f"datasource {uid} is not provisioned")
    return issues, notes


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    issues: list[str] = []
    notes: list[str] = []
    uids: dict[str, str] = {}
    dashboards: list[dict] = []

    for path in sorted(DASHBOARD_DIR.glob("*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            issues.append(f"{path.name}: invalid JSON: {exc}")
            continue
        dashboards.append(document)
        uid = document.get("uid")
        if uid in uids:
            issues.append(f"{path.name}: duplicate uid {uid} also in {uids[uid]}")
        uids[uid] = path.name
        expected_vars: set[str] = set()
        if path.name == "service-360.json":
            expected_vars = {"service", "environment", "slo_target"}
        elif path.name == "platform-overview.json":
            expected_vars = {"environment"}
        elif path.name == "synthetic-monitoring.json":
            expected_vars = {"service"}
        elif path.name == "persona-sre.json":
            expected_vars = {"service", "slo_target"}
        elif path.name == "persona-leadership.json":
            expected_vars = {"slo_target"}
        elif path.name.startswith("runtime-"):
            expected_vars = {"service", "environment"}
        issues.extend(validate_dashboard(document, name=path.name, expect_vars=expected_vars))

    missing = EXPECTED_STATIC - set(uids)
    if missing:
        issues.append(f"missing static dashboards: {sorted(missing)}")

    # Generated per-service dashboard validation (no third-party plugins, valid layout, baked variables).
    settings = Settings.from_env()
    for service, runtime, expected_title in (
        ("checkout-api", "python", "Runtime insights · Python"),
        ("inventory-api", "nodejs", "Runtime insights · Node.js"),
        ("campus-agent", "genai", "Runtime insights · GenAI / LLM"),
        ("legacy-worker", "generic", None),
    ):
        generated = build_service_dashboard(settings, service=service, env="local", runtime=runtime, generated=True)
        generated_name = f"generated:{service}"
        issues.extend(validate_dashboard(generated, name=generated_name, expect_vars={"slo_target"}))
        titles = {panel.get("title") for panel in generated["panels"]}
        if expected_title and expected_title not in titles:
            issues.append(f"{generated_name}: missing runtime insights row {expected_title!r}")
        uid = generated.get("uid")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", uid or ""):
            issues.append(f"{generated_name}: invalid uid {uid!r}")
        if f'"$environment"' in json.dumps(generated["panels"]).replace("var-environment", ""):
            # $environment must not leak into a per-service dashboard's data queries.
            for panel in generated["panels"]:
                for target in panel.get("targets", []) or []:
                    query_text = str(target.get("expr") or target.get("query") or "")
                    if "$environment" in query_text:
                        issues.append(f"{generated_name}: panel {panel.get('id')} query still uses $environment")

    for runtime in ("python", "nodejs", "jvm", "go"):
        runtime_dash = build_runtime_dashboard(settings, runtime)
        issues.extend(validate_dashboard(runtime_dash, name=f"generated:runtime-{runtime}", expect_vars={"service", "environment"}))

    yaml_issues, yaml_notes = check_yaml_if_available()
    issues.extend(yaml_issues)
    notes.extend(yaml_notes)

    if as_json:
        print(json.dumps({"ok": not issues, "dashboards": len(dashboards), "issues": issues, "notes": notes}, indent=2))
    else:
        print(f"Validated {len(dashboards)} static dashboards + 3 generated service dashboards + 4 runtime dashboards")
        for note in notes:
            print(f"NOTE: {note}")
        if issues:
            print(f"FAILED with {len(issues)} issue(s):")
            for issue in issues:
                print(f"  - {issue}")
        else:
            print("OK: all static dashboard, layout, variable and YAML checks passed")
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
