import json

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.config import Config, load_config, parse_client_keys

AUTH = {"Authorization": "Bearer secret-a"}
CHAT = {"model": "chat", "messages": [{"role": "user", "content": "hi"}]}
OK = {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}


def gateway(handler, **overrides):
    """A gateway whose upstreams are `handler(host, request)`; also returns the hosts called."""
    calls = []

    async def handle(request):
        calls.append(request.url.host)
        return handler(request.url.host, request)

    targets = [
        {"name": n, "base_url": f"http://{n}/v1", "model": f"{n}-model", "input_usd_per_mtok": 2}
        for n in ("primary", "fallback")
    ]
    config = Config.model_validate({"routes": {"chat": targets}, "backoff_base_s": 0, **overrides})
    keys = {"team-a": "secret-a", "team-b": "secret-b"}
    return TestClient(create_app(config, keys, httpx.MockTransport(handle))), calls


def test_success_rewrites_model_and_passes_extra_fields():
    seen = {}

    def handler(host, request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=OK)

    client, calls = gateway(handler)
    response = client.post("/v1/chat/completions", json={**CHAT, "temperature": 0.3}, headers=AUTH)
    assert response.status_code == 200
    assert response.headers["x-gateway-target"] == "primary"
    assert float(response.headers["x-gateway-cost-usd"]) == pytest.approx(0.002)
    assert seen == {**CHAT, "model": "primary-model", "temperature": 0.3}
    assert calls == ["primary"]


@pytest.mark.parametrize("header", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "x"}])
def test_rejects_bad_keys(header):
    client, calls = gateway(lambda *_: httpx.Response(200, json=OK))
    assert client.post("/v1/chat/completions", json=CHAT, headers=header).status_code == 401
    assert calls == []


def test_retries_then_succeeds_on_same_target():
    replies = iter([httpx.Response(503), httpx.Response(200, json=OK)])
    client, calls = gateway(lambda *_: next(replies))
    assert client.post("/v1/chat/completions", json=CHAT, headers=AUTH).status_code == 200
    assert calls == ["primary", "primary"]


def refuse(request):
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize(
    ("failure", "primary_calls"),
    [
        (lambda _: httpx.Response(500), 2),
        (lambda _: httpx.Response(200, text="not json"), 2),
        (refuse, 2),
        (lambda _: httpx.Response(401), 1),
    ],
)
def test_falls_back(failure, primary_calls):
    client, calls = gateway(
        lambda host, r: failure(r) if host == "primary" else httpx.Response(200, json=OK)
    )
    response = client.post("/v1/chat/completions", json=CHAT, headers=AUTH)
    assert response.status_code == 200
    assert response.headers["x-gateway-target"] == "fallback"
    assert calls == ["primary"] * primary_calls + ["fallback"]


def test_client_errors_are_returned_without_retry():
    client, calls = gateway(lambda *_: httpx.Response(400, json={"error": "too long"}))
    response = client.post("/v1/chat/completions", json=CHAT, headers=AUTH)
    assert (response.status_code, response.json()) == (400, {"error": "too long"})
    assert calls == ["primary"]


def test_all_targets_down_is_502():
    client, calls = gateway(lambda *_: httpx.Response(503))
    assert client.post("/v1/chat/completions", json=CHAT, headers=AUTH).status_code == 502
    assert len(calls) == 4


def test_total_timeout_bounds_retries():
    client, calls = gateway(
        lambda *_: httpx.Response(429, headers={"retry-after": "60"}),
        total_timeout_s=0.05,
        backoff_max_s=60,
    )
    response = client.post("/v1/chat/completions", json=CHAT, headers=AUTH)
    assert response.status_code == 502
    assert "time budget" in response.json()["detail"]
    assert calls == ["primary"]


def test_rate_limit_is_per_client():
    client, _ = gateway(lambda *_: httpx.Response(200, json=OK), requests_per_minute=1)
    assert client.post("/v1/chat/completions", json=CHAT, headers=AUTH).status_code == 200
    limited = client.post("/v1/chat/completions", json=CHAT, headers=AUTH)
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["retry-after"]) <= 60
    other = {"Authorization": "Bearer secret-b"}
    assert client.post("/v1/chat/completions", json=CHAT, headers=other).status_code == 200


def test_unknown_model_and_streaming_are_rejected():
    client, calls = gateway(lambda *_: httpx.Response(200, json=OK))
    for change, status in (({"model": "nope"}, 404), ({"stream": True}, 400)):
        response = client.post("/v1/chat/completions", json={**CHAT, **change}, headers=AUTH)
        assert response.status_code == status
    assert calls == []


def test_metrics_report_tokens_and_attempts():
    client, _ = gateway(lambda *_: httpx.Response(200, json=OK))
    client.post("/v1/chat/completions", json=CHAT, headers=AUTH)
    text = client.get("/metrics").text
    assert 'gateway_tokens_total{client="team-a",direction="input"' in text
    assert (
        'gateway_upstream_attempts_total{outcome="success",route="chat",target="primary"} 1.0'
        in text
    )


def test_client_key_parsing():
    assert parse_client_keys("a:1, b:2") == {"a": "1", "b": "2"}
    for bad in ("", "no-colon", "a:", "a:1,a:2"):
        with pytest.raises(ValueError):
            parse_client_keys(bad)


def test_config_requires_upstream_key(tmp_path, monkeypatch):
    monkeypatch.delenv("MISSING_KEY", raising=False)
    path = tmp_path / "c.yaml"
    path.write_text(
        "routes: {chat: [{name: p, base_url: http://p, model: m, api_key_env: MISSING_KEY}]}"
    )
    with pytest.raises(ValueError, match="MISSING_KEY"):
        load_config(path)


@pytest.mark.parametrize("name", ["local", "compose"])
def test_shipped_configs_load(name):
    assert "chat" in load_config(f"config/{name}.yaml").routes
