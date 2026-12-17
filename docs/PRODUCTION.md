# Production Hardening and Scaling

This stack ships secure, resource-bounded **local** defaults. This document lists what is already in place, what must change before production, and how the architecture scales beyond one host.

## 1. Already implemented in this repository

| Area | Implemented |
|---|---|
| **Pinned versions** | Every image is pinned to a verified stable tag (no `:latest`): Grafana 13.4.0, Prometheus v3.17.0, Alertmanager v0.35.1, Loki 3.7.11, Tempo 3.1.2, OTel Collector Contrib 0.167.0, Alloy 1.23.0, Blackbox v0.30.0, PostgreSQL 18.7, Python 3.14.11, Node 26.15.0, busybox 1.38.0. Python and npm dependencies are exact-pinned; CI can add digest pinning. |
| **Secrets hygiene** | No credentials committed; `.env` git-ignored; `.env.example` documents overrides; `.gitattributes` forces LF for scripts/configs; AI keys only in sidecar env. |
| **Exposure** | All host ports bind `127.0.0.1` by default (`BIND_IP`). Postgres is on an `internal: true` network. Grafana, Prometheus, Alertmanager and the AIOps UI are the only intended human interfaces. |
| **Container hardening** | Non-root users where the image supports it (Grafana 472, Tempo 10001, Loki 10001 after `loki-init`, apps 10001/node, AIOps 10001); `read_only: true` root filesystems with tmpfs for `/tmp` (and Grafana plugins volume, Collector/Loki/Tempo state volumes); `cap_drop: [ALL]` with minimal `cap_add` (Alloy: `DAC_OVERRIDE, CHOWN, FOWNER`; Blackbox: `NET_RAW`); `no-new-privileges: true` on every container; explicit `mem_limit`, `cpus`, `pids_limit`; bounded json-file logs (10 MB × 3). |
| **Data integrity** | Named volumes for Postgres, Prometheus, Alertmanager, Loki, Tempo, Grafana, Grafana plugins, Alloy and the Collector persistent queue. One-shot `loki-init` fixes named-volume ownership for non-root Loki on Linux/Windows/macOS. |
| **Reliability** | Healthchecks where images support them (Grafana `/api/health` curl; Prometheus/Alertmanager `wget` on readiness; Blackbox? no; Loki `/usr/bin/loki -health`; Tempo `/tempo -health`; Postgres `pg_isready`; apps Python `urllib` / Node `fetch`; AIOps `urllib`). `depends_on` readiness conditions. Collector has no in-container healthcheck because the image is `FROM scratch`; external Blackbox + Prometheus scrapes + alerts cover it. |
| **Retention bounds** | Prometheus 7 days / 2 GB (config file `storage.tsdb.retention`, CLI flags deprecated in 3.17); Loki 7 days with compactor retention + `delete_request_store: filesystem`; Tempo 7-day block retention (`backend_worker.compaction.block_retention`). |
| **Collector safety** | `memory_limiter` first in every ingest pipeline; exporter-level batch + retries + persistent bounded queues; cardinality allowlist; `memory_limiter` refuse-rather-than-OOM; `GOMEMLIMIT` set. |
| **Alerting** | Prometheus rules evaluated independently of Grafana; Alertmanager routing/grouping/inhibition; every alert has dashboard + runbook annotations; all 12 runbook anchors exist. |
| **Grafana** | File-provisioned datasources and static dashboards (`allowUiUpdates: false`, `disableDeletion: true`, 30s polling); generated dashboards API-only; signup/anon/gravatar/analytics/update checks disabled; login form enabled; cookie SameSite Lax; admin password from env (first-run). |
| **AIOps safety** | Strict CSP, no inline JS/CSS, DOM `textContent` rendering, deterministic core, optional LLM with redaction + untrusted-data prompting + strict schema + citation validation + heuristic fallback, per-service auto-triage cooldown, concurrency cap, read-only diagnostic steps, suggestions never auto-executed. |
| **Tests/CI** | `validate_static.py`, config validation against real pinned images, 24 unit tests, 29-check smoke test (+ 4 incident-flow checks), GitHub Actions workflow, Dependabot for Docker/Actions/npm/pip. |
| **Docs** | Architecture, runbook (per-alert), SLO guide, AIOps/security model, dashboard docs, app onboarding, this document, community dashboard importer. |

## 2. Required before production exposure

Treat the list below as release blockers for any internet-facing or multi-team deployment.

### Identity, access, and transport

