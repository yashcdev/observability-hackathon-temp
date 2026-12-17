# Add Your Application

This stack is designed so that **any** application sending OpenTelemetry data gets dashboards, alerts, log/trace correlation, and AIOps coverage without editing platform configs. There are three levels of effort.

## 0. TL;DR — the contract

| Setting | Value |
|---|---|
| OTLP endpoint (base URL) | `http://otel-collector:4318` (HTTP/protobuf) or `http://otel-collector:4317` (gRPC) |
| Protocol | `http/protobuf` — supported by every zero-code path and the demo services |
| Identity | `OTEL_SERVICE_NAME=<compose-service-name>` |
| Environment | `deployment.environment.name=local` in `OTEL_RESOURCE_ATTRIBUTES` |
| Network | attach the service to the Compose `apps` network (`networks: [apps]`) |
| Logs | OTLP logs are preferred. If the app already exports logs via OTLP, add `labels: {otel.logs.exclude: "true"}` so Alloy does not duplicate stdout. If it only logs to stdout, Alloy collects it automatically. |

Minimal Compose service:

```yaml
services:
  my-service:
    build: ./my-service
    environment:
      OTEL_SERVICE_NAME: my-service
      OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318
      OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf
      OTEL_TRACES_EXPORTER: otlp
      OTEL_METRICS_EXPORTER: otlp
      OTEL_LOGS_EXPORTER: otlp
      OTEL_RESOURCE_ATTRIBUTES: deployment.environment.name=local,service.version=1.0.0
    networks: [apps]
    labels:
      otel.logs.exclude: "true"   # remove if the app does NOT export logs via OTLP
    depends_on:
      otel-collector:
        condition: service_started
```

Or layer the snippet without editing the core compose file:

```bash
cp examples/compose.override.otel.yml /tmp/override.yml   # edit service name/build/ports
docker compose -f docker-compose.yml -f /tmp/override.yml up -d --build my-service
```

After the app sends its first traces, AIOps discovers it within `DISCOVERY_INTERVAL_SECONDS` (default 20s), detects its runtime (Python/Node.js/JVM/Go), and generates `<service> · Service 360` in Grafana's **AI Generated** folder. The universal `Service 360` template, Platform Overview, and alert rules pick it up immediately via `service_name` labels.

---

## 1. Zero-code instrumentation recipes

The versions below were the current stable releases verified on 2026-12-17. Pin them in your app for reproducibility.

### Python (FastAPI / Flask / Django)

Packages: `opentelemetry-distro==0.67b1`, `opentelemetry-exporter-otlp-proto-http==1.46.1`, `opentelemetry-sdk==1.46.1`, plus the instrumentation for your framework (`opentelemetry-instrumentation-fastapi==0.67b1`, `-flask`, `-django`, `-httpx` / `-requests`) and `opentelemetry-instrumentation-logging==0.67b1` for logs. Optional runtime metrics: `opentelemetry-instrumentation-system-metrics==0.67b1`.

```dockerfile
FROM python:3.14.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# opentelemetry-instrument configures traces, metrics, logs and auto-instrumentation from OTEL_* env vars.
CMD ["opentelemetry-instrument", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
```

```dotenv
OTEL_SERVICE_NAME=my-python-app
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_TRACES_EXPORTER=otlp
OTEL_METRICS_EXPORTER=otlp
OTEL_LOGS_EXPORTER=otlp
OTEL_SEMCONV_STABILITY_OPT_IN=http
OTEL_METRIC_EXPORT_INTERVAL=10000
OTEL_PYTHON_FASTAPI_EXCLUDED_URLS=health,healthz,metrics
OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local,service.version=1.0.0
```

Pitfalls verified against 0.67b1 / 1.46.1:

- **Do not set `OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED`** — it is rejected in 0.67b1; install `opentelemetry-instrumentation-logging` and let `opentelemetry-instrument` attach the `LoggingHandler`. Keep your own stdout handler with `addHandler`/`basicConfig`; never replace root handlers after instrumentation or you drop the OTLP handler.
- **Stable HTTP metrics need opt-in:** without `OTEL_SEMCONV_STABILITY_OPT_IN=http`, server spans use legacy `http.*` attributes and metrics are emitted as `http.server.duration` (ms). `http/dup` emits both and risks double counting.
- Use `opentelemetry-exporter-otlp-proto-http` to avoid pulling gRPC (`grpcio`) if you use HTTP/protobuf.
- `opentelemetry-instrument` must be PID 1 (exec form `CMD`) so SIGTERM reaches it and spans/logs flush on `docker compose down`.
- SQL/HTTP libraries are only instrumented if their instrumentation package is installed (`opentelemetry-instrumentation-httpx`, `-requests`, `-psycopg`, `-sqlalchemy`, …).

