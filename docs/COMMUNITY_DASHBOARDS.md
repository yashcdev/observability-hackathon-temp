# Optional Community Dashboards

The 10 shipped dashboards are original, built in-repo and tuned to the Collector `span_metrics` / `service_graph` pipeline. If your team prefers a known community dashboard for a runtime, database, Kubernetes, or Blackbox view, you can import one **on demand** with `scripts/import_community.py`. Third-party dashboard JSON is not redistributed in this repository; check each upstream licence before importing or modifying.

## Import

```bash
# list verified IDs, revisions, licences and compatibility notes
python scripts/import_community.py --list

# import one or more into Grafana folder "Community (optional)" (UID community)
python scripts/import_community.py --id 22035 --id 18812

# inspect the rewritten JSON without calling Grafana
python scripts/import_community.py --id 16000 --dry-run
```

The importer downloads `https://grafana.com/api/dashboards/<id>/revisions/<rev>/download`, rewrites common datasource placeholders (`${DS_PROMETHEUS}`, `${DS_PROM}`, `${DS_LOKI}`, `${DS_TEMPO}`, `${DS_ALERTMANAGER}`) to the provisioned UIDs (`prometheus`, `loki`, `tempo`, `alertmanager`), sets `uid = community-<id>`, removes `__inputs`/`__requires`, and upserts via `/api/dashboards/db` with `overwrite: true` in a dedicated folder. It requires Grafana credentials via `GRAFANA_URL`, `GRAFANA_USER`/`GRAFANA_PASSWORD`, or `GRAFANA_TOKEN`.

> Community dashboards are not covered by this repo's tests and may need panel/query edits after Grafana or metric-name changes. Keep `GRAFANA_FOLDER_UID=community` separate from `ai-generated` so AIOps never prunes imported dashboards.

## Verified catalog (grafana.com API checked 2026-12-17)

| ID | Dashboard | Rev | Licence (upstream) | Fit with this stack |
|---:|---|---:|---|---|
| [15983](https://grafana.com/grafana/dashboards/15983/) | OpenTelemetry Collector (Monitoring Artist) | 31 | **GPL-3.0** (upstream repo) | Prometheus-only Collector self-monitoring with a datasource variable. Built for older `otelcol_*` names; some panels may need edits for Collector 0.167 (e.g., queue labels, connector metrics). Our **Collector Health** dashboard covers the same signals with verified names. Review GPL obligations before redistributing modified JSON. |
| [19419](https://grafana.com/grafana/dashboards/19419/) | OpenTelemetry APM (span metrics) | 6 | not declared upstream | Expects `traces_span_metrics_*` and dimensions `http_method`, `http_route`, `http_status_code`. Our span_metrics allowlist uses stable `http.request.method` / `http.response.status_code` (translated to `http_request_method` / `http_response_status_code`); add those dimensions if you want the full dashboard, or use our Service 360. |
| [18812](https://grafana.com/grafana/dashboards/18812/) | JVM Overview (OpenTelemetry) | 4 | not declared upstream | Works with Java apps instrumented by the OTel Java agent (`jvm_*` metrics). Import it alongside our **Runtime: JVM** template for extra JVM detail. |
| [22035](https://grafana.com/grafana/dashboards/22035/) | Go Runtime (OpenTelemetry) | 1 | MIT | Works with Go OTel runtime instrumentation (`go_*` metrics); variables stay on `job`/`instance`, so adapt selectors to `service_name` if desired. |
| [13659](https://grafana.com/grafana/dashboards/13659/) | Blackbox Exporter (HTTP prober) | 1 | not declared upstream | Minimal Blackbox view. Adjust `job`/`instance` filters for `synthetic-health` / `synthetic-external`. |
| [16124](https://grafana.com/grafana/dashboards/16124/) | Blackbox Exporter (2026 mixin) | 7 | MIT | Richer Blackbox view (optional `cluster` variable). Works with `probe_success`, `probe_duration_seconds`, `probe_http_duration_seconds` after adjusting job filters. |
| [4701](https://grafana.com/grafana/dashboards/4701/) | JVM (Micrometer) | 10 | Apache-2.0 | Only for apps exposing a classic Micrometer Prometheus endpoint with an `application` label — not for OTLP-only apps. |
| [14114](https://grafana.com/grafana/dashboards/14114/) | PostgreSQL Exporter Quickstart | 1 | Apache-2.0 (upstream mixin) | Requires a `postgres_exporter` sidecar scraped by Prometheus; the demo Postgres does not expose exporter metrics by default. |
| [15757](https://grafana.com/grafana/dashboards/15757/) / [15758](https://grafana.com/grafana/dashboards/15758/) / [15759](https://grafana.com/grafana/dashboards/15759/) / [15760](https://grafana.com/grafana/dashboards/15760/) | Kubernetes Global / Namespaces / Nodes / Pods (dotdc) | 47 / 48 / 40 / 43 | Apache-2.0 | For Kubernetes clusters only, with classic kube-state-metrics, cAdvisor/kubelet and node-exporter metrics scraped into Prometheus. Not usable with this Docker Compose stack. |
| [1860](https://grafana.com/grafana/dashboards/1860/) | Node Exporter Full | 46 | Apache-2.0 | 124 panels / ~470 KB. Only if you scrape `node_exporter`; heavy for a laptop. |
| [763](https://grafana.com/grafana/dashboards/763/) | Redis Dashboard (Prometheus Redis Exporter) | 6 | MIT (upstream exporter repo) | Only with `redis_exporter` and a `namespace` label; not shipped by default. |

Revisions move; the catalog records what was verified on 2026-12-17. Use `--revision` to pin a different revision you have reviewed, or check the dashboard page on grafana.com.

## Licence notes

- grafana.com's listing API does not expose a licence field; licences above come from the linked upstream repositories where one exists. "Not declared upstream" means treat it as **all rights reserved/unknown** and obtain permission before internal redistribution or modification outside personal use.
- GPL-3.0 dashboards (15983) are copyleft; linking to/downloading them for local use is one thing, redistributing modified copies is another. The importer downloads at runtime and never commits third-party JSON to this repo.
- Official Grafana Labs listings often mix upstream Apache-2.0/MIT mixins; Grafana's own repositories are AGPL-3.0 unless a directory states otherwise.

## Recommended approach

Use the shipped **Service 360**, **Platform Overview**, **Collector Health**, **Infrastructure**, **Synthetic Monitoring**, **SLO & Alerts**, and **Runtime** dashboards as the supported baseline. Import a community dashboard only when it adds a specialised view you need (for example 18812 for deep JVM work or 16124 for richer Blackbox breakdowns), and keep its UID/folder separate so upgrades and AIOps pruning do not collide.