- [ ] **TLS everywhere.** Terminate TLS at a reverse proxy/ingress/load balancer in front of Grafana, the AIOps UI and any exposed backend. Set `GF_SERVER_ROOT_URL=https://…`, `GF_SECURITY_COOKIE_SECURE=true`, `GF_SECURITY_STRICT_TRANSPORT_SECURITY=true`; remove loopback-only assumptions. Enable TLS/mTLS for OTLP receivers (Collector `tls:` on `otlp` receiver) and for Collector → Tempo/Loki/Prometheus traffic. Loki and Tempo have no built-in auth; keep them on a private network and protect them with a proxy/auth sidecar if other tenants share the network.
- [ ] **SSO/OIDC for Grafana** (or SAML/LDAP), disable local basic auth or restrict it to a break-glass account; set `GF_AUTH_DISABLE_LOGIN_FORM=true` after SSO works. Remove the default `admin/admin` bootstrap and store the initial password in a secret manager. Grafana's admin password env only applies on first start with a fresh volume.
- [ ] **Least-privilege AIOps credentials.** Create a Grafana service account (currently **Editor** role is required to create folders/dashboards and annotations; OSS lacks fine-grained RBAC — use Enterprise RBAC or restrict network reachability if needed). Put the token in `GRAFANA_TOKEN` and remove `GRAFANA_PASSWORD` from the sidecar. Scope the sidecar's API credentials to the Grafana folder it owns.
- [ ] **Protect the AIOps API/UI.** It has no authentication by design for local demos. Put it behind your reverse proxy with SSO/basic auth or mTLS; restrict `POST /api/triage`, `/api/ask`, `/api/alerts/webhook`, `/api/dashboards/generate` to trusted networks/operators. Add authentication to the Alertmanager webhook (proxy or shared-secret header check at the ingress).
- [ ] **Secrets management.** Replace `.env` files with Docker secrets/Swarm/Kubernetes Secrets/Vault. The Grafana entrypoint supports `GF_*__FILE` variables (e.g. `GF_SECURITY_ADMIN_PASSWORD__FILE`). Alertmanager does not interpolate env vars; use `*_file` fields (e.g. `slack_api_url_file`, `api_url_file`) mounted read-only. Never bake keys in images.
- [ ] **Remove or restrict the demo fault endpoint.** `/admin/fault` is unauthenticated unless `ADMIN_TOKEN` is set and is meant only for demos. Build production apps without it, or set `ADMIN_TOKEN` and block the path at the gateway.
- [ ] **Reverse-proxy hardening.** Security headers (HSTS, CSP, frame-ancestors), request size limits, rate limits on AIOps/LLM calls, IP allowlists for admin UIs, audit logging.

### Host / Docker socket

- [ ] **The Collector and Alloy currently mount `/var/run/docker.sock:ro`.** Read-only does not make the Docker API safe: it is root-equivalent on the host. Choose one:
  - **Production (recommended):** remove `docker_stats` and the Alloy docker socket mount; run cAdvisor / node_exporter / kubelet metrics in Kubernetes and scrape them with Prometheus; collect logs with the Collector's `filelog` receiver or Kubernetes log collection.
  - **Docker host:** put a Docker socket proxy (e.g. Tecnativa `docker-socket-proxy`) in front, allow only container-list/stats/logs endpoints, and point the Collector/Alloy at the proxy.
- [ ] **Run Collector and Alloy as non-root.** With the socket removed there is no need for UID 0. For Docker-socket-proxy or group-based access use `group_add` with the socket GID; make `/var/lib/otelcol/file_storage` and the Alloy data volume owned by UID 10001/473 respectively. On Linux, named volumes can be pre-chowned by init containers.
- [ ] **True host metrics.** Mount `/:/hostfs:ro` (Linux) and set `root_path: /hostfs` on `host_metrics`; keep the filesystem/mount exclusions. Do not mount the host root on Docker Desktop for Mac/Windows.
- [ ] **Resource limits at the orchestrator too.** Compose `mem_limit`/`cpus` are honored in non-Swarm mode; set CPU/memory requests+limits in Kubernetes and alert on throttling/OOM (cAdvisor).

### Data lifecycle, HA, and backups

