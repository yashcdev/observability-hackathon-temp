"""Reusable Grafana classic-dashboard JSON builders.

Only core (bundled) panel types are used: stat, timeseries, table, logs, text, row.
No third-party plugins are required.
"""

from __future__ import annotations

from typing import Any, Iterable

from .queries import LOKI_DS, PROM_DS, TEMPO_DS

GREEN = [("green", None)]


def thresholds(steps: Iterable[tuple[str, float | None]] | None = None) -> dict[str, Any]:
    steps = list(steps or GREEN)
    return {"mode": "absolute", "steps": [{"color": color, "value": value} for color, value in steps]}


def value_mappings(mapping: dict[str, tuple[str, str | None]]) -> list[dict[str, Any]]:
    """mapping: {"0": ("DOWN", "red"), "1": ("UP", "green")}."""
    options: dict[str, Any] = {}
    for index, (value, (text, color)) in enumerate(mapping.items()):
        entry: dict[str, Any] = {"text": text, "index": index}
        if color:
            entry["color"] = color
        options[value] = entry
    return [{"type": "value", "options": options}]


def _field_defaults(
    *,
    unit: str = "none",
    steps: Iterable[tuple[str, float | None]] | None = None,
    decimals: int | None = None,
    mappings: list[dict[str, Any]] | None = None,
    color: dict[str, Any] | None = None,
    custom: dict[str, Any] | None = None,
    no_value: str | None = None,
    links: list[dict[str, Any]] | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "color": color or {"mode": "thresholds"},
        "mappings": mappings or [],
        "thresholds": thresholds(steps),
        "unit": unit,
    }
    if decimals is not None:
        defaults["decimals"] = decimals
    if custom:
        defaults["custom"] = custom
    if no_value is not None:
        defaults["noValue"] = no_value
    if links:
        defaults["links"] = links
    if min_value is not None:
        defaults["min"] = min_value
    if max_value is not None:
        defaults["max"] = max_value
    return defaults


