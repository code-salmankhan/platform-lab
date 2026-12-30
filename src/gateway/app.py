"""HTTP API. Run with: uvicorn gateway.app:from_env --factory"""

import hmac
import math
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from .config import Config, Target, load_config, parse_client_keys
from .limiter import RateLimiter
from .metrics import Metrics
from .upstream import Upstream, UpstreamUnavailable


class ChatRequest(BaseModel):
    """Only the fields the gateway acts on; everything else passes through untouched."""

    model_config = ConfigDict(extra="allow")

    model: str
    messages: list[dict[str, Any]] = Field(min_length=1)
    stream: bool = False


def usage_tokens(body: Any) -> tuple[int, int]:
    usage = body.get("usage") if isinstance(body, dict) else None
    if not isinstance(usage, dict):
        return 0, 0
    counts = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    prompt, completion = (n if isinstance(n, int) and n > 0 else 0 for n in counts)
    return prompt, completion


def create_app(
    config: Config,
    client_keys: dict[str, str],
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    metrics = Metrics()
    limiter = RateLimiter(config.requests_per_minute)
    http = httpx.AsyncClient(
        timeout=config.attempt_timeout_s,
        limits=httpx.Limits(max_connections=500, max_keepalive_connections=100),
        transport=transport,
    )
    upstream = Upstream(config, metrics, http)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with http:
            yield

    app = FastAPI(title="platform-lab LLM gateway", lifespan=lifespan)

    def authenticate(authorization: Annotated[str, Header()] = "") -> str:
        scheme, _, presented = authorization.partition(" ")
        if scheme.lower() == "bearer":
            for name, key in client_keys.items():
                if hmac.compare_digest(presented.encode(), key.encode()):
                    return name
        raise HTTPException(401, "invalid API key", {"WWW-Authenticate": "Bearer"})

    def record_usage(route: str, target: Target, client: str, body: Any) -> float:
        prompt, completion = usage_tokens(body)
        cost = target.cost_usd(prompt, completion)
        metrics.tokens.labels(route, target.name, client, "input").inc(prompt)
        metrics.tokens.labels(route, target.name, client, "output").inc(completion)
        metrics.cost.labels(route, target.name, client).inc(cost)
        return cost

    @app.post("/v1/chat/completions")
    async def chat(request: ChatRequest, client: Annotated[str, Depends(authenticate)]) -> Response:
        route = request.model
        if route not in config.routes:
            raise HTTPException(404, "unknown model")
        if request.stream:
            raise HTTPException(400, "streaming is not supported yet")
        if wait := limiter.acquire(client):
            metrics.requests.labels(route, client, "429").inc()
            raise HTTPException(429, "rate limit exceeded", {"Retry-After": str(math.ceil(wait))})

        started = time.perf_counter()
        try:
            result = await upstream.complete(route, request.model_dump(exclude_unset=True))
        except UpstreamUnavailable as error:
            metrics.requests.labels(route, client, "502").inc()
            raise HTTPException(502, f"no model available: {error}") from error
        finally:
            metrics.latency.labels(route).observe(time.perf_counter() - started)

        metrics.requests.labels(route, client, str(result.status)).inc()
        cost = record_usage(route, result.target, client, result.body)
        return JSONResponse(
            result.body,
            result.status,
            {"X-Gateway-Target": result.target.name, "X-Gateway-Cost-Usd": f"{cost:.8f}"},
        )

    @app.get("/v1/models", dependencies=[Depends(authenticate)])
    def models() -> dict[str, Any]:
        data = [{"id": r, "object": "model", "owned_by": "platform-lab"} for r in config.routes]
        return {"object": "list", "data": data}

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics")
    def prometheus() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    return app


def from_env() -> FastAPI:
    return create_app(
        load_config(os.environ.get("GATEWAY_CONFIG", "config/local.yaml")),
        parse_client_keys(os.environ.get("GATEWAY_API_KEYS", "")),
    )
