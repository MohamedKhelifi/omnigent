"""Tests for the pre-create codex model catalog route helpers.

The route itself is a thin cache-and-fetch wrapper; the behavior worth
pinning is the config extraction (three provider-block homes, including
the K8s ``sandbox.host_config`` shape) and the fail-soft credential
resolution (server pod without the family's env var must still resolve
the endpoint for an unauthenticated listing).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from omnigent.server.routes.harnesses import (
    _models_listing_url,
    _resolve_codex_family,
    _server_providers_config,
)

_OPENROUTER_PROVIDERS = """
providers:
  openrouter:
    kind: gateway
    default: [openai]
    openai:
      base_url: https://openrouter.ai/api/v1
      api_key_ref: env:OPENROUTER_API_KEY
      wire_api: responses
      models:
        default: openai/gpt-5.1-codex
"""


def _write_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(text)
    monkeypatch.setenv("OMNIGENT_CONFIG", str(config))
    # Point the onboarding fallback at an empty home so a developer's real
    # ~/.omnigent/config.yaml can't leak into the assertions.
    monkeypatch.setenv("OMNIGENT_CONFIG_HOME", str(tmp_path / "empty-home"))


class TestServerProvidersConfig:
    def test_top_level_providers(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _write_config(tmp_path, monkeypatch, _OPENROUTER_PROVIDERS)
        config = _server_providers_config()
        assert config is not None
        assert "openrouter" in config["providers"]  # type: ignore[operator]

    def test_sandbox_host_config_shape(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The K8s deployment authors the block for the sandbox pods'
        # config.yaml; the server must find it there too.
        indented = "\n".join(
            "    " + line if line.strip() else line for line in _OPENROUTER_PROVIDERS.splitlines()
        )
        _write_config(
            tmp_path,
            monkeypatch,
            "sandbox:\n  provider: kubernetes\n  host_config:\n" + indented,
        )
        config = _server_providers_config()
        assert config is not None
        assert "openrouter" in config["providers"]  # type: ignore[operator]

    def test_no_providers_anywhere(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _write_config(tmp_path, monkeypatch, "admins: [a@example.com]\n")
        assert _server_providers_config() is None


class TestResolveCodexFamily:
    def test_missing_env_key_falls_back_to_unauthenticated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The server pod has no OPENROUTER_API_KEY (it lives in the sandbox
        # pods' secret) — resolution must fail soft to a keyless endpoint,
        # not raise, and still surface the family's default model.
        _write_config(tmp_path, monkeypatch, _OPENROUTER_PROVIDERS)
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        monkeypatch.delenv("OMNIGENT_OPENROUTER_API_KEY", raising=False)
        resolved = _resolve_codex_family()
        assert resolved == ("https://openrouter.ai/api/v1", None, "openai/gpt-5.1-codex")

    def test_env_key_present_is_resolved(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_config(tmp_path, monkeypatch, _OPENROUTER_PROVIDERS)
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        resolved = _resolve_codex_family()
        assert resolved == ("https://openrouter.ai/api/v1", "sk-or-test", "openai/gpt-5.1-codex")

    def test_no_openai_family(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _write_config(
            tmp_path,
            monkeypatch,
            "providers:\n  anthropic:\n    kind: key\n    anthropic:\n"
            "      base_url: https://api.anthropic.com\n      api_key: sk-ant-test\n",
        )
        assert _resolve_codex_family() is None


class TestModelsListingUrl:
    def test_v1_suffixed_base(self) -> None:
        assert (
            _models_listing_url("https://openrouter.ai/api/v1")
            == "https://openrouter.ai/api/v1/models"
        )

    def test_bare_base(self) -> None:
        assert _models_listing_url("https://api.openai.com") == "https://api.openai.com/v1/models"

    def test_trailing_slash(self) -> None:
        assert (
            _models_listing_url("https://openrouter.ai/api/v1/")
            == "https://openrouter.ai/api/v1/models"
        )
