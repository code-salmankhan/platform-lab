"""Prometheus metrics. Labels only use configured names, so cardinality stays bounded."""

from prometheus_client import CollectorRegistry, Counter, Histogram

LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "gateway_requests",
            "Completed client requests on known routes",
            ["route", "client", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "gateway_request_duration_seconds",
            "Latency seen by the client, including retries",
            ["route"],
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.attempts = Counter(
            "gateway_upstream_attempts",
            "Calls to upstream models",
            ["route", "target", "outcome"],
            registry=self.registry,
        )
        self.tokens = Counter(
            "gateway_tokens",
            "Tokens reported by upstream models",
            ["route", "target", "client", "direction"],
            registry=self.registry,
        )
        self.cost = Counter(
            "gateway_cost_usd",
            "Estimated spend, from configured prices",
            ["route", "target", "client"],
            registry=self.registry,
        )
