"""Router config: ordered providers loaded from YAML, keys looked up in the environment."""

from pathlib import Path

import pytest

from router.config import ConfigError, load_config
from router.health import FailureKind

GOOD = """
timeout_seconds: 45
cooldowns: {rate_limit: 60, server: 30, auth: 3600}
providers:
  - name: groq
    base_url: https://api.groq.com/openai/v1/
    model: openai/gpt-oss-20b
    key_env: GROQ_API_KEY
  - name: ollama
    base_url: http://localhost:11434/v1
    model: qwen3:4b
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_loads_providers_in_order(tmp_path):
    cfg = load_config(write(tmp_path, GOOD))
    assert [p.name for p in cfg.providers] == ["groq", "ollama"]
    assert cfg.timeout_seconds == 45
    assert cfg.cooldowns[FailureKind.RATE_LIMIT] == 60


def test_base_url_trailing_slash_is_stripped(tmp_path):
    cfg = load_config(write(tmp_path, GOOD))
    assert cfg.providers[0].base_url == "https://api.groq.com/openai/v1"


def test_api_key_comes_from_env(tmp_path):
    groq = load_config(write(tmp_path, GOOD)).providers[0]
    assert groq.api_key({"GROQ_API_KEY": "abc"}) == "abc"
    assert groq.api_key({}) is None
    assert groq.api_key({"GROQ_API_KEY": "   "}) is None


def test_provider_without_key_env_is_keyless(tmp_path):
    ollama = load_config(write(tmp_path, GOOD)).providers[1]
    assert ollama.needs_key is False
    assert ollama.api_key({}) is None


def test_duplicate_names_rejected(tmp_path):
    text = GOOD.replace("name: ollama", "name: groq")
    with pytest.raises(ConfigError, match="duplicate"):
        load_config(write(tmp_path, text))


def test_missing_field_rejected(tmp_path):
    text = GOOD.replace("    model: qwen3:4b\n", "")
    with pytest.raises(ConfigError, match="model"):
        load_config(write(tmp_path, text))


def test_empty_provider_list_rejected(tmp_path):
    with pytest.raises(ConfigError, match="providers"):
        load_config(write(tmp_path, "providers: []\n"))


def test_shipped_config_is_valid():
    cfg = load_config(Path(__file__).parent.parent / "router" / "config.yaml")
    names = [p.name for p in cfg.providers]
    assert names[0] == "groq"
    assert names[-1] == "ollama"


def test_daily_request_limit_is_optional(tmp_path):
    text = GOOD.replace(
        "    key_env: GROQ_API_KEY\n", "    key_env: GROQ_API_KEY\n    daily_request_limit: 50\n"
    )
    groq, ollama = load_config(write(tmp_path, text)).providers
    assert groq.daily_request_limit == 50
    assert ollama.daily_request_limit is None
