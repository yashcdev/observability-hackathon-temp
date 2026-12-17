"""Small async clients for Prometheus, Loki, Tempo, and Grafana APIs."""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger("aiops.clients")


class BackendError(RuntimeError):
    """A telemetry backend was unreachable or returned an unexpected payload."""


@dataclass
class LogEntry:
    timestamp_ns: int
    line: str
    labels: dict[str, str]
    metadata: dict[str, str]


class PrometheusClient:
    def __init__(self, http: httpx.AsyncClient, settings: Settings):
        self.http = http
        self.base = settings.prometheus_url

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = await self.http.get(f"{self.base}{path}", params=params, timeout=10.0)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BackendError(f"Prometheus {path} failed: {exc}") from exc
        if payload.get("status") != "success":
            raise BackendError(f"Prometheus query error: {payload.get('error', payload)}")
        return payload["data"]

    async def query(self, expr: str) -> list[dict[str, Any]]:
        data = await self._get("/api/v1/query", {"query": expr})
        if data.get("resultType") != "vector":
            return []
        return data.get("result", [])

    async def scalar(self, expr: str) -> float | None:
        """Evaluate a PromQL expression expected to produce at most one sample."""
        try:
            data = await self._get("/api/v1/query", {"query": expr})
        except BackendError:
            return None
        if data.get("resultType") == "scalar":
            try:
                return float(data["result"][1])
            except (TypeError, ValueError, IndexError):
                return None
        result = data.get("result", [])
        if not result:
            return None
        try:
            value = float(result[0]["value"][1])
        except (KeyError, TypeError, ValueError, IndexError):
            return None
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return value

    async def label_values(self, label: str) -> list[str]:
        data = await self._get(f"/api/v1/label/{label}/values")
        return [str(v) for v in data if str(v).strip()]

    async def series(self, match: str, minutes: int = 15) -> list[dict[str, str]]:
        end = time.time()
        data = await self._get(
            "/api/v1/series",
            {"match[]": match, "start": f"{end - minutes * 60:.0f}", "end": f"{end:.0f}"},
        )
        return data if isinstance(data, list) else []

    async def ready(self) -> bool:
        try:
            response = await self.http.get(f"{self.base}/-/ready", timeout=3.0)
            return response.status_code == 200
        except httpx.HTTPError:
            return False