The demo `apps/checkout-api` is a complete working example (custom OTel metrics, fault injection, structured logging, excluded health route).

### Node.js (Express / Fastify / Nest)

Current packages: `@opentelemetry/sdk-node@0.303.0`, `@opentelemetry/exporter-{trace,metrics,logs}-otlp-proto@0.303.0`, `@opentelemetry/sdk-trace@3.2.0`, `@opentelemetry/sdk-metrics@3.2.0`, `@opentelemetry/sdk-logs@3.2.0`, `@opentelemetry/resources@3.2.0`, `@opentelemetry/api@1.10.0`, `@opentelemetry/auto-instrumentations-node@0.85.0` (or individual instrumentations such as `instrumentation-http@0.303.0`, `instrumentation-express@0.75.0`, `instrumentation-pg@0.80.0`), runtime metrics `@opentelemetry/host-metrics@0.40.0` and `@opentelemetry/instrumentation-runtime-node@0.40.0`.

CommonJS zero-code style (load before your app):

```bash
npm install @opentelemetry/auto-instrumentations-node@0.85.0 @opentelemetry/exporter-trace-otlp-proto@0.303.0 \
  @opentelemetry/exporter-metrics-otlp-proto@0.303.0 @opentelemetry/exporter-logs-otlp-proto@0.303.0
node --require @opentelemetry/auto-instrumentations-node/register app.js
```

Or use the explicit SDK like `apps/inventory-api/instrumentation.cjs` for full control of logs, metrics, runtime instrumentation and pg settings.

Pitfalls verified against SDK 0.303.0 / 3.2.0:

- **OTel JS 3.x processor constructors take an options object:** `new BatchSpanProcessor({ exporter, scheduledDelayMillis: 1000 })`, `new BatchLogRecordProcessor({ exporter })`, not `(exporter, options)`.
- **Use the logs API exported by `@opentelemetry/api`** (`const { logs, SeverityNumber } = require('@opentelemetry/api')`). The separate `@opentelemetry/api-logs` package has a different global and stays a no-op with `NodeSDK`.
- **CommonJS is the well-tested path** for `--require` instrumentation; ESM requires `--import` plus loader hooks and log correlation with some loggers can silently drop.
- `@opentelemetry/auto-instrumentations-node@0.85.0` requires Node ≥ 22.15. The demo uses Node 26.15.
- HTTP client/server instrumentation emits stable semconv (`http.server.request.duration`) directly. Do not also scrape `prom-client` HTTP metrics into the same panels.

### Java (Spring Boot, Quarkus, Micronaut, plain JVM)

Use the OpenTelemetry Java agent (current verified release `2.34.0`):

```dockerfile
FROM eclipse-temurin:21-jre
ARG OTEL_JAVAAGENT_VERSION=2.34.0
ADD --chmod=644 https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v${OTEL_JAVAAGENT_VERSION}/opentelemetry-javaagent.jar /otel/opentelemetry-javaagent.jar
COPY build/libs/app.jar /app/app.jar
ENTRYPOINT ["java", "-javaagent:/otel/opentelemetry-javaagent.jar", "-jar", "/app/app.jar"]
```

```dotenv
OTEL_SERVICE_NAME=my-java-app
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_TRACES_EXPORTER=otlp
OTEL_METRICS_EXPORTER=otlp
OTEL_LOGS_EXPORTER=otlp
OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=local,service.version=1.0.0
```

- Pin the agent version and ideally verify its SHA-256 in CI. In regulated environments, download it in a build stage rather than at container runtime.
- The agent auto-instruments Spring MVC/WebFlux, JDBC, HTTP clients, gRPC, logback/log4j (trace/span IDs in MDC) and emits JVM runtime metrics (`jvm_memory_used_bytes`, `jvm_gc_duration_seconds_bucket`, `jvm_thread_count`, `jvm_cpu_recent_utilization_ratio`, …).
- Spring Boot Actuator/Micrometer also exposes `/actuator/prometheus` with different metric names (`http.server.requests`, Micrometer `jvm_*`). Pick one path per signal — do not sum Micrometer and OTel duplicates.
- The provisioned **Runtime: JVM** dashboard targets `jvm_*` metrics (with regex fallbacks for `jvm_memory_used`/`jvm_gc_duration_bucket` variants) and is empty until a JVM service connects.

