"""Generate the static provisioned dashboards from code.

Usage (from apps/aiops):
    python -m app.build_static ../../grafana/dashboards

The generated JSON files are committed so Grafana file-provisioning works without
running this script. Re-run it after changing panel definitions.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .config import Settings
from .dashboards import build_runtime_dashboard, build_service_dashboard
from .persona_dashboards import (
    build_agentic_llm,
    build_persona_devops,
    build_persona_leadership,
    build_persona_pm,
    build_persona_sre,
)
from .platform_dashboards import (
    build_collector_health,
    build_infrastructure,
    build_platform_overview,
    build_slo_alerts,
    build_synthetic_monitoring,
)

STATIC_BUILDERS = {
    "platform-overview.json": build_platform_overview,
    "service-360.json": lambda s: build_service_dashboard(s),
    "collector-health.json": build_collector_health,
    "infrastructure.json": build_infrastructure,
    "synthetic-monitoring.json": build_synthetic_monitoring,
    "slo-alerts.json": build_slo_alerts,
    "persona-devops.json": build_persona_devops,
    "persona-sre.json": build_persona_sre,
    "persona-pm.json": build_persona_pm,
    "persona-leadership.json": build_persona_leadership,
    "agentic-llm.json": build_agentic_llm,
    "runtime-python.json": lambda s: build_runtime_dashboard(s, "python"),
    "runtime-nodejs.json": lambda s: build_runtime_dashboard(s, "nodejs"),
    "runtime-jvm.json": lambda s: build_runtime_dashboard(s, "jvm"),
    "runtime-go.json": lambda s: build_runtime_dashboard(s, "go"),
}


def build_all(settings: Settings) -> dict[str, dict]:
    return {filename: builder(settings) for filename, builder in STATIC_BUILDERS.items()}


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    out_dir = Path(argv[0]) if argv else Path(__file__).resolve().parents[3] / "grafana" / "dashboards"
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings.from_env()
    generated = build_all(settings)
    for filename, dashboard in generated.items():
        (out_dir / filename).write_text(
            json.dumps(dashboard, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"wrote {out_dir / filename} ({len(dashboard['panels'])} panels)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
