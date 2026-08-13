"""Tests for VibeForge configuration module."""

import pytest
import tempfile
import os
from pathlib import Path

from vibeforge.config import Config, load_config, resolve_env_var


class TestResolveEnvVar:
    """Tests for environment variable resolution."""

    def test_resolve_plain_string(self):
        """Plain strings should be returned unchanged."""
        assert resolve_env_var("plain_value") == "plain_value"

    def test_resolve_env_variable(self, monkeypatch):
        """${VAR} should be resolved from environment."""
        monkeypatch.setenv("TEST_VAR", "test_value")
        assert resolve_env_var("${TEST_VAR}") == "test_value"

    def test_resolve_nonexistent_env(self, monkeypatch):
        """Non-existent env vars should return empty string."""
        monkeypatch.delenv("NONEXISTENT_VAR", raising=False)
        assert resolve_env_var("${NONEXISTENT_VAR}") == ""


class TestConfig:
    """Tests for Config model."""

    def _write_yaml(self, content: str) -> Path:
        """Write a YAML config to a temp dir and return the path.

        Using a TemporaryDirectory instead of NamedTemporaryFile avoids
        Windows file-lock issues during teardown.
        """
        tmpdir = tempfile.mkdtemp()
        path = Path(tmpdir) / "config.yaml"
        path.write_text(content, encoding="utf-8")
        return path

    def test_config_from_yaml_minimal(self):
        yaml_content = """
project_name: "Test Project"
agents:
  pm:
    model: gpt-4o
    provider: openai
providers:
  openai:
    api_key: ${OPENAI_API_KEY}
"""
        path = self._write_yaml(yaml_content)
        try:
            config = load_config(str(path))
            assert config.project_name == "Test Project"
            assert "pm" in config.agents
            assert config.agents["pm"].model == "gpt-4o"
            assert config.agents["pm"].provider == "openai"
            assert "openai" in config.providers
        finally:
            import shutil
            shutil.rmtree(path.parent, ignore_errors=True)

    def test_config_from_yaml_full(self):
        yaml_content = """
project_name: "Full Test"
agents:
  pm:
    model: gpt-4o
    provider: openai
    temperature: 0.5
  architect:
    model: claude-sonnet
    provider: anthropic
providers:
  openai:
    api_key: ${OPENAI_API_KEY}
  anthropic:
    api_key: ${ANTHROPIC_API_KEY}
    base_url: https://api.anthropic.com
"""
        path = self._write_yaml(yaml_content)
        try:
            config = load_config(str(path))
            assert config.agents["pm"].temperature == 0.5
            assert config.agents["architect"].model == "claude-sonnet"
            assert config.providers["anthropic"].base_url == "https://api.anthropic.com"
        finally:
            import shutil
            shutil.rmtree(path.parent, ignore_errors=True)

    def test_config_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            load_config("nonexistent.yaml")