### Go

Go has no official language-agent zero-code path. Two options:

1. **Compile-time zero-code with `otelc`** (v1.3.0 requires **Go ≥ 1.26**): wrap the build with `otelc` and set the standard `OTEL_*` env vars. Verify the generated binary includes the OTLP exporters you need.
2. **Manual SDK + `otelhttp`** (verified versions `go.opentelemetry.io/otel v1.48.0`, `go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp v0.73.0`, `otelslog v0.21.1`, `otlploghttp v0.24.0`):
   - set a global propagator (`TraceContext` + `Baggage`) explicitly;
   - set the service name via `resource.NewWithAttributes` / `semconv` or `OTEL_SERVICE_NAME`;
   - parse `OTEL_EXPORTER_OTLP_ENDPOINT` and append `/v1/traces`, `/v1/metrics`, `/v1/logs` for the HTTP exporters (`otlptracehttp`, `otlpmetrichttp`, `otlploghttp`) because exporter-specific endpoint env vars are used as-is;
   - wrap handlers with `otelhttp.NewHandler` and clients with `otelhttp.NewTransport`;
   - emit logs with `otelslog` so trace/span IDs are attached.
3. **eBPF alternative:** OpenTelemetry eBPF Instrumentation (OBI, `otel/ebpf-instrument` v1.0.1) can generate HTTP/gRPC spans and RED metrics for Linux processes without code changes, but does not provide application logs or trace IDs for log correlation.

Go runtime metrics (`go_goroutine_count`, `go_memory_used_bytes`, `go_schedule_duration_seconds_bucket`, …) feed the **Runtime: Go** dashboard. They are Development-status semconv; enable opt-in GC pause metrics with `OTEL_GO_X_RUNTIME_METRICS_OPTIN=go.memory.gc.pause.duration` if needed.

### .NET

Use the OpenTelemetry .NET automatic instrumentation (verified release `v1.20.0`): set `CORECLR_ENABLE_PROFILING=1`, `CORECLR_PROFILER={918728DD-259F-4A6A-AC2B-B85E1B658318}`, `CORECLR_PROFILER_PATH=<path>/OpenTelemetry.AutoInstrumentation.Native.so` (`.dll` on Windows), `DOTNET_STARTUP_HOOKS=<path>/OpenTelemetry.AutoInstrumentation.dll`, `OTEL_DOTNET_AUTO_HOME=<dir>`, and the same `OTEL_SERVICE_NAME`, `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`, `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`, exporters and resource attributes. Pin the release archive and verify its checksum in the Dockerfile.

### Anything else

If your runtime has an OpenTelemetry SDK or OTLP exporter (Ruby, PHP, Rust, Elixir, C++, …), export OTLP/HTTP to `http://otel-collector:4318` with `service.name` and `deployment.environment.name`. If it has no SDK, you still get baseline coverage below.

---

## 2. Coverage for uninstrumented applications

No-code changes required:

- **Logs:** Alloy discovers any container on the Docker socket that does **not** have `otel.logs.exclude=true`. It maps the Compose service label to `service.name` and forwards to the Collector. For JSON stdout, consider a `loki.process` stage in `configs/alloy/config.alloy` to promote `trace_id`/`level` to structured metadata (see Alloy docs).
- **Container metrics:** the Collector `docker_stats` receiver emits CPU, memory, memory %, network, block I/O, and packet drops; Compose labels map to `service_name`. See the **Infrastructure** dashboard.
- **Host metrics:** `host_metrics` receiver. In the local stack it runs without `root_path`, so it reports the Docker Linux VM. For true host metrics in production, mount `/:/hostfs:ro` (Linux) and set `root_path: /hostfs` in `configs/otel-collector/config.yaml`, then rerun `validate-configs.sh`.
- **Synthetic checks:** add an HTTP health URL to `configs/prometheus/targets/external.yml` (hot-reloaded, no restart):

