"""checkout-api: an OTel-native demo service for the observability starter.

Signals are exported over OTLP/HTTP by ``opentelemetry-instrument``:
  * traces  - FastAPI server spans + httpx client spans + payment spans
  * metrics - auto HTTP metrics + custom checkout orders/payment metrics
  * logs    - stdlib logging with trace_id/span_id attached automatically

Everything is configured through standard OTEL_* environment variables, so the
same container works against any OTLP endpoint (collector, vendor, or local).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from opentelemetry import metrics, trace
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field

SERVICE_NAME = os.getenv("OTEL_SERVICE_NAME", "checkout-api")
SERVICE_VERSION = os.getenv("SERVICE_VERSION", "1.0.0")
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory-api:3000").rstrip("/")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

BASELINE_PAYMENT_ERROR_RATE = float(os.getenv("PAYMENT_ERROR_RATE", "0.005"))
BASELINE_PAYMENT_DELAY_MS = float(os.getenv("PAYMENT_DELAY_MS", "0"))
BASELINE_INVENTORY_ERROR_RATE = float(os.getenv("INVENTORY_ERROR_RATE", "0"))
BASELINE_INVENTORY_DELAY_MS = float(os.getenv("INVENTORY_DELAY_MS", "0"))

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("checkout")
# httpx logs every request at INFO; keep application logs focused on business events.
logging.getLogger("httpx").setLevel(logging.WARNING)

tracer = trace.get_tracer("checkout_api")
meter = metrics.get_meter("checkout_api")
orders_counter = meter.create_counter(
    "checkout.orders",
    unit="{order}",
    description="Orders processed, split by result and failing stage",
)
payments_histogram = meter.create_histogram(
    "checkout.payment.duration",
    unit="s",
    description="Payment processing latency (simulated)",
)


@dataclass
class FaultState:
    payment_error_rate: float
    payment_delay_ms: float
    inventory_error_rate: float
    inventory_delay_ms: float
    expires_at: float | None = None


BASELINE = FaultState(
    payment_error_rate=BASELINE_PAYMENT_ERROR_RATE,
    payment_delay_ms=BASELINE_PAYMENT_DELAY_MS,
    inventory_error_rate=BASELINE_INVENTORY_ERROR_RATE,
    inventory_delay_ms=BASELINE_INVENTORY_DELAY_MS,
)
_fault = FaultState(**{**asdict(BASELINE), "expires_at": None})


def effective_fault() -> FaultState:
    """Return the active fault profile, expiring back to baseline automatically."""
    global _fault
    if _fault.expires_at is not None and time.time() >= _fault.expires_at:
        _fault = FaultState(**{**asdict(BASELINE), "expires_at": None})
    return _fault


class DownstreamError(RuntimeError):
    """Raised when inventory-api cannot serve a request."""


class PaymentError(RuntimeError):
    """Raised when the simulated payment provider rejects a charge."""


class FaultUpdate(BaseModel):
    payment_error_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    payment_delay_ms: float | None = Field(default=None, ge=0.0, le=10_000.0)
    inventory_error_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    inventory_delay_ms: float | None = Field(default=None, ge=0.0, le=10_000.0)
    duration_seconds: int = Field(default=120, ge=5, le=3600)
    reset: bool = False


class CheckoutRequest(BaseModel):
    product_id: int | None = None


PRODUCTS = [
    {"id": 1, "name": "AWS Hoodie", "price": 1499},
    {"id": 2, "name": "Kubernetes Mug", "price": 499},
    {"id": 3, "name": "Grafana Sticker Pack", "price": 199},
    {"id": 4, "name": "Observability Notebook", "price": 349},
]


def _client_or_503() -> httpx.AsyncClient:
    client = getattr(app.state, "client", None)
    if client is None or client.is_closed:
        raise HTTPException(status_code=503, detail="inventory client not ready")
    return client


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.client = httpx.AsyncClient(
        base_url=INVENTORY_URL,
        timeout=httpx.Timeout(3.0, connect=1.0),
        headers={"user-agent": "checkout-api/1.0"},
    )
    log.info("checkout-api starting inventory_url=%s baseline_payment_failure=%.3f", INVENTORY_URL, BASELINE.payment_error_rate)
    try:
        yield
    finally:
        await app.state.client.aclose()
        log.info("checkout-api stopped")


app = FastAPI(title="checkout-api", version=SERVICE_VERSION, lifespan=lifespan)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Mark 5xx responses as span errors so RED metrics and traces agree."""
    if exc.status_code >= 500:
        span = trace.get_current_span()
        span.set_attribute("error.type", str(exc.detail))
        span.set_status(Status(StatusCode.ERROR, str(exc.detail)))
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


async def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    if ADMIN_TOKEN and x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="invalid admin token")


async def _call_inventory(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    fault = effective_fault()
    if fault.inventory_delay_ms > 0:
        await asyncio.sleep(fault.inventory_delay_ms / 1000.0)
    if fault.inventory_error_rate > 0 and random.random() < fault.inventory_error_rate:
        raise DownstreamError("inventory reservation failed: simulated inventory error")

    client = _client_or_503()
    try:
        response = await client.request(method, path, json=payload)
    except httpx.HTTPError as exc:
        raise DownstreamError(f"inventory-api unreachable ({type(exc).__name__})") from exc
    if response.status_code >= 500:
        raise DownstreamError(f"inventory-api returned HTTP {response.status_code}")
    try:
        body = response.json()
    except (ValueError, json.JSONDecodeError):
        body = {"raw": response.text[:200]}
    return body if isinstance(body, dict) else {"data": body}


@app.get("/")
async def root() -> dict[str, Any]:
    return {
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "endpoints": ["/health", "/api/products", "/api/checkout", "/api/slow"],
    }


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}