class LokiClient:
    def __init__(self, http: httpx.AsyncClient, settings: Settings):
        self.http = http
        self.base = settings.loki_url

    async def query_range(
        self, query: str, minutes: int = 30, limit: int = 50, direction: str = "backward"
    ) -> list[LogEntry]:
        end_ns = time.time_ns()
        start_ns = end_ns - minutes * 60 * 1_000_000_000
        try:
            response = await self.http.get(
                f"{self.base}/loki/api/v1/query_range",
                params={
                    "query": query,
                    "start": str(start_ns),
                    "end": str(end_ns),
                    "limit": str(min(limit, 500)),
                    "direction": direction,
                },
                timeout=10.0,
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BackendError(f"Loki query failed: {exc}") from exc
        if payload.get("status") != "success":
            raise BackendError(f"Loki query error: {payload}")
        entries: list[LogEntry] = []
        for stream in payload.get("data", {}).get("result", []):
            labels = {str(k): str(v) for k, v in (stream.get("stream") or {}).items()}
            for raw in stream.get("values") or []:
                if not isinstance(raw, list) or len(raw) < 2:
                    continue
                try:
                    ts = int(raw[0])
                except (TypeError, ValueError):
                    ts = 0
                metadata = raw[2] if len(raw) > 2 and isinstance(raw[2], dict) else {}
                entries.append(
                    LogEntry(
                        timestamp_ns=ts,
                        line=str(raw[1]),
                        labels=labels,
                        metadata={str(k): str(v) for k, v in metadata.items()},
                    )
                )
        entries.sort(key=lambda e: e.timestamp_ns, reverse=True)
        return entries[:limit]

    async def label_values(self, label: str = "service_name") -> list[str]:
        try:
            response = await self.http.get(f"{self.base}/loki/api/v1/label/{label}/values", timeout=8.0)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BackendError(f"Loki label values failed: {exc}") from exc
        if payload.get("status") != "success":
            raise BackendError(f"Loki label values error: {payload}")
        return [str(value) for value in payload.get("data", []) if str(value).strip()]

    async def ready(self) -> bool:
        try:
            response = await self.http.get(f"{self.base}/ready", timeout=3.0)
            return response.status_code == 200
        except httpx.HTTPError:
            return False


class TempoClient:
    def __init__(self, http: httpx.AsyncClient, settings: Settings):
        self.http = http
        self.base = settings.tempo_url

    async def search(self, traceql: str, minutes: int = 30, limit: int = 5) -> list[dict[str, Any]]:
        end = int(time.time())
        start = end - minutes * 60
        try:
            response = await self.http.get(
                f"{self.base}/api/search",
                params={"q": traceql, "start": str(start), "end": str(end), "limit": str(limit)},
                timeout=10.0,
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BackendError(f"Tempo search failed: {exc}") from exc
        traces = payload.get("traces") if isinstance(payload, dict) else None
        if traces is None:
            traces = payload if isinstance(payload, list) else []
        summaries: list[dict[str, Any]] = []
        for item in traces[:limit]:
            if not isinstance(item, dict):
                continue
            summaries.append(
                {
                    "trace_id": item.get("traceID") or item.get("traceId") or "",
                    "root_service": item.get("rootServiceName") or "",
                    "root_trace_name": item.get("rootTraceName") or "",
                    "start_time_unix_nano": item.get("startTimeUnixNano") or "",
                    "duration_ms": item.get("durationMs"),
                }
            )
        return summaries

    async def ready(self) -> bool:
        try:
            response = await self.http.get(f"{self.base}/ready", timeout=3.0)
            return response.status_code == 200
        except httpx.HTTPError:
            return False


class GrafanaClient:
    def __init__(self, http: httpx.AsyncClient, settings: Settings):
        self.http = http
        self.base = settings.grafana_url
        self.folder_uid = settings.grafana_folder_uid
        self.folder_title = settings.grafana_folder_title
        self._folder_ready = False
        self._lock = asyncio.Lock()
        if settings.grafana_token:
            self.headers = {"Authorization": f"Bearer {settings.grafana_token}"}
        else:
            raw = f"{settings.grafana_user}:{settings.grafana_password}".encode()
            self.headers = {"Authorization": "Basic " + base64.b64encode(raw).decode()}

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {**self.headers, **kwargs.pop("headers", {})}
        return await self.http.request(method, f"{self.base}{path}", headers=headers, timeout=15.0, **kwargs)

    async def ensure_folder(self) -> str:
        async with self._lock:
            if self._folder_ready:
                return self.folder_uid
            response = await self._request("GET", f"/api/folders/{self.folder_uid}")
            if response.status_code == 404:
                created = await self._request(
                    "POST",
                    "/api/folders",
                    json={"uid": self.folder_uid, "title": self.folder_title},
                )
                if created.status_code not in (200, 201, 409):
                    raise BackendError(f"Grafana folder create failed ({created.status_code}): {created.text[:200]}")
            elif response.status_code not in (200, 401, 403):
                raise BackendError(f"Grafana folder lookup failed ({response.status_code}): {response.text[:200]}")
            elif response.status_code in (401, 403):
                raise BackendError(f"Grafana authentication failed ({response.status_code})")
            self._folder_ready = True
            return self.folder_uid

    async def upsert_dashboard(self, dashboard: dict[str, Any]) -> dict[str, Any]:
        folder_uid = await self.ensure_folder()
        response = await self._request(
            "POST",
            "/api/dashboards/db",
            json={
                "dashboard": dashboard,
                "folderUid": folder_uid,
                "overwrite": True,
                "message": "Managed by AIOps sidecar (auto-generated)",
            },
        )
        if response.status_code not in (200, 201):
            raise BackendError(f"Grafana dashboard upsert failed ({response.status_code}): {response.text[:300]}")
        return response.json()

    async def create_annotation(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        try:
            response = await self._request("POST", "/api/annotations", json=payload)
            if response.status_code not in (200, 201):
                log.warning("Grafana annotation failed (%s): %s", response.status_code, response.text[:200])
                return None
            return response.json()
        except httpx.HTTPError as exc:
            log.warning("Grafana annotation request failed: %s", exc)
            return None

    async def dashboard_exists(self, uid: str) -> bool:
        try:
            response = await self._request("GET", f"/api/dashboards/uid/{uid}")
            return response.status_code == 200
        except httpx.HTTPError:
            return False

    async def delete_dashboard(self, uid: str) -> bool:
        """Delete an AI-generated dashboard (only called for stale AIOps entries)."""
        try:
            response = await self._request("DELETE", f"/api/dashboards/uid/{uid}")
            return response.status_code in (200, 404)
        except httpx.HTTPError as exc:
            log.warning("Grafana dashboard delete failed for %s: %s", uid, exc)
            return False

    async def list_folder_dashboards(self) -> list[dict[str, Any]]:
        """List dashboards in the AI Generated folder (used to prune stale ones)."""
        try:
            response = await self._request(
                "GET",
                "/api/search",
                params={"type": "dash-db", "folderUIDs": self.folder_uid, "limit": 500},
            )
            if response.status_code != 200:
                return []
            data = response.json()
            return data if isinstance(data, list) else []
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Grafana folder listing failed: %s", exc)
            return []

    async def health(self) -> bool:
        try:
            response = await self.http.get(f"{self.base}/api/health", timeout=3.0)
            return response.status_code == 200
        except httpx.HTTPError:
            return False
