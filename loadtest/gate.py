"""Load test that fails the build when the gateway misses its targets.

Requests are sent at a fixed rate whether or not earlier ones have finished, and latency is
measured from when each request was due. A slow server therefore can't hide its slowness by
slowing the test down (coordinated omission).
"""

import argparse
import asyncio
import json
import math
import os
import sys
import time
from collections import Counter
from pathlib import Path

import httpx


def percentile(values: list[float], percent: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def summarize(samples: list[tuple[float, str]]) -> dict:
    latencies = [latency for latency, _ in samples]
    outcomes = Counter(outcome for _, outcome in samples)
    return {
        "requests": len(samples),
        "error_rate": 1 - outcomes["200"] / len(samples),
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "p99_ms": percentile(latencies, 99),
        "outcomes": dict(outcomes),
    }


def breaches(summary: dict, max_p95_ms: float, max_error_rate: float) -> list[str]:
    found = []
    if summary["p95_ms"] > max_p95_ms:
        found.append(f"p95 {summary['p95_ms']:.0f} ms is over {max_p95_ms:.0f} ms")
    if summary["error_rate"] > max_error_rate:
        found.append(f"error rate {summary['error_rate']:.2%} is over {max_error_rate:.2%}")
    return found


async def run(url: str, key: str, model: str, rate: float, duration: float) -> list:
    payload = {"model": model, "messages": [{"role": "user", "content": "Say hello to the lab"}]}
    limits = httpx.Limits(max_connections=None, max_keepalive_connections=None)
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(headers=headers, limits=limits, timeout=30) as client:
        start = time.perf_counter()

        async def send(due: float) -> tuple[float, str]:
            await asyncio.sleep(max(0, due - time.perf_counter()))
            try:
                response = await client.post(f"{url}/v1/chat/completions", json=payload)
                outcome = str(response.status_code)
            except httpx.HTTPError as error:
                outcome = type(error).__name__
            return (time.perf_counter() - due) * 1000, outcome

        count = max(1, round(rate * duration))
        return await asyncio.gather(*(send(start + i / rate) for i in range(count)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8080")
    parser.add_argument("--model", default="chat")
    parser.add_argument("--rate", type=float, default=50, help="requests per second")
    parser.add_argument("--duration", type=float, default=20, help="seconds")
    parser.add_argument("--max-p95-ms", type=float, default=400)
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    parser.add_argument("--output", type=Path, help="write the results as JSON")
    args = parser.parse_args()
    if args.rate <= 0 or args.duration <= 0:
        parser.error("--rate and --duration must be positive")
    key = os.environ.get("GATEWAY_KEY")
    if not key:
        parser.error("set GATEWAY_KEY to a client key")

    summary = summarize(asyncio.run(run(args.url, key, args.model, args.rate, args.duration)))
    failed = breaches(summary, args.max_p95_ms, args.max_error_rate)
    report = json.dumps({**summary, "breaches": failed}, indent=2)
    print(report)
    if args.output:
        args.output.write_text(report + "\n")
    print("GATE FAILED: " + "; ".join(failed) if failed else "GATE PASSED", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
