"""Gateway configuration: routes come from YAML, secrets only from the environment."""

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Target(Strict):
    """One upstream model behind an OpenAI-compatible API."""

    name: str
    base_url: str
    model: str
    api_key_env: str | None = None
    input_usd_per_mtok: float = Field(default=0, ge=0)
    output_usd_per_mtok: float = Field(default=0, ge=0)

    def headers(self) -> dict[str, str]:
        if self.api_key_env is None:
            return {}
        return {"Authorization": f"Bearer {os.environ[self.api_key_env]}"}

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self.input_usd_per_mtok + output_tokens * self.output_usd_per_mtok
        ) / 1_000_000


class Config(Strict):
    # Public model name -> targets, tried in order.
    routes: dict[str, list[Target]] = Field(min_length=1)
    attempts_per_target: int = Field(default=2, ge=1)
    attempt_timeout_s: float = Field(default=30, gt=0)
    total_timeout_s: float = Field(default=60, gt=0)
    backoff_base_s: float = Field(default=0.1, ge=0)
    backoff_max_s: float = Field(default=2, ge=0)
    requests_per_minute: int = Field(default=600, ge=1)


def load_config(path: str | Path) -> Config:
    config = Config.model_validate(yaml.safe_load(Path(path).read_text()))
    for route, targets in config.routes.items():
        if not targets:
            raise ValueError(f"route {route!r} has no targets")
        for target in targets:
            if target.api_key_env and not os.environ.get(target.api_key_env):
                raise ValueError(f"target {target.name!r} needs ${target.api_key_env} to be set")
    return config


def parse_client_keys(raw: str) -> dict[str, str]:
    """Parse "team-a:key1,team-b:key2" into {client: key}. Never echo the keys in errors."""
    clients: dict[str, str] = {}
    for entry in filter(None, (part.strip() for part in raw.split(","))):
        name, separator, key = entry.partition(":")
        if not (separator and name and key):
            raise ValueError("GATEWAY_API_KEYS entries must look like name:key")
        if name in clients:
            raise ValueError(f"duplicate client {name!r} in GATEWAY_API_KEYS")
        clients[name] = key
    if not clients:
        raise ValueError("GATEWAY_API_KEYS must define at least one client")
    return clients
