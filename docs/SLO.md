# SLOs and Error Budgets

## Service level indicators

For every service that emits server spans, the stack derives one availability SLI generically — no per-service rule authoring:

```promql
# Error ratio over window W (server spans only)
(
  sum(rate(traces_span_metrics_calls_total{service_name="checkout-api", span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[W]))
  or vector(0)
) /
sum(rate(traces_span_metrics_calls_total{service_name="checkout-api", span_kind="SPAN_KIND_SERVER"}[W]))
```

- **Good events:** server spans that did not end with `status_code="STATUS_CODE_ERROR"`.
- **Valid events:** all server spans (`span_kind="SPAN_KIND_SERVER"`).
- **Availability:** `1 − error ratio`.
- **Error budget:** `1 − SLO target`. For a 99% SLO the budget is 1% of requests; for 99.5% it is 0.5%; for 99.9% it is 0.1%.
- **Burn rate:** `error ratio ÷ error budget`. 1× means the budget is being consumed at exactly the rate the SLO allows over its period; 6× is 6 times faster; 14.4× exhausts a 30-day budget in ~2 days.

Latency SLI: p95 server-span duration from `traces_span_metrics_duration_milliseconds_bucket` (converted to seconds).

> **Why server spans from the connector?** They exist for every language without per-service metric-name mapping, include HTTP/gRPC/DB-aware status, and respect one status convention (`STATUS_CODE_ERROR`). Client spans are used separately for dependency latency/diagnosis, not for the service's own SLI.

## Recording rules shipped

`configs/prometheus/rules/10-recording.yml` defines (11 rules total):

| Recorded series | Window | Purpose |
|---|---|---|
| `service:span_calls:rate5m`, `service:span_errors:rate5m`, `service:span_error_ratio:ratio5m` | 5m | Dashboards (availability, error ratio, burn) |
| `service:span_latency_p95:seconds5m`, `service:span_latency_p99:seconds5m` | 5m | Latency dashboards/alerts |
| `service:slo_error_budget_burn5m` | 5m | SLO & Alerts dashboard (99% SLO) |
| `service:span_calls:rate2m`, `service:span_errors:rate2m`, `service:span_error_ratio:ratio2m` | 2m | Fast demo alerting |
| `service:slo_error_budget_burn2m` | 2m | Fast burn alert |
| `collector:receiver_refused:rate5m` | 5m | Collector refusal alert |

Ratio rules zero-fill the numerator with `(errors or 0 * calls) / calls` so a service with traffic but no errors reports 0 rather than disappearing.

## Demo alert windows vs production

The shipped rules are tuned so a 30–90 second fault injection produces a visible alert and auto-triage during a demo:

| Alert | Expression | For | SLO basis |
|---|---|---|---|
| `ServiceHighErrorRate` (critical) | `service:span_error_ratio:ratio2m > 0.05 and service:span_calls:rate2m > 0.05` | 45s (`keep_firing_for: 1m`) | symptom |
| `ServiceErrorBudgetFastBurn` (warning) | `service:slo_error_budget_burn2m > 6 and ratio2m > 0.01 and calls > 0.05` | 1m | 99% SLO, 6× burn over 2m |
| `ServiceHighLatencyP95` | `service:span_latency_p95:seconds5m > 1.2 and calls > 0.05` | 2m | latency symptom |
| `ServiceHighLatencyP99` | `service:span_latency_p99:seconds5m > 2.5 and calls > 0.05` | 3m | tail-latency symptom |

For production, replace the 2m "fast" variants with **multi-window, multi-burn-rate** alerts (Google SRE Workbook pattern). Example rule group for a 99.9% availability SLO over 30 days:

