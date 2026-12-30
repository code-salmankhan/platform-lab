"""A fake OpenAI-compatible model with configurable latency and failures.

Run with: uvicorn mockllm.app:from_env --factory
"""

import asyncio
import os
import random
import time
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException


def create_app(latency_ms: float = 50, error_rate: float = 0) -> FastAPI:
    if latency_ms < 0 or not 0 <= error_rate <= 1:
        raise ValueError("latency must be >= 0 and error rate must be between 0 and 1")
    app = FastAPI(title="mock LLM")

    @app.post("/v1/chat/completions")
    async def chat(payload: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(latency_ms / 1000 * random.uniform(0.8, 1.2))  # noqa: S311
        if random.random() < error_rate:  # noqa: S311
            raise HTTPException(503, "simulated outage")
        prompt = " ".join(str(m.get("content", "")) for m in payload.get("messages", []))
        reply = f"mock reply from {payload.get('model')}"
        # Word counts stand in for tokens: repeatable, but not a real tokenizer.
        used = {"prompt_tokens": len(prompt.split()), "completion_tokens": len(reply.split())}
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": payload.get("model"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": reply},
                    "finish_reason": "stop",
                }
            ],
            "usage": {**used, "total_tokens": sum(used.values())},
        }

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def from_env() -> FastAPI:
    return create_app(
        float(os.environ.get("MOCK_LATENCY_MS", "50")),
        float(os.environ.get("MOCK_ERROR_RATE", "0")),
    )
