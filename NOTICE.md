# NOTICE — Attribution and Third-Party References

This repository is an original implementation built for an observability hackathon. It was informed by the following sources; no third-party source code or dashboard JSON is bundled unless explicitly stated.

## Inspiration and design inputs

- **CloudAdhar × Grafana & Friends Mumbai workshop** — "Metrics, Logs & Traces: Build Your Own Observability Stack" starter repository: <https://github.com/cloudadhar/grafana-workshop>. Concepts such as a single Docker Compose teaching stack, `service_*`/RED framing, log→trace correlation through `trace_id`, and a three-signal demo (metrics/logs/traces via Prometheus/Loki/Tempo/Grafana) inspired the problem framing. The code, Collector-based architecture, AIOps sidecar, dashboards, and configs in this repository are new implementations.
- **Grafana webinar** — "Getting Started with Grafana Dashboard Design" (Landing page URL provided by the hackathon team; Vimeo captions used to extract design guidance): dashboard purpose/audience, Z-pattern hierarchy, units/thresholds/legends, variables/deep links, annotations, RED/USE/Golden Signals, and the acceptance protocol used in `docs/DASHBOARDS.md`.
- **Grafana documentation** — dashboard best practices, dashboard JSON/provisioning, Loki/Tempo datasource correlation, provisioning, Explore URL formats, alerting, and security/configuration references: <https://grafana.com/docs/>.
- **OpenTelemetry documentation and repositories** — Collector Contrib component READMEs (0.167.0), semantic conventions, zero-code instrumentation docs, and OTLP specifications: <https://opentelemetry.io/docs/> and <https://github.com/open-telemetry/opentelemetry-collector-contrib>.
- **Prometheus documentation** — configuration, alerting/recording rules, PromQL, Alertmanager: <https://prometheus.io/docs/>.

## Community dashboards

Community dashboards listed in `docs/COMMUNITY_DASHBOARDS.md` are referenced by Grafana.com ID only and are downloaded on demand by `scripts/import_community.py`. They remain the property of their respective authors under their respective licences (GPL-3.0, Apache-2.0, MIT, or unspecified). None is redistributed in this repository. Check each upstream licence before importing, modifying, or sharing a copy.

## Runtime dependencies

Container images (Grafana, Prometheus, Alertmanager, Loki, Tempo, OpenTelemetry Collector Contrib, Grafana Alloy, Blackbox Exporter, PostgreSQL, Python, Node.js, BusyBox) and Python/npm packages listed in `docker-compose.yml`, `apps/*/requirements.txt`, and `apps/inventory-api/package.json` are distributed under their own licences. See the respective project repositories and image metadata for details.

## AI assistance

Portions of this repository were drafted with AI coding assistants and reviewed by running the stack, validating configs against the pinned upstream images, and executing static, unit, smoke, and incident tests.