```yaml
groups:
  - name: slo-burn-rate
    interval: 30s
    rules:
      # Page: 14.4x burn over 1h, confirmed over 5m.
      - alert: SLOErrorBudgetFastBurn
        expr: |
          (
            sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[1h]))
            / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[1h]))
          ) > (14.4 * 0.001)
          and
          (
            sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[5m]))
            / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[5m]))
          ) > (14.4 * 0.001)
        for: 2m
        labels:
          severity: critical
          slo: "99.9"
        annotations:
          summary: "{{ $labels.service_name }} is burning its 99.9% error budget at >14.4x"
          runbook_url: "docs/RUNBOOK.md#serviceerrorbudgetfastburn"

      # Ticket: 6x burn over 6h, confirmed over 30m.
      - alert: SLOErrorBudgetSlowBurn
        expr: |
          (
            sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[6h]))
            / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[6h]))
          ) > (6 * 0.001)
          and
          (
            sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[30m]))
            / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[30m]))
          ) > (6 * 0.001)
        for: 5m
        labels:
          severity: warning
          slo: "99.9"
        annotations:
          summary: "{{ $labels.service_name }} is burning its 99.9% error budget at >6x"
          runbook_url: "docs/RUNBOOK.md#serviceerrorbudgetfastburn"

      # Ticket: 1x burn over 3 days, confirmed over 6h (budget nearly gone).
      - alert: SLOErrorBudgetExhausted
        expr: |
          (
            sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[3d]))
            / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[3d]))
          ) > 0.001
          and
          (
            sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER", status_code="STATUS_CODE_ERROR"}[6h]))
            / sum by (service_name) (rate(traces_span_metrics_calls_total{span_kind="SPAN_KIND_SERVER"}[6h]))
          ) > 0.001
        for: 15m
        labels:
          severity: warning
          slo: "99.9"
        annotations:
          summary: "{{ $labels.service_name }} has exhausted its 99.9% error budget"
          runbook_url: "docs/RUNBOOK.md#serviceerrorbudgetfastburn"
```

Adjust the `0.001` budget factor to `1 - SLO` (e.g. `0.01` for 99%, `0.005` for 99.5%). Keep symptom alerts (`ServiceHighErrorRate`, latency, synthetic probes) as fast, obvious pages and use burn-rate alerts to decide paging vs ticketing policy. Avoid paging twice for the same incident: use Alertmanager inhibition or route both to the same receiver.

## Measuring SLO attainment over 30 days

The demo stack keeps 7 days of Prometheus data and uses 5m/1h windows in panels. For true 30-day attainment and budget-remaining panels:

- keep recording rules such as `service:span_error_ratio:ratio30d` (or use Prometheus/Mimir long-term storage);
- compute **budget consumed** = `sum_over_time(error_ratio_good_bad[30d]) / total_requests` or `1 - (bad_events / (budget * valid_events))`;
- label panels clearly (`30d` vs `1h`), and align the dashboard SLO target variable with the alerting SLO;
- report attainment per service, per route for critical journeys, and track error budget policy in your team wiki.

## Error budget policy (example)

1. **Budget healthy (>25% remaining):** normal release cadence.
2. **Budget <25% remaining:** release risk review; prioritize reliability work; investigate top error signatures from AIOps triage.
3. **Budget exhausted or fast burn (>14.4× for 1h):** freeze risky releases for the affected service until burn <1× for 24h, require post-incident review with concrete follow-ups.
4. **Exceptions:** planned maintenance or dependency incidents outside the team's control can be documented and excluded only if the SLO definition permits it.

## Pitfalls

- **Low traffic:** a single 500 at 0.01 req/s can be 100% error ratio. Traffic guards (`calls > 0.05`) prevent alerts on tiny denominators; dashboards should show request rate next to error ratio.
- **No data vs healthy:** ratios without a denominator return no series; `ServiceHighErrorRate` requires traffic, while `NoServiceSpansFlowing` catches telemetry gaps. Emit synthetic probes for user-facing availability independent of app instrumentation.
- **Status-code semantics:** `span_metrics` marks errors via OTel span status (`STATUS_CODE_ERROR`). Ensure your SDK/instrumentation sets error status for 5xx/gRPC errors. Client 4xx responses are often intentionally not errors; adjust SLI definition if your API contract treats them as failures.
- **Sampling:** the stack uses `parentbased_always_on` for the demo. If you add head or tail sampling, span-derived SLIs reflect the sampled traffic; sample consistently or compute SLOs from unsampled metrics.
- **Unit drift:** duration buckets are milliseconds (`histogram.unit: ms`). If you switch the Collector connector to seconds, update every `traces_span_metrics_duration_milliseconds_*` query, rule, and AIOps `METRIC_*` variable together.
- **Mixing generators:** never enable Tempo's metrics-generator alongside the Collector `span_metrics` connector; you will get duplicate series.
- **SLO scope:** availability alone can look fine while latency suffers; pair availability with the p95/p99 SLO and synthetic checks for user-facing endpoints.