- [ ] **Object storage and HA.** Single-node filesystem Loki/Tempo and single Prometheus are for development/small single-host use. See §3 for the production topology.
- [ ] **Backups.** Define RPO/RTO. Back up the Grafana SQLite DB/volume (or migrate to external PostgreSQL), Prometheus snapshots, Alertmanager silences/nflog, any logs/traces you must retain. Loki/Tempo with object storage use bucket lifecycle + versioning. Test restores, including volume ownership (Loki data must be readable by UID 10001).
- [ ] **Retention and legal.** 7 days is chosen for laptop disk bounds. Set retention by policy and cost. Loki/Tempo delete markers are asynchronous; document delayed deletion. Redact PII at the source where possible; logs can contain sensitive data even with AIOps redaction (which only protects evidence/LLM egress, not Loki storage).
- [ ] **Capacity planning.** Estimate spans/s, log MB/s, active series, traces/s × retention. Use the Collector's throughput, queue and cardinality metrics; set Prometheus `retention.size` with ~20% disk headroom for compaction; Tempo/Loki compactor need temporary disk headroom.
- [ ] **Upgrade and rollback.** Pin image digests (`image: repo@sha256:…`) after review; read release notes for breaking config changes (Tempo 3.x removed top-level `compactor`; Collector 0.167 deprecated `batch`, renamed connectors; Grafana 13 still supports `/api/dashboards/db` but `/apis` is the future path). Stage upgrades, keep previous digests, take volume snapshots. CI validates configs with the pinned images.

### Observability of the observability stack

- [ ] Prometheus/Grafana/Tempo/Loki/Alertmanager are scraped by Prometheus; alert on `up == 0`, disk usage, TSDB WAL/corruption warnings, Loki compactor errors, Tempo backend-worker errors, Grafana datasource health, certificate expiry on external synthetic targets. Add an **external** dead-man's-switch (e.g. healthchecks.io or a second Prometheus) because a totally failed local Prometheus cannot alert on itself. Alertmanager should use a secondary receiver (Slack/PagerDuty/email) in addition to the AIOps webhook; do not make AIOps a single point of alert delivery.
- [ ] Collector internal metrics only appear in the local pipeline. Scrape them from an external monitoring system in production so a broken gateway is visible when its own Prometheus scrape target is down.
- [ ] Enable Grafana audit logs / usage insights and Alertmanager HA (3 replicas with gossip) for production.

### AIOps and LLM data handling

- [ ] Decide your LLM data policy: hosted provider (data leaves your network) vs self-hosted (Ollama/vLLM inside your perimeter) vs offline heuristics only (`AI_API_KEY` unset). `REDACT_EVIDENCE=true` is on by default but is regex-based — do not rely on it as the only control for highly sensitive logs. Add application-level redaction before logging sensitive fields, or disable LLM enrichment for those services.
- [ ] Scope `MAX_LOG_SAMPLES`, `TRIAGE_WINDOW_MINUTES`, log retention, and model context limits to control cost and exposure. LLM calls are bounded (1 request per triage, optional single retry only on `response_format` rejection, 25s default timeout).
- [ ] Add authentication/rate limiting at the proxy (above). Monitor API spend per provider; auto-triage is rate-limited by per-service cooldown (90s) and concurrency 2, but a noisy Alertmanager can still trigger many distinct services.
- [ ] Review model output before acting: UI labels LLM mode and confidence; evidence IDs are validated, but the narrative can still be wrong. Keep the heuristic fallback path tested in CI.

## 3. Scaling blueprint

| Tier | When | What changes |
|---|---|---|
| **Single-node Compose (this repo)** | Hackathons, laptops, labs, small single-host deployments | As shipped. Bounded retention, local volumes, no HA. |
| **Hardened single host / VM** | Internal shared dev or staging with real users | TLS + SSO proxy, external DB for Grafana, object storage for Loki/Tempo (S3/MinIO/GCS), remote-write Prometheus → Mimir or Thanos sidecar, Alertmanager HA + real receivers, remove Docker socket, non-root, external dead-man's switch, off-host backups. |
| **Kubernetes** | Multi-team production, autoscaling, HA | OpenTelemetry Operator auto-instrumentation or app SDKs → gateway Collector Deployment (HPA) → Tempo/Loki/Prometheus or Grafana Cloud/Mimir; agent Collector DaemonSet or eBPF for node/container metrics/logs; kube-prometheus-stack; Grafana HA with external PostgreSQL (and optional NATS on 13.4+); Tempo 3.x microservices requires object storage plus Kafka/Redpanda for ingest; Loki distributed mode with object storage (note: Loki SSD/single-binary modes differ; Loki 4.0 removes some legacy SSD mode). |
| **Managed backend** | Team wants to keep dashboards/AIOps but not run storage | Point the Collector exporters at Grafana Cloud (Tempo/Loki/Mimir/Prometheus) or any OTLP-compatible vendor; keep Grafana datasources + AIOps metric names. Collector is the portability layer. |

