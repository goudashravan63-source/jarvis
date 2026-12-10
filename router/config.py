"""Load the router's provider list from YAML. Keys come from the environment, never the file."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from router.health import FailureKind

DEFAULT_COOLDOWNS = {
    FailureKind.RATE_LIMIT: 60.0,
    FailureKind.SERVER: 30.0,
    FailureKind.AUTH: 3600.0,
}


class ConfigError(Exception):
    """The config file is missing something or is malformed."""


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    model: str
    key_env: str | None = None  # None = no key needed (local Ollama)
    daily_request_limit: int | None = None  # for usage warnings; None = unknown/unlimited

    @property
    def needs_key(self) -> bool:
        return self.key_env is not None

    def api_key(self, env: Mapping[str, str]) -> str | None:
        if self.key_env is None:
            return None
        value = env.get(self.key_env, "").strip()
        return value or None

    def is_configured(self, env: Mapping[str, str]) -> bool:
        return not self.needs_key or self.api_key(env) is not None


@dataclass(frozen=True)
class RouterConfig:
    providers: list[Provider]
    timeout_seconds: float = 60.0
    cooldowns: dict[FailureKind, float] = field(default_factory=lambda: dict(DEFAULT_COOLDOWNS))


def _provider(raw: object, index: int) -> Provider:
    if not isinstance(raw, dict):
        raise ConfigError(f"providers[{index}] must be a mapping")
    for key in ("name", "base_url", "model"):
        if not raw.get(key):
            raise ConfigError(f"providers[{index}] is missing '{key}'")
    return Provider(
        name=str(raw["name"]),
        base_url=str(raw["base_url"]).rstrip("/"),
        model=str(raw["model"]),
        key_env=str(raw["key_env"]) if raw.get("key_env") else None,
        daily_request_limit=int(raw["daily_request_limit"])
        if raw.get("daily_request_limit")
        else None,
    )


def load_config(path: Path) -> RouterConfig:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("config must be a mapping")

    raw_providers = data.get("providers")
    if not raw_providers:
        raise ConfigError("config needs a non-empty 'providers' list")
    providers = [_provider(raw, i) for i, raw in enumerate(raw_providers)]

    seen: set[str] = set()
    for provider in providers:
        if provider.name in seen:
            raise ConfigError(f"duplicate provider name '{provider.name}'")
        seen.add(provider.name)

    cooldowns = dict(DEFAULT_COOLDOWNS)
    for kind in DEFAULT_COOLDOWNS:
        if kind.value in (data.get("cooldowns") or {}):
            cooldowns[kind] = float(data["cooldowns"][kind.value])

    return RouterConfig(
        providers=providers,
        timeout_seconds=float(data.get("timeout_seconds", 60)),
        cooldowns=cooldowns,
    )