```yaml
- targets:
    - https://your-app.example.com/health
  labels:
    check: public
```

- **Postgres / Redis / queues:** add standard exporters (e.g. `postgres_exporter`, `redis_exporter`, `oliver006/redis_exporter`) and scrape them via a new job in `configs/prometheus/prometheus.yml`, or use the Collector's corresponding receivers. Optional community dashboards for these exist — see `docs/COMMUNITY_DASHBOARDS.md`.

> Applications on the host (outside Docker) can send OTLP to `http://localhost:4318`. They will not be on the `apps` network and Alloy will not see their stdout; use OTLP logs or a collector on the host.

---

## 3. Kubernetes (production path)

- Deploy the **OpenTelemetry Operator** (`v0.165.0` at time of writing) with a gateway Collector Deployment (this repo's Collector config works with small changes: remove `docker_stats`, add `k8sattributes`/`kubelet_stats` and `resource_detection`).
- Add an `Instrumentation` custom resource (`opentelemetry.io/v1alpha1`) per namespace/language, defaulting to OTLP/HTTP to the gateway service. Workloads opt in with a pod annotation: `instrumentation.opentelemetry.io/inject-python: "true"`, `inject-nodejs`, `inject-java`, `inject-dotnet`, or `inject-sdk` for Go/manual.
- Keep the identity contract identical: `service.name` should equal the Kubernetes workload/service name; set `deployment.environment.name` and `service.version` (image tag or Git SHA) via the Instrumentation resource or pod env.
- Recommended production topology: agent Collector (DaemonSet) or Operator auto-instrumentation → gateway Collector (Deployment, HPA) → Tempo/Loki/Prometheus (or Grafana Cloud/Mimir). Add tail sampling in a gateway tier after the connectors if required.

---

## 4. Verify your integration

After `docker compose up -d` with your service attached:

```bash
# Spans/metrics arriving for your service?
curl -sG 'http://localhost:9090/api/v1/label/service_name/values' | jq
curl -sG 'http://localhost:9090/api/v1/query' --data-urlencode 'query=sum by (span_kind) (traces_span_metrics_calls_total{service_name="my-service"})' | jq '.data.result'

# Logs in Loki?
curl -sG 'http://localhost:3100/loki/api/v1/label/service_name/values' | jq

# AIOps discovered the service and generated a dashboard?
curl -s http://localhost:8088/api/services | jq '.services[] | select(.service=="my-service")'
```

In Grafana:

- **Service 360 (template)** → choose `my-service` in the Service variable.
- **Dashboards → AI Generated** → `<my-service> · Service 360`.
- **Explore → Tempo** → search `{ resource.service.name = "my-service" }`.

## 5. Common pitfalls

| Symptom | Likely cause |
|---|---|
| Service appears in Platform Overview but logs are duplicated | App exports OTLP logs **and** Alloy tails stdout — add `otel.logs.exclude: "true"` label. |
| No spans, but container metrics exist | App cannot resolve/reach `otel-collector` (missing `networks: [apps]`), wrong port/protocol (`4317` gRPC vs `4318` HTTP), or missing instrumentation package. |
| Spans arrive, but Service 360 shows no logs | Logs not exported via OTLP and container was excluded; or logger attached after instrumentation replaced root handlers; or `service.name` differs from traces. |
| `unknown_service:...` in telemetry | `OTEL_SERVICE_NAME` / `service.name` resource attribute not set. |
| `http_server_request_duration_*` missing for Python | `OTEL_SEMCONV_STABILITY_OPT_IN=http` not set. |
| Span names explode cardinality (`GET /users/12345`) | App uses raw URLs as span names. Keep route templates; enable `redaction.url_sanitizer` or ensure `http.route` is set. |
| Traces missing in Tempo / logs missing in Loki | Check **Collector Health** for refusals/drops/queue growth, then `docker compose logs otel-collector`. |
| Browser/API spans missing on outgoing calls | Client library instrumentation not installed, or propagator not W3C TraceContext. |
| Service 360 variable does not list the service | No `server` spans yet, or `deployment_environment_name` label absent (use the template's Environment = All). |

For contribution-style how-tos and the exact identity/label mappings of the shipped dashboards, see [ARCHITECTURE.md](ARCHITECTURE.md), [DASHBOARDS.md](DASHBOARDS.md), and [AIOPS.md](AIOPS.md).
