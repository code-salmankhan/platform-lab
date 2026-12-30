# platform-lab

An LLM gateway with a performance gate in CI. It puts one OpenAI-style API in front of several
models and keeps answering when one of them fails. A load test then fails the build if latency or
errors get too high.

Everything runs against mock models, so you need no API keys and it costs nothing.

```
client ──> gateway ──> primary model   (retried on failure)
              │   └──> fallback model  (used when the primary keeps failing)
              └──> /metrics            (Prometheus)
```

## Features

- **Resilience:** retries with jittered backoff, `Retry-After` support, ordered fallback, and a
  time limit across all attempts
- **Access control:** a separate API key and rate limit for each client
- **Cost tracking:** tokens and estimated spend by client and model
- **Performance gate:** sends requests at a fixed rate and measures from when each one was due, so
  a slow server can't hide its delays
- **CI:** lint, tests, image build, vulnerability scan and load test, with actions pinned by commit

## Run it

With Docker Compose (the primary model fails 30% of requests on purpose):

```sh
docker compose up --build --wait
curl -i http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer local-demo-key" \
  -H "Content-Type: application/json" \
  -d '{"model": "chat", "messages": [{"role": "user", "content": "Hello"}]}'
```

The `X-Gateway-Target` response header shows which model answered.

Without Docker, using [uv](https://docs.astral.sh/uv/), run each command in its own terminal:

```sh
MOCK_ERROR_RATE=0.3 uv run uvicorn mockllm.app:from_env --factory --port 9001
uv run uvicorn mockllm.app:from_env --factory --port 9002
GATEWAY_API_KEYS=demo:local-demo-key uv run uvicorn gateway.app:from_env --factory --port 8080
```

## Test it

```sh
uv run pytest
GATEWAY_KEY=local-demo-key uv run python loadtest/gate.py --rate 50 --duration 20
```

The gate exits with status 1 if p95 latency is over 400 ms or more than 1% of requests fail. Change
the limits with `--max-p95-ms` and `--max-error-rate`.

## Configure it

Routes, prices, timeouts and limits live in [config/](config/). To use a real provider with an
OpenAI-compatible API, add a target and name the environment variable that holds its key:

```yaml
routes:
  chat:
    - name: my-provider
      base_url: https://api.example.com/v1
      model: some-model
      api_key_env: MY_PROVIDER_KEY
```

| Variable | Purpose |
|---|---|
| `GATEWAY_API_KEYS` | Required. Client keys, as `name:key,name:key` |
| `GATEWAY_CONFIG` | Path to the config file. Default: `config/local.yaml` |

## Known limits

- Streaming responses are not supported; `stream: true` returns 400.
- Rate limits are held in memory, so each replica counts separately.
- `/metrics` has no authentication. Keep it off the public internet.

## Next

Kubernetes manifests with autoscaling, a local cluster built with Terraform, and Prometheus and
Grafana dashboards.
