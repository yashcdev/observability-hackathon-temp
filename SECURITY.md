# Security Policy

## Scope and intended use

This repository is a **local-first observability starter** for hackathons, labs, and as a foundation for hardened deployments. Defaults are chosen to be safe on a developer laptop:

- All host ports bind `127.0.0.1` (`BIND_IP`); Postgres is on an `internal: true` network.
- Containers run read-only where possible, drop capabilities, set `no-new-privileges`, and have memory/CPU/pids limits.
- Grafana signup, anonymous access, Gravatar, analytics and update checks are disabled.
- The AIOps UI has a strict Content Security Policy and renders telemetry as text only.
- The LLM integration is optional, redacts secrets/PII before egress, treats telemetry as untrusted data, validates output with strict schemas, and falls back to deterministic heuristics.
- No credentials or API keys are committed; `.env` is ignored and `.env.example` contains only local demo defaults.

**Not production-secure as shipped.** Defaults include the Grafana `admin/admin` login, a loopback-exposed AIOps API with no authentication, Docker socket mounts in the Collector and Alloy (root-equivalent host access), demo fault-injection endpoints on `checkout-api`, and backend services without TLS/auth on the internal network. Before exposing the stack to untrusted networks or real data, complete the checklist in [docs/PRODUCTION.md](docs/PRODUCTION.md).

## Reporting a vulnerability

If you find a vulnerability in this repository's code or configuration:

1. Do **not** open a public issue with exploit details.
2. Report it privately to the repository maintainers (GitHub Security Advisory / private vulnerability reporting on the repository, or the contact listed by the repo owner).
3. Include the affected file/version, reproduction steps, impact, and any suggested fix.
4. Allow reasonable time for acknowledgement and remediation before public disclosure.

For vulnerabilities in upstream components (Grafana, Prometheus, Alertmanager, Loki, Tempo, OpenTelemetry Collector/Alloy, FastAPI, etc.), report them to the respective upstream project and pin/update to patched releases. Dependabot is configured for Docker, GitHub Actions, pip and npm dependencies.

## Security-relevant configuration notes

| Area | Notes |
|---|---|
| Grafana admin password | `GF_SECURITY_ADMIN_PASSWORD` is a first-run bootstrap value; it is not updated on restart with an existing volume. Change it in the UI or start from a fresh volume. Use `GF_SECURITY_ADMIN_PASSWORD__FILE` with secrets in production. |
| AIOps credentials | Prefer `GRAFANA_TOKEN` from a dedicated Grafana service account over admin basic auth. OSS Editor is org-scoped; treat the token as sensitive. |
| AIOps API | Bind to loopback (default) and put behind an authenticated reverse proxy in shared environments. `/api/alerts/webhook` should be reachable only by Alertmanager. |
| Demo fault endpoint | `/admin/fault` is for demos/tests. Set `ADMIN_TOKEN` to require `X-Admin-Token`, or remove the endpoint in production builds. |
| Docker socket | `/var/run/docker.sock` is mounted read-only into `otel-collector` and `alloy`. Read-only does not prevent Docker API abuse by a compromised process; remove `docker_stats`/Alloy or use a socket proxy in production. |
| LLM egress | Telemetry sent to an external LLM leaves your network. Redaction is regex-based defense-in-depth, not a guarantee. Use a self-hosted OpenAI-compatible endpoint or leave `AI_API_KEY` unset (offline heuristics) for sensitive workloads. |
| Alertmanager config | Alertmanager does not interpolate environment variables; use `*_file` fields mounted from secrets for webhook/Slack/email credentials. |
| Exposed ports | Loki, Tempo, Collector, Prometheus, Alertmanager, Grafana and AIOps publish to `127.0.0.1` by default. Do not set `BIND_IP=0.0.0.0` on an untrusted network without TLS/auth/reverse proxy. |

## Supported versions

Security fixes are applied to the pinned versions in `docker-compose.yml`, `apps/*/requirements.txt`, and `apps/inventory-api/package.json`. Keep image digests and dependency versions current; CI and Dependabot help, but operators are responsible for reviewing and upgrading.