@app.get("/api/products")
async def products() -> JSONResponse:
    try:
        inventory = await _call_inventory("GET", "/api/inventory")
    except DownstreamError as exc:
        log.error("product listing failed: %s", exc)
        raise HTTPException(status_code=502, detail="inventory unavailable") from exc
    return JSONResponse({"products": PRODUCTS, "inventory": inventory})


@app.post("/api/checkout")
async def checkout(body: CheckoutRequest | None = None) -> dict[str, Any]:
    order_id = f"ord-{uuid.uuid4().hex[:10]}"
    product = next(
        (p for p in PRODUCTS if body and p["id"] == body.product_id),
        random.choice(PRODUCTS),
    )
    amount = product["price"]

    with tracer.start_as_current_span("checkout.validate") as span:
        span.set_attribute("order.id", order_id)
        span.set_attribute("product.id", product["id"])
        await asyncio.sleep(random.uniform(0.005, 0.02))

    try:
        await _call_inventory(
            "POST",
            "/api/reserve",
            {"order_id": order_id, "product_id": product["id"], "quantity": 1},
        )
    except DownstreamError as exc:
        orders_counter.add(1, {"result": "failed", "failure.stage": "inventory"})
        log.error("inventory reservation failed: %s order_id=%s product_id=%s", exc, order_id, product["id"])
        raise HTTPException(status_code=502, detail="inventory unavailable") from exc

    fault = effective_fault()
    should_fail = fault.payment_error_rate > 0 and random.random() < fault.payment_error_rate
    delay_ms = fault.payment_delay_ms if fault.payment_delay_ms > 0 else random.uniform(40, 160)
    started = time.perf_counter()

    with tracer.start_as_current_span("payment.charge") as span:
        span.set_attribute("order.id", order_id)
        span.set_attribute("payment.amount", amount)
        span.set_attribute("payment.currency", "INR")
        span.set_attribute("payment.provider", "mockpay")
        await asyncio.sleep(delay_ms / 1000.0)

        if should_fail:
            error = PaymentError("payment gateway timeout")
            span.set_attribute("error.type", "payment_gateway_timeout")
            span.set_attribute("payment.result", "failed")
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, str(error)))
            payments_histogram.record(time.perf_counter() - started, {"result": "failed"})
            orders_counter.add(1, {"result": "failed", "failure.stage": "payment"})
            log.error(
                "payment failed: gateway timeout order_id=%s amount=%s provider=mockpay",
                order_id,
                amount,
            )
            raise HTTPException(status_code=502, detail="payment failed") from error

        payments_histogram.record(time.perf_counter() - started, {"result": "success"})
        span.set_attribute("payment.result", "success")

    orders_counter.add(1, {"result": "success", "failure.stage": "none"})
    log.info("order confirmed order_id=%s product_id=%s amount=%s", order_id, product["id"], amount)
    return {"status": "ok", "order_id": order_id, "product": product["name"], "amount": amount}


@app.get("/api/slow")
async def slow() -> dict[str, Any]:
    delay = random.uniform(0.55, 1.15)
    with tracer.start_as_current_span("report.generate") as span:
        span.set_attribute("report.type", "order_summary")
        await asyncio.sleep(delay)
    log.warning("slow report generated duration_ms=%.0f", delay * 1000)
    return {"status": "done", "duration_ms": round(delay * 1000)}


@app.get("/admin/fault", dependencies=[Depends(require_admin)])
async def get_fault() -> dict[str, Any]:
    fault = effective_fault()
    data = asdict(fault)
    data["remaining_seconds"] = max(0, round(fault.expires_at - time.time())) if fault.expires_at else None
    return data


@app.post("/admin/fault", dependencies=[Depends(require_admin)])
async def set_fault(update: FaultUpdate) -> dict[str, Any]:
    """Inject a time-boxed fault for demos, load tests, and smoke tests."""
    global _fault
    if update.reset:
        _fault = FaultState(**{**asdict(BASELINE), "expires_at": None})
        log.info("fault profile reset to baseline")
        return asdict(_fault)

    merged = asdict(BASELINE)
    merged.pop("expires_at", None)
    for key in ("payment_error_rate", "payment_delay_ms", "inventory_error_rate", "inventory_delay_ms"):
        value = getattr(update, key)
        if value is not None:
            merged[key] = value
    _fault = FaultState(**merged, expires_at=time.time() + update.duration_seconds)
    log.warning("fault profile injected duration_seconds=%s profile=%s", update.duration_seconds, json.dumps(merged))
    data = asdict(_fault)
    data["remaining_seconds"] = update.duration_seconds
    return data


@app.post("/admin/fault/reset", dependencies=[Depends(require_admin)])
async def reset_fault() -> dict[str, Any]:
    global _fault
    _fault = FaultState(**{**asdict(BASELINE), "expires_at": None})
    log.info("fault profile reset to baseline")
    return asdict(_fault)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