### Collector topology at scale

- Apps → agent Collector (small, local, no connectors, OTLP receiver → `load_balancing` exporter keyed by traceID) → gateway Collector tier (connectors `span_metrics` + `service_graph` before any tail sampling; then `tail_sampling` if needed → Tempo/Loki/Prometheus remote-write).
- Run at least 2 gateway replicas behind a load balancer. `service_graph` needs client and server spans of a trace paired on the same connector instance; use `load_balancing` routing by traceID or a single connector-owning tier to avoid missing edges.
- **Tail sampling placement:** connectors must see spans *before* tail sampling (processors run before exporters in a pipeline). Use a separate upstream pipeline/tier if you need both sampled traces and unsampled span metrics.
- **Single metrics writer:** if the Collector generates RED/service graph, keep Tempo's `metrics_generator` disabled (and vice versa). When multiple collectors emit connector metrics, exclude `collector.instance.id` (already done) and aggregate with `sum by (service_name, …)`; use `resource_metrics_key_attributes` to keep resource hashes stable if pods churn.
- **Loki/Tempo limits:** raise ingestion limits deliberately, use object storage, run one compactor/backend-worker, monitor queue/drop metrics. Keep OTLP label mappings bounded (do not index high-cardinality attributes).
- **Grafana:** external PostgreSQL, 2+ replicas behind a load balancer, shared session/secret keys, provisioning baked into the image or config maps, dashboards managed via GitOps/API, service account tokens scoped per automation.

## 4. Windows / Docker Desktop notes

- Named volumes avoid NTFS bind-mount permission issues; use `docker compose down -v` only when you intend to erase data.
- Ports that conflict: `GRAFANA_PORT`, `PROMETHEUS_PORT`, `ALERTMANAGER_PORT`, `LOKI_PORT`, `TEMPO_PORT`, `CHECKOUT_PORT`, `INVENTORY_PORT`, `OTLP_GRPC_PORT`, `OTLP_HTTP_PORT`, `AIOPS_PORT`, `ALLOY_UI_PORT`.
- WSL2 memory: ~8 GB total is enough for defaults; lower Grafana to 512 MiB if memory is tight (it may log plugin-load pressure), or stop Alloy and remove its volume if you do not need the stdout fallback.
- If you change `GRAFANA_PORT`, update `GRAFANA_ROOT_URL`, `PUBLIC_GRAFANA_URL`, `PUBLIC_AIOPS_URL`, and the `dashboard_url` annotations in `configs/prometheus/rules/20-alerts.yml` (currently `http://localhost:3000/d/...`).
- `loki-init` exiting 0 is expected; `docker compose ps` hides exited containers, `docker compose ps -a` shows it.

## 5. Pre-launch checklist (condensed)

1. [ ] Branding/ownership: update dashboard titles/links, alert `dashboard_url`, README; choose a licence appropriate for your organization.
2. [ ] Secrets rotated and injected from a secret store; default admin password removed; AIOps uses a service-account token.
3. [ ] TLS + SSO/reverse proxy; admin interfaces not publicly reachable; AIOps API authenticated; fault endpoint removed/tokenized.
4. [ ] Docker socket removed or proxied; Collector/Alloy non-root; host rootfs mounted if host metrics are needed.
5. [ ] Object storage/HA chosen; backups tested; retention set by policy; disk alerts enabled.
6. [ ] External alert delivery + dead-man's switch configured; runbooks linked in your on-call tool; SLO burn alerts adopted.
7. [ ] LLM policy decided; redaction reviewed on real log samples; rate/cost limits configured.
8. [ ] CI green on the release commit; image digests recorded; upgrade/rollback plan written.
9. [ ] Load test at expected peak (spans/s, log MB/s, traces/s); tune batch/queue/memory and retention; verify dashboards remain responsive.
10. [ ] Game day: inject failure, confirm alert → triage → dashboard/trace/log path and recovery within SLO.

## 6. Reference material

The architecture and configuration choices above were validated against official documentation and live images on 2026-12-17, including Grafana Loki/Tempo/Alloy docs, OpenTelemetry Collector Contrib component READMEs and 0.167 release notes, Prometheus/Alertmanager configuration references, Docker Compose specification, and Grafana provisioning/datasource documentation. Where upstream behavior changes (for example, Collector component renames, Grafana `/apis` migration, Loki 4.0 modes), re-run `sh scripts/validate-configs.sh` and the smoke/incident tests after upgrading.
