"""Calls upstream models, with retries inside a target and fallback across targets."""

import asyncio
import random
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Config, Target
from .metrics import Metrics

RETRYABLE = {408, 409, 429, 500, 502, 503, 504, 529}
# The target itself is misconfigured: retrying won't help, but another target might.
SKIP_TARGET = {401, 403, 404}


class UpstreamUnavailable(Exception):
    """Every target failed, or the total time budget ran out."""


@dataclass
class Result:
    target: Target
    status: int
    body: Any


class Upstream:
    def __init__(self, config: Config, metrics: Metrics, client: httpx.AsyncClient) -> None:
        self._config = config
        self._metrics = metrics
        self._client = client

    async def complete(self, route: str, payload: dict[str, Any]) -> Result:
        try:
            async with asyncio.timeout(self._config.total_timeout_s):
                for target in self._config.routes[route]:
                    if result := await self._try_target(route, target, payload):
                        return result
        except TimeoutError as error:
            raise UpstreamUnavailable("total time budget exhausted") from error
        raise UpstreamUnavailable("all targets failed")

    async def _try_target(
        self, route: str, target: Target, payload: dict[str, Any]
    ) -> Result | None:
        for attempt in range(self._config.attempts_per_target):
            response, outcome = await self._send(target, payload)
            body = None
            if response is not None and response.status_code not in RETRYABLE | SKIP_TARGET:
                try:
                    body = response.json()
                except ValueError:
                    outcome = "invalid_body"
            self._metrics.attempts.labels(route, target.name, outcome).inc()

            if body is not None:
                return Result(target, response.status_code, body)
            if response is not None and response.status_code in SKIP_TARGET:
                return None
            if attempt + 1 < self._config.attempts_per_target:
                await asyncio.sleep(self._delay(attempt, response))
        return None

    async def _send(
        self, target: Target, payload: dict[str, Any]
    ) -> tuple[httpx.Response | None, str]:
        try:
            response = await self._client.post(
                f"{target.base_url.rstrip('/')}/chat/completions",
                json={**payload, "model": target.model},
                headers=target.headers(),
            )
        except httpx.TimeoutException:
            return None, "timeout"
        except httpx.TransportError:
            return None, "connection_error"
        return response, "success" if response.is_success else f"http_{response.status_code}"

    def _delay(self, attempt: int, response: httpx.Response | None) -> float:
        """Honour Retry-After up to the cap; otherwise exponential backoff with full jitter."""
        ceiling = self._config.backoff_max_s
        if response is not None:
            try:
                return min(ceiling, max(0.0, float(response.headers["retry-after"])))
            except (KeyError, ValueError):
                pass
        backoff = min(ceiling, self._config.backoff_base_s * 2**attempt)
        return random.uniform(0, backoff)  # noqa: S311 - jitter, not cryptography
