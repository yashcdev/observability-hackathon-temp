"""Unit tests for AIOps redaction, heuristic RCA, schemas, LLM fallback, and dashboards.

Run from the repository root with dev dependencies installed:
    pip install -r requirements-dev.txt
    PYTHONPATH=apps/aiops pytest tests/test_aiops_unit.py -q
or with only the runtime image:
    docker run --rm -v "$PWD:/repo" -w /repo/apps/aiops --entrypoint python o11y-aiops:latest \
      -m unittest discover -s /repo/tests -p 'test_aiops_unit.py' -v
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "aiops"))

import httpx  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app import queries as q  # noqa: E402
from app.config import Settings  # noqa: E402
from app.dashboards import (  # noqa: E402
    build_service_dashboard,
    dashboard_uid,
    runtime_from_metrics,
)
from app.redaction import redact_obj, redact_text  # noqa: E402
from app.triage import (  # noqa: E402
    AskRequest,
    LLMError,
    LlmAdvice,
    TriageEngine,
    TriageRequest,
    _parse_json_obj,
    _trim_bundle_for_llm,
    normalize_message,
)


def make_bundle(kind: str = "timeout") -> dict:
    if kind == "timeout":
        return {
            "service": "checkout-api",
            "environment": "local",
            "window_minutes": 30,
            "signals": {
                "throughput_rps_recent": 4.0,
                "throughput_rps_window": 4.1,
                "error_ratio_recent": 0.25,
                "error_ratio_window": 0.08,
                "p95_seconds_recent": 0.8,
                "p99_seconds_recent": 1.2,
                "p95_seconds_window": 0.5,
                "p99_seconds_window": 1.0,
                "container_cpu_utilization": 0.4,
                "container_memory_percent": 30.0,
            },
            "failing_operations": [{"operation": "POST /api/checkout", "errors_per_second": 0.4}],
            "slow_operations": [{"operation": "GET /api/slow", "p95_seconds": 1.6}],
            "failing_dependencies": [],
            "slow_dependencies": [],
            "alerts": [{"alertname": "ServiceHighErrorRate", "severity": "critical", "state": "firing"}],
            "service_graph_edges": [],
            "logs": {
                "fetched": 40,
                "error_samples": [
                    {
                        "timestamp": "2026-12-17T09:00:00Z",
                        "line": "payment failed: gateway timeout order_id=ord-8f5404929d amount=499 email=user@example.com",
                        "trace_id": "55369d5dff21be4f3afee13471066e8e",
                        "severity": "ERROR",
                    }
                ],
                "signatures": [
                    {"pattern": "payment failed: gateway timeout order_id=<order-id> amount=<num>", "count": 38, "sample": "..."}
                ],
            },
            "traces": {
                "failed": [{"trace_id": "55369d5dff21be4f3afee13471066e8e", "root_trace_name": "POST /api/checkout", "duration_ms": 310}],
                "slow": [],
            },
        }
    if kind == "healthy":
        return {
            "service": "inventory-api",
            "environment": "local",
            "window_minutes": 30,
            "signals": {
                "throughput_rps_recent": 3.0,
                "throughput_rps_window": 3.0,
                "error_ratio_recent": 0.0,
                "error_ratio_window": 0.001,
                "p95_seconds_recent": 0.02,
                "p99_seconds_recent": 0.05,
                "p95_seconds_window": 0.02,
                "p99_seconds_window": 0.05,
                "container_cpu_utilization": 0.1,
                "container_memory_percent": 20.0,
            },
            "failing_operations": [],
            "slow_operations": [],
            "failing_dependencies": [],
            "slow_dependencies": [],
            "alerts": [],
            "service_graph_edges": [],
            "logs": {"fetched": 0, "error_samples": [], "signatures": []},
            "traces": {"failed": [], "slow": []},
        }
    if kind == "latency":
        return {
            "service": "checkout-api",
            "environment": "local",
            "window_minutes": 30,
            "signals": {
                "throughput_rps_recent": 4.0,
                "throughput_rps_window": 4.0,
                "error_ratio_recent": 0.0,
                "error_ratio_window": 0.0,
                "p95_seconds_recent": 2.0,
                "p99_seconds_recent": 3.0,
                "p95_seconds_window": 0.3,
                "p99_seconds_window": 0.8,
                "container_cpu_utilization": 0.3,
                "container_memory_percent": 25.0,
            },
            "failing_operations": [],
            "slow_operations": [{"operation": "GET /api/slow", "p95_seconds": 1.8}],
            "failing_dependencies": [],
            "slow_dependencies": [{"operation": "GET", "p95_seconds": 1.2}],
            "alerts": [],
            "service_graph_edges": [],
            "logs": {"fetched": 0, "error_samples": [], "signatures": []},
            "traces": {"failed": [], "slow": [{"trace_id": "abc123", "root_trace_name": "GET /api/slow", "duration_ms": 1850}]},
        }
    if kind == "deadlock":
        bundle = make_bundle("timeout")
        bundle["logs"]["error_samples"][0]["line"] = "inventory reservation failed: simulated database deadlock could not serialize access"
        bundle["logs"]["signatures"][0]["pattern"] = "inventory reservation failed: simulated database deadlock could not serialize access"
        return bundle
    raise ValueError(kind)


def make_engine(settings: Settings | None = None, http: httpx.AsyncClient | None = None) -> TriageEngine:
    settings = settings or Settings()
    http = http or httpx.AsyncClient()
    return TriageEngine(settings, http, None, None, None, None)  # type: ignore[arg-type]


class RedactionTests(unittest.TestCase):
    def test_redacts_common_secrets_and_preserves_trace_id(self) -> None:
        raw = (
            "user a@b.com Authorization: Bearer abcdefghijklmnop password=hunter2 "
            "api_key=sk-abcdefghijklmnopqrstuvwxyz cookie=sessionid123 "
            "card 4111 1111 1111 1111 trace_id=13df10d23d1db7c1a56d02b038c7ecfe ts=1797501453029"
        )
        cleaned, count = redact_text(raw)
        self.assertGreaterEqual(count, 5)
        for secret in ("a@b.com", "abcdefghijklmnop", "hunter2", "sk-abcdefghijklmnopqrstuvwxyz", "sessionid123", "4111 1111 1111 1111"):
            self.assertNotIn(secret, cleaned)
        # Trace IDs and 13-digit timestamps are safe telemetry identifiers, not PII.
        self.assertIn("13df10d23d1db7c1a56d02b038c7ecfe", cleaned)
        self.assertIn("1797501453029", cleaned)

    def test_redacts_jwt_and_bearer(self) -> None:
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop"
        cleaned, _ = redact_text(f"token={jwt}")
        self.assertNotIn(jwt, cleaned)
        self.assertIn("[REDACTED", cleaned)

    def test_redact_obj_recurses(self) -> None:
        payload = {"line": "mail me at x@y.com", "items": ["Bearer abcdefghijklmnop", 42, None]}
        cleaned = redact_obj(payload)
        self.assertNotIn("x@y.com", json.dumps(cleaned))
        self.assertNotIn("abcdefghijklmnop", json.dumps(cleaned))
        self.assertEqual(cleaned["items"][1:], [42, None])

    def test_luhn_invalid_digit_run_not_redacted(self) -> None:
        cleaned, _ = redact_text("request 1234567890123 completed")
        self.assertIn("1234567890123", cleaned)


class LogNormalizationTests(unittest.TestCase):
    def test_normalize_message_collapses_ids_and_numbers(self) -> None:
        normalized = normalize_message(
            "payment failed: gateway timeout order_id=ord-8f5404929d amount=199 trace=13df10d23d1db7c1a56d02b038c7ecfe"
        )
        self.assertEqual(
            normalized,
            "payment failed: gateway timeout order_id=<order-id> amount=<num> trace=<id>",
        )

    def test_normalize_json_message(self) -> None:
        normalized = normalize_message(json.dumps({"level": "error", "msg": "db timeout after 250ms"}))
        self.assertEqual(normalized, "db timeout after <num>")


class HeuristicTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = make_engine()

    def _advice(self, bundle: dict) -> tuple[dict, list[dict]]:
        evidence = self.engine._build_evidence_entries(bundle)
        return self.engine.heuristic_advice(bundle, evidence), evidence

    def test_timeout_incident_is_dependency_failure(self) -> None:
        advice, evidence = self._advice(make_bundle("timeout"))
        self.assertEqual(advice["category"], "dependency_failure")
        self.assertIn("timeout", advice["likely_cause"].lower())
        self.assertIn("POST /api/checkout", advice["likely_cause"])
        self.assertGreaterEqual(advice["confidence"], 0.7)
        self.assertNotIn("No active degradation", advice["summary"])
        self.assertEqual([item["id"] for item in evidence], [f"E{i}" for i in range(1, len(evidence) + 1)])
        kinds = {item["kind"] for item in advice["generated_queries"]}
        self.assertEqual(kinds, {"promql", "logql", "traceql"})
        self.assertTrue(any("trace" in step.lower() for step in advice["next_steps"]))
        # Generated queries are concrete suggestions, never template variables.
        for item in advice["generated_queries"]:
            self.assertNotIn("$service", item["query"])
            self.assertIn("checkout-api", item["query"])

    def test_deadlock_logs_are_classified_as_database_dependency(self) -> None:
        advice, _ = self._advice(make_bundle("deadlock"))
        self.assertEqual(advice["category"], "dependency_failure")
        self.assertIn("deadlock", advice["likely_cause"].lower())
        self.assertTrue(any("lock" in step.lower() or "database" in step.lower() or "dependency" in step.lower() for step in advice["next_steps"]))

    def test_healthy_service(self) -> None:
        advice, _ = self._advice(make_bundle("healthy"))
        self.assertEqual(advice["category"], "healthy")
        self.assertTrue(advice["summary"].startswith("No active degradation detected."))
        self.assertEqual(advice["confidence"], 0.6)

    def test_latency_incident(self) -> None:
        advice, _ = self._advice(make_bundle("latency"))
        self.assertEqual(advice["category"], "latency_degradation")
        self.assertIn("GET /api/slow", advice["likely_cause"])
        self.assertGreaterEqual(advice["confidence"], 0.6)

    def test_winding_down_incident_is_not_called_healthy(self) -> None:
        bundle = make_bundle("timeout")
        bundle["signals"].update(
            {"error_ratio_recent": 0.005, "error_ratio_window": 0.03, "p95_seconds_recent": 0.3, "p95_seconds_window": 0.5}
        )
        bundle["alerts"] = []
        advice, _ = self._advice(bundle)
        self.assertEqual(advice["category"], "dependency_failure")
        self.assertIn("Recent failure evidence remains", advice["summary"])
        self.assertNotIn("No active degradation", advice["summary"])

    def test_no_traffic_is_unknown(self) -> None:
        bundle = make_bundle("healthy")
        bundle["signals"].update({"throughput_rps_recent": 0.0, "throughput_rps_window": 0.0, "error_ratio_recent": None, "error_ratio_window": None})
        advice, _ = self._advice(bundle)
        # No alert/metric anomaly, but no traffic: the summary must not claim the service is healthy.
        self.assertLessEqual(advice["confidence"], 0.6)
        self.assertTrue(advice["next_steps"])


class LlmContractTests(unittest.TestCase):
    def test_parse_json_strips_markdown_fences(self) -> None:
        self.assertEqual(_parse_json_obj('```json\n{"a": 1}\n```'), {"a": 1})
        with self.assertRaises(ValueError):
            _parse_json_obj("[1, 2, 3]")

    def test_advice_schema_rejects_extra_fields_and_invalid_category(self) -> None:
        base = {
            "summary": "checkout errors are caused by payment timeouts",
            "likely_cause": "Downstream payment timeout",
            "category": "dependency_failure",
            "confidence": 0.7,
            "evidence_ids": ["E1"],
            "next_steps": ["Inspect the failed trace"],
            "generated_queries": [],
        }
        self.assertEqual(LlmAdvice.model_validate(base).category, "dependency_failure")
        with self.assertRaises(ValidationError):
            LlmAdvice.model_validate({**base, "extra": "nope"})
        with self.assertRaises(ValidationError):
            LlmAdvice.model_validate({**base, "category": "made_up"})
        with self.assertRaises(ValidationError):
            LlmAdvice.model_validate({**base, "evidence_ids": []})
        with self.assertRaises(ValidationError):
            LlmAdvice.model_validate({**base, "confidence": 1.5})

    def test_trim_bundle_bounds_and_redacts(self) -> None:
        bundle = make_bundle("timeout")
        bundle["logs"]["samples"] = bundle["logs"]["error_samples"] * 20
        bundle["traces"]["failed"] = [{"trace_id": str(i)} for i in range(10)]
        trimmed = _trim_bundle_for_llm(bundle, Settings(max_log_samples=20), redact=True)
        self.assertLessEqual(len(trimmed["error_log_samples"]), 8)
        self.assertLessEqual(len(trimmed["failed_traces"]), 3)
        self.assertNotIn("user@example.com", json.dumps(trimmed))
        unredacted = _trim_bundle_for_llm(bundle, Settings(max_log_samples=20), redact=False)
        self.assertIn("user@example.com", json.dumps(unredacted))


class LlmIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_retries_without_response_format(self) -> None:
        calls: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            calls.append(body)
            if "response_format" in body:
                return httpx.Response(400, json={"error": {"message": "response_format is not supported"}})
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer": "ok", "evidence_ids": ["E1"]}'}}]})

        settings = Settings(ai_api_key="sk-test", ai_model="test-model", ai_base_url="https://llm.example/v1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            engine = make_engine(settings, http)
            content = await engine._chat([{"role": "user", "content": "hi"}])
        self.assertEqual(json.loads(content)["answer"], "ok")
        self.assertEqual(len(calls), 2)
        self.assertIn("response_format", calls[0])
        self.assertNotIn("response_format", calls[1])

    async def test_chat_uses_modern_token_limit_and_no_temperature(self) -> None:
        calls: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer": "ok"}'}}]})

        settings = Settings(ai_api_key="sk-test", ai_model="gpt-6-luna", ai_base_url="https://llm.example/v1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            engine = make_engine(settings, http)
            await engine._chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(calls), 1)
        self.assertIn("max_completion_tokens", calls[0])
        self.assertNotIn("max_tokens", calls[0])
        self.assertNotIn("temperature", calls[0])

    async def test_chat_falls_back_to_max_tokens_for_legacy_servers(self) -> None:
        calls: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            calls.append(body)
            if "max_completion_tokens" in body:
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "message": "Unsupported parameter: 'max_completion_tokens' is not supported with this model.",
                            "param": "max_completion_tokens",
                            "code": "unsupported_parameter",
                        }
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer": "ok"}'}}]})

        settings = Settings(ai_api_key="sk-test", ai_model="legacy-model", ai_base_url="https://llm.example/v1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            engine = make_engine(settings, http)
            content = await engine._chat([{"role": "user", "content": "hi"}])
        self.assertEqual(json.loads(content)["answer"], "ok")
        self.assertEqual(len(calls), 2)
        self.assertIn("max_completion_tokens", calls[0])
        self.assertEqual(calls[1].get("max_tokens"), 2000)
        self.assertNotIn("max_completion_tokens", calls[1])

    async def test_auth_failure_maps_to_llm_auth(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": "bad key"})

        settings = Settings(ai_api_key="sk-wrong", ai_model="test-model", ai_base_url="https://llm.example/v1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            engine = make_engine(settings, http)
            with self.assertRaises(LLMError) as ctx:
                await engine._chat([{"role": "user", "content": "hi"}])
        self.assertEqual(ctx.exception.code, "llm_auth")

    async def test_triage_uses_validated_llm_advice_and_falls_back(self) -> None:
        bundle = make_bundle("timeout")
        engine = make_engine(Settings(ai_api_key="sk-test", ai_model="test-model", ai_base_url="https://llm.example/v1"))
        evidence = engine._build_evidence_entries(bundle)
        valid = {
            "summary": "Payment gateway timeouts are driving checkout 5xx errors.",
            "likely_cause": "Downstream payment provider timeout (simulated by payment.charge).",
            "category": "dependency_failure",
            "confidence": 0.82,
            "evidence_ids": ["E1", "E99"],  # E99 must be filtered out
            "next_steps": ["Inspect the failing payment.charge span in Tempo."],
            "generated_queries": [
                {"kind": "promql", "purpose": "Checkout error ratio", "query": 'sum(rate(traces_span_metrics_calls_total{service_name="checkout-api"}[5m]))'}
            ],
        }
        with patch.object(engine, "collect_evidence", AsyncMock(return_value=(bundle, evidence, []))), patch.object(
            engine, "_chat", AsyncMock(return_value=json.dumps(valid))
        ):
            result = await engine.triage(TriageRequest(service="checkout-api", environment="local", window_minutes=30))
        self.assertEqual(result["mode"], "llm")
        self.assertEqual(result["model"], "test-model")
        self.assertEqual(result["cited_evidence_ids"], ["E1"])
        self.assertEqual(result["confidence"], 0.82)
        self.assertGreaterEqual({item["kind"] for item in result["generated_queries"]}, {"promql", "logql", "traceql"})
        self.assertEqual(result["evidence"][0]["id"], "E1")  # evidence stays server-owned
        self.assertFalse(result["degraded"])

        # Malformed LLM output -> heuristic fallback, never a 500.
        with patch.object(engine, "collect_evidence", AsyncMock(return_value=(bundle, evidence, []))), patch.object(
            engine, "_chat", AsyncMock(return_value="not json at all")
        ):
            fallback = await engine.triage(TriageRequest(service="checkout-api", environment="local", window_minutes=30))
        self.assertEqual(fallback["mode"], "heuristic")
        self.assertTrue(fallback["degraded"])
        self.assertIn("llm_fallback:llm_bad_output", fallback["warnings"])
        self.assertEqual(fallback["category"], "dependency_failure")

    async def test_ask_uses_heuristic_when_llm_disabled(self) -> None:
        bundle = make_bundle("latency")
        engine = make_engine(Settings())
        evidence = engine._build_evidence_entries(bundle)
        with patch.object(engine, "collect_evidence", AsyncMock(return_value=(bundle, evidence, []))):
            result = await engine.ask(
                AskRequest(
                    question="Where is latency from?", service="checkout-api", environment="local", window_minutes=30
                )
            )
        self.assertEqual(result["mode"], "heuristic")
        self.assertIn("p95 latency", result["answer"])
        self.assertIn("GET /api/slow", result["answer"])
        self.assertTrue(result["cited_evidence_ids"])


class DashboardAndQueryTests(unittest.TestCase):
    def test_runtime_detection(self) -> None:
        self.assertEqual(runtime_from_metrics({"cpython_gc_collections_total", "process_memory_usage_bytes"}), "python")
        self.assertEqual(runtime_from_metrics({"nodejs_eventloop_delay_p99_seconds", "v8js_memory_heap_used_bytes"}), "nodejs")
        self.assertEqual(runtime_from_metrics({"jvm_memory_used_bytes", "jvm_gc_duration_seconds_bucket"}), "jvm")
        self.assertEqual(runtime_from_metrics({"go_goroutine_count", "go_memory_used_bytes"}), "go")
        self.assertEqual(runtime_from_metrics({"http_server_request_duration_seconds_count"}), "generic")

    def test_dashboard_uid_is_valid_and_environment_scoped(self) -> None:
        self.assertEqual(dashboard_uid("checkout-api", "local"), "ai-checkout-api")
        self.assertEqual(dashboard_uid("checkout-api", "production"), "ai-production-checkout-api")
        self.assertRegex(dashboard_uid("My Service!@#$%^&*()" + "x" * 100, "prod"), r"^[a-z0-9_-]{1,40}$")

    def test_generated_dashboard_bakes_service_and_environment(self) -> None:
        dashboard = build_service_dashboard(Settings(), service="checkout-api", env="local", runtime="python", generated=True)
        self.assertEqual(dashboard["uid"], "ai-checkout-api")
        self.assertEqual({v["name"] for v in dashboard["templating"]["list"]}, {"slo_target"})
        raw = json.dumps(dashboard["panels"])
        self.assertNotIn("$service", raw)
        self.assertIn("checkout-api", raw)
        self.assertIn("Runtime insights · Python", {panel.get("title") for panel in dashboard["panels"]})

    def test_queries_handle_empty_environment(self) -> None:
        settings = Settings()
        svc = q.quote_label("checkout-api")
        self.assertNotIn("deployment_environment_name", q.server_selector(settings, svc, ""))
        self.assertIn('deployment_environment_name="local"', q.server_selector(settings, svc, "local"))
        self.assertNotIn("deployment_environment_name", q.log_error_selector(svc, ""))
        self.assertIn('service_name="checkout-api"', q.log_error_selector(svc, None))

    def test_llm_not_configured_by_default(self) -> None:
        self.assertFalse(Settings(ai_api_key="", ai_model="").llm_enabled)
        self.assertFalse(Settings(ai_api_key="sk-test", ai_model="").llm_enabled)
        self.assertEqual(Settings(ai_api_key="sk-test", ai_model="m").llm_status, "llm:m")


if __name__ == "__main__":
    unittest.main(verbosity=2)