def _panel_datasource(targets: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not targets:
        return None
    first = targets[0].get("datasource")
    if first and all(t.get("datasource") == first for t in targets):
        return first
    return None


def stat_panel(
    panel_id: int,
    title: str,
    grid: tuple[int, int, int, int],
    targets: list[dict[str, Any]],
    *,
    unit: str = "none",
    steps: Iterable[tuple[str, float | None]] | None = None,
    decimals: int | None = None,
    mappings: list[dict[str, Any]] | None = None,
    description: str = "",
    color_mode: str = "value",
    graph_mode: str = "none",
    text_mode: str = "auto",
    no_value: str | None = None,
    links: list[dict[str, Any]] | None = None,
    color: dict[str, Any] | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    value_size: int = 30,
) -> dict[str, Any]:
    x, y, w, h = grid
    return {
        "datasource": _panel_datasource(targets),
        "description": description,
        "fieldConfig": {
            "defaults": _field_defaults(
                unit=unit,
                steps=steps,
                decimals=decimals,
                mappings=mappings,
                no_value=no_value,
                links=links,
                color=color,
                min_value=min_value,
                max_value=max_value,
            ),
            "overrides": [],
        },
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "id": panel_id,
        "options": {
            "colorMode": color_mode,
            "graphMode": graph_mode,
            "justifyMode": "auto",
            "orientation": "auto",
            "percentChangeColorMode": "standard",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showPercentChange": False,
            "text": {"valueSize": value_size},
            "textMode": text_mode,
            "wideLayout": True,
        },
        "targets": targets,
        "title": title,
        "type": "stat",
    }


def timeseries_panel(
    panel_id: int,
    title: str,
    grid: tuple[int, int, int, int],
    targets: list[dict[str, Any]],
    *,
    unit: str = "none",
    steps: Iterable[tuple[str, float | None]] | None = None,
    decimals: int | None = None,
    min_value: float | None = 0,
    max_value: float | None = None,
    description: str = "",
    legend_calcs: tuple[str, ...] = ("lastNotNull",),
    legend_display: str = "table",
    legend_placement: str = "bottom",
    show_legend: bool = True,
    stack: bool = False,
    fill: int = 8,
    line_width: int = 2,
    span_nulls: bool = False,
    threshold_style: str | None = None,
    axis_label: str = "",
    overrides: list[dict[str, Any]] | None = None,
    transformations: list[dict[str, Any]] | None = None,
    soft_min: float | None = None,
    soft_max: float | None = None,
    draw_style: str = "line",
    links: list[dict[str, Any]] | None = None,
    no_value: str | None = None,
) -> dict[str, Any]:
    x, y, w, h = grid
    if threshold_style is None:
        threshold_style = "dashed" if steps else "off"
    custom: dict[str, Any] = {
        "axisBorderShow": False,
        "axisCenteredZero": False,
        "axisColorMode": "text",
        "axisLabel": axis_label,
        "axisPlacement": "auto",
        "barAlignment": 0,
        "drawStyle": draw_style,
        "fillOpacity": fill if draw_style != "bars" else 60,
        "gradientMode": "none",
        "hideFrom": {"legend": False, "tooltip": False, "viz": False},
        "insertNulls": False,
        "lineInterpolation": "linear",
        "lineWidth": line_width,
        "pointSize": 5,
        "scaleDistribution": {"type": "linear"},
        "showPoints": "never",
        "spanNulls": span_nulls,
        "stacking": {"group": "A", "mode": "normal" if stack else "none"},
        "thresholdsStyle": {"mode": threshold_style},
    }
    if soft_min is not None:
        custom["axisSoftMin"] = soft_min
    if soft_max is not None:
        custom["axisSoftMax"] = soft_max
    return {
        "datasource": _panel_datasource(targets),
        "description": description,
        "fieldConfig": {
            "defaults": _field_defaults(
                unit=unit,
                steps=steps,
                decimals=decimals,
                color={"mode": "palette-classic"},
                custom=custom,
                no_value=no_value,
                links=links,
                min_value=min_value,
                max_value=max_value,
            ),
            "overrides": overrides or [],
        },
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "id": panel_id,
        "options": {
            "legend": {
                "calcs": list(legend_calcs) if show_legend else [],
                "displayMode": legend_display,
                "placement": legend_placement,
                "showLegend": show_legend,
            },
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
        "targets": targets,
        "title": title,
        "transformations": transformations or [],
        "type": "timeseries",
    }


def logs_panel(
    panel_id: int,
    title: str,
    grid: tuple[int, int, int, int],
    targets: list[dict[str, Any]],
    *,
    description: str = "",
    show_labels: bool = True,
    show_time: bool = True,
    wrap: bool = True,
    dedup: str = "none",
    links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    x, y, w, h = grid
    return {
        "datasource": LOKI_DS,
        "description": description,
        "fieldConfig": {"defaults": {"links": links or []}, "overrides": []},
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "id": panel_id,
        "options": {
            "dedupStrategy": dedup,
            "enableLogDetails": True,
            "prettifyLogMessage": False,
            "showCommonLabels": False,
            "showLabels": show_labels,
            "showTime": show_time,
            "sortOrder": "Descending",
            "wrapLogMessage": wrap,
        },
        "targets": targets,
        "title": title,
        "type": "logs",
    }


def table_panel(
    panel_id: int,
    title: str,
    grid: tuple[int, int, int, int],
    targets: list[dict[str, Any]],
    *,
    unit: str = "none",
    steps: Iterable[tuple[str, float | None]] | None = None,
    decimals: int | None = None,
    mappings: list[dict[str, Any]] | None = None,
    description: str = "",
    transformations: list[dict[str, Any]] | None = None,
    overrides: list[dict[str, Any]] | None = None,
    links: list[dict[str, Any]] | None = None,
    no_value: str | None = None,
) -> dict[str, Any]:
    x, y, w, h = grid
    return {
        "datasource": _panel_datasource(targets),
        "description": description,
        "fieldConfig": {
            "defaults": _field_defaults(
                unit=unit,
                steps=steps,
                decimals=decimals,
                mappings=mappings,
                color={"mode": "thresholds"},
                custom={
                    "align": "auto",
                    "cellOptions": {"type": "auto"},
                    "filterable": True,
                    "inspect": False,
                },
                links=links,
                no_value=no_value,
            ),
            "overrides": overrides or [],
        },
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "id": panel_id,
        "options": {
            "cellHeight": "sm",
            "footer": {"countRows": False, "fields": "", "reducer": ["sum"], "show": False},
            "showHeader": True,
            "showRowNumbers": False,
            "sortBy": [],
        },
        "targets": targets,
        "title": title,
        "transformations": transformations or [],
        "type": "table",
    }


def text_panel(
    panel_id: int,
    grid: tuple[int, int, int, int],
    content: str,
    *,
    title: str = "",
    transparent: bool = True,
) -> dict[str, Any]:
    x, y, w, h = grid
    return {
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "id": panel_id,
        "options": {"code": {"language": "plaintext", "showLineNumbers": False, "showMiniMap": False}, "content": content, "mode": "markdown"},
        "pluginVersion": "13.4.0",
        "transparent": transparent,
        "type": "text",
    }


def row_panel(panel_id: int, title: str, y: int, *, collapsed: bool = False) -> dict[str, Any]:
    return {
        "collapsed": collapsed,
        "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
        "id": panel_id,
        "panels": [],
        "title": title,
        "type": "row",
    }


def data_link(title: str, url: str, *, target_blank: bool = False) -> dict[str, Any]:
    return {"title": title, "url": url, "targetBlank": target_blank}


def dashboard_link(
    title: str, url: str, *, include_vars: bool = False, keep_time: bool = True, target_blank: bool = False
) -> dict[str, Any]:
    return {
        "asDropdown": False,
        "icon": "dashboard" if url.startswith("/d/") else "external link",
        "includeVars": include_vars,
        "keepTime": keep_time,
        "tags": [],
        "targetBlank": target_blank,
        "title": title,
        "tooltip": "",
        "type": "link",
        "url": url,
    }


def default_annotations() -> list[dict[str, Any]]:
    return [
        {
            "builtIn": 1,
            "datasource": {"type": "grafana", "uid": "-- Grafana --"},
            "enable": True,
            "hide": True,
            "iconColor": "rgba(0, 211, 255, 1)",
            "name": "Annotations & Alerts",
            "type": "dashboard",
        },
        {
            "datasource": PROM_DS,
            "enable": True,
            "expr": 'ALERTS{alertstate="firing"}',
            "hide": False,
            "iconColor": "red",
            "name": "Firing alerts",
            "step": "60s",
            "tagKeys": "alertname,severity,service_name",
            "textFormat": "{{alertname}} — {{severity}} ({{service_name}})",
            "titleFormat": "{{alertname}}",
            "useValueForTime": False,
        },
    ]


def query_variable(
    name: str,
    label: str,
    query: str,
    *,
    datasource: dict[str, Any] | None = PROM_DS,
    description: str = "",
    multi: bool = False,
    include_all: bool = False,
    all_value: str | None = ".*",
    refresh: int = 1,
    sort: int = 1,
    hide: int = 0,
) -> dict[str, Any]:
    variable: dict[str, Any] = {
        "current": {},
        "definition": query,
        "description": description,
        "hide": hide,
        "includeAll": include_all,
        "label": label,
        "multi": multi,
        "name": name,
        "options": [],
        "query": query,
        "refresh": refresh,
        "regex": "",
        "skipUrlSync": False,
        "sort": sort,
        "type": "query",
    }
    if datasource is not None:
        variable["datasource"] = datasource
    if include_all:
        variable["allValue"] = all_value or ".*"
    return variable


def custom_variable(
    name: str,
    label: str,
    options: list[str],
    *,
    current: str,
    description: str = "",
    multi: bool = False,
) -> dict[str, Any]:
    return {
        "current": {"selected": True, "text": current, "value": current},
        "description": description,
        "hide": 0,
        "includeAll": False,
        "label": label,
        "multi": multi,
        "name": name,
        "options": [{"selected": value == current, "text": value, "value": value} for value in options],
        "query": ",".join(options),
        "queryValue": "",
        "skipUrlSync": False,
        "type": "custom",
    }


def make_dashboard(
    uid: str,
    title: str,
    panels: list[dict[str, Any]],
    *,
    description: str = "",
    tags: list[str] | None = None,
    variables: list[dict[str, Any]] | None = None,
    links: list[dict[str, Any]] | None = None,
    refresh: str = "30s",
    time_from: str = "now-1h",
    time_to: str = "now",
    editable: bool = True,
    schema_version: int = 41,
) -> dict[str, Any]:
    return {
        "annotations": {"list": default_annotations()},
        "description": description,
        "editable": editable,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": links or [],
        "liveNow": False,
        "panels": panels,
        "preload": False,
        "refresh": refresh,
        "schemaVersion": schema_version,
        "tags": tags or ["otel", "observability"],
        "templating": {"list": variables or []},
        "time": {"from": time_from, "to": time_to},
        "timepicker": {},
        "timezone": "browser",
        "title": title,
        "uid": uid,
        "version": 1,
        "weekStart": "",
    }
