"""Tests for VibeForge providers module."""

import pytest
from unittest.mock import patch, MagicMock

from vibeforge.providers.models import AgentConfig, ProviderConfig
from vibeforge.providers.router import resolve_env, create_llm


class TestAgentConfig:
    """Tests for AgentConfig dataclass."""

    def test_default_values(self):
        config = AgentConfig(model="gpt-4o", provider="openai")
        assert config.model == "gpt-4o"
        assert config.provider == "openai"
        assert config.temperature == 0.4
        assert config.base_url is None

    def test_custom_values(self):
        config = AgentConfig(
            model="claude-3",
            provider="anthropic",
            temperature=0.7,
            base_url="https://custom.endpoint.com",
        )
        assert config.temperature == 0.7
        assert config.base_url == "https://custom.endpoint.com"

    def test_empty_model_raises(self):
        with pytest.raises(ValueError):
            AgentConfig(model="", provider="openai")

    def test_empty_provider_raises(self):
        with pytest.raises(ValueError):
            AgentConfig(model="gpt-4o", provider="")


class TestProviderConfig:
    """Tests for ProviderConfig dataclass.

    BUG-011 fix: empty api_key is now allowed so local providers
    (Ollama etc.) can be configured without a placeholder key.
    """

    def test_default_values(self):
        config = ProviderConfig(api_key="test-key")
        assert config.api_key == "test-key"
        assert config.base_url is None
        assert config.timeout == 60
        assert config.max_retries == 3

    def test_empty_api_key_now_allowed_for_local_providers(self):
        """Empty api_key is allowed at the config level (BUG-011)."""
        config = ProviderConfig(api_key="")
        assert config.api_key == ""


class TestRouter:
    """Tests for LLM router."""

    def test_resolve_env(self):
        import os
        os.environ["TEST_API_KEY"] = "secret123"
        assert resolve_env("${TEST_API_KEY}") == "secret123"
        assert resolve_env("plain_value") == "plain_value"
        del os.environ["TEST_API_KEY"]

    def test_missing_provider_raises(self):
        agent_config = AgentConfig(model="gpt-4o", provider="unknown_provider")
        providers = {"openai": ProviderConfig(api_key="test-key")}
        with pytest.raises(ValueError) as exc_info:
            create_llm(agent_config, providers)
        assert "unknown_provider" in str(exc_info.value)

    def test_missing_api_key_raises_for_cloud_provider(self):
        """BUG-011 fix: missing api_key should raise a clear error for cloud providers."""
        agent_config = AgentConfig(model="gpt-4o", provider="openai")
        providers = {"openai": ProviderConfig(api_key="")}
        with pytest.raises(ValueError) as exc_info:
            create_llm(agent_config, providers)
        assert "api_key" in str(exc_info.value).lower()

    def test_missing_api_key_allowed_for_ollama(self):
        """Local providers (Ollama) should not require an api_key."""
        agent_config = AgentConfig(model="llama2", provider="ollama")
        providers = {"ollama": ProviderConfig(api_key="")}
        # Should not raise — it will attempt to instantiate ChatOllama
        # but since langchain_ollama is not installed, we get an ImportError.
        # The point is: it shouldn't raise a "missing api_key" error.
        with pytest.raises((ImportError, ModuleNotFoundError, Exception)) as exc_info:
            create_llm(agent_config, providers)
        # The error must NOT be about api_key.
        assert "api_key" not in str(exc_info.value).lower()

    @patch('vibeforge.providers.router._create_openai_llm')
    def test_create_openai_llm(self, mock_create):
        """Test creating OpenAI LLM through the dispatcher."""
        mock_instance = MagicMock()
        mock_create.return_value = mock_instance

        agent_config = AgentConfig(
            model="gpt-4o",
            provider="openai",
            temperature=0.5,
        )
        providers = {"openai": ProviderConfig(api_key="test-key")}

        result = create_llm(agent_config, providers)

        mock_create.assert_called_once()
        assert result == mock_instance

    @patch('vibeforge.providers.router._create_anthropic_llm')
    def test_create_anthropic_llm(self, mock_create):
        """Test creating Anthropic LLM through the dispatcher."""
        mock_instance = MagicMock()
        mock_create.return_value = mock_instance

        agent_config = AgentConfig(
            model="claude-3-sonnet",
            provider="anthropic",
            temperature=0.5,
        )
        providers = {"anthropic": ProviderConfig(api_key="test-key")}

        result = create_llm(agent_config, providers)

        mock_create.assert_called_once()
        assert result == mock_instance

    @patch('vibeforge.providers.router._create_deepseek_llm')
    def test_deepseek_uses_openai_compatible_api(self, mock_create):
        """DeepSeek should be routed through OpenAI-compatible path."""
        mock_instance = MagicMock()
        mock_create.return_value = mock_instance

        agent_config = AgentConfig(model="deepseek-coder", provider="deepseek")
        providers = {"deepseek": ProviderConfig(
            api_key="test",
            base_url="https://api.deepseek.com/v1",
        )}

        create_llm(agent_config, providers)

        mock_create.assert_called_once()
        # The kwargs passed in should include base_url.
        kwargs = mock_create.call_args[0][0]
        assert kwargs.get("base_url") == "https://api.deepseek.com/v1"
