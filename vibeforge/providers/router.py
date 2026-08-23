"""LLM Provider Router - dynamically creates LLM instances based on configuration."""

import os
from typing import Any, Dict, TYPE_CHECKING

from vibeforge.providers.models import AgentConfig, ProviderConfig

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel


def resolve_env(value: str) -> str:
    """
    Resolve ${VAR} format environment variables.
    
    Args:
        value: String that may contain ${VAR} pattern
        
    Returns:
        Resolved string with environment variables substituted
    """
    if value.startswith("${") and value.endswith("}"):
        var_name = value[2:-1]
        return os.environ.get(var_name, "")
    return value


def create_llm(
    agent_config: AgentConfig,
    providers: Dict[str, ProviderConfig]
) -> "BaseChatModel":
    """
    Create a ChatModel instance based on agent configuration.
    
    Args:
        agent_config: Configuration for the agent including model and provider
        providers: Dictionary of provider configurations
        
    Returns:
        A ChatModel instance
        
    Raises:
        ValueError: If provider is not found in configuration
    """
    provider_name = agent_config.provider
    provider_cfg = providers.get(provider_name)
    
    if not provider_cfg:
        raise ValueError(
            f"Provider '{provider_name}' not found in config. "
            f"Available providers: {list(providers.keys())}"
        )
    
    api_key = resolve_env(provider_cfg.api_key)

    # Build kwargs for the LLM
    kwargs: Dict[str, Any] = {
        "model": agent_config.model,
        "temperature": agent_config.temperature,
    }

    # BUG-026 fix: propagate max_tokens to the chat model so the
    # producer agents (PM, Architect, Frontend, Tester) can emit full
    # documents without mid-section truncation. Default when unset:
    # none — let the provider pick.
    if agent_config.max_tokens:
        kwargs["max_tokens"] = agent_config.max_tokens

    # BUG-027 fix: explicit per-request timeout. Without this,
    # langchain-openai defaults to httpx's 5-second read timeout which
    # is far too short for a multi-thousand-token chat completion that
    # goes through a slow relay (e.g. api520.pro → upstream model).
    # 5s reads on a 60s generation loop *will* trip ReadTimeout, which
    # resilient.py then treats as transient and retries, multiplying
    # the wall time. 90s gives slow models room to finish while still
    # failing fast enough that the operator sees progress.
    kwargs["timeout"] = 90.0

    # Providers that genuinely do not need an API key (local models).
    keyless_providers = {"ollama"}

    if not api_key and provider_name not in keyless_providers:
        raise ValueError(
            f"Provider '{provider_name}' is missing an api_key. "
            f"Set one in vibeforge.yaml or via the {provider_name.upper()}_API_KEY env var."
        )

    # Add API key
    if api_key:
        kwargs["api_key"] = api_key
    
    # Add base_url from provider config if available
    if provider_cfg.base_url:
        kwargs["base_url"] = resolve_env(provider_cfg.base_url)
    
    # Add agent-specific base_url if provided (takes precedence)
    if agent_config.base_url:
        kwargs["base_url"] = resolve_env(agent_config.base_url)
    
    # Create LLM based on provider
    if provider_name == "openai":
        return _create_openai_llm(kwargs)
    elif provider_name == "anthropic":
        return _create_anthropic_llm(kwargs)
    elif provider_name == "deepseek":
        return _create_deepseek_llm(kwargs)
    elif provider_name == "groq":
        return _create_groq_llm(kwargs)
    elif provider_name == "ollama":
        return _create_ollama_llm(kwargs)
    else:
        # Default to OpenAI-compatible API
        return _create_openai_llm(kwargs)


def _create_openai_llm(kwargs: Dict[str, Any]) -> "BaseChatModel":
    """Create OpenAI-compatible LLM."""
    from langchain_openai import ChatOpenAI

    # Read HTTP(S) proxy from environment so the OpenAI client can
    # route traffic through a local proxy (needed in many regions where
    # api.openai.com is blocked). Without this the client raises
    # ConnectTimeout on the first call.
    import os
    for proxy_key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        if proxy_key not in kwargs and os.environ.get(proxy_key):
            kwargs["http_client"] = None  # signal below
            # langchain-openai >=0.1 reads OPENAI_API_KEY + httpx proxies
            # automatically; we still pass http_proxy explicitly so
            # non-CLI usage wins.
            kwargs["http_proxy"] = os.environ[proxy_key]
            kwargs["https_proxy"] = os.environ[proxy_key]
            break

    return ChatOpenAI(**kwargs)


def _create_anthropic_llm(kwargs: Dict[str, Any]) -> "BaseChatModel":
    """Create Anthropic LLM.

    BUG-012 fix: the previous code silently clamped temperature > 1.0
    down to 1.0, hiding the user's misconfiguration. Anthropic's API
    accepts temperatures in [0, 1], so we now surface a clear error
    when the configuration is out of range.
    """
    from langchain_anthropic import ChatAnthropic

    temperature = kwargs.get("temperature", 0)
    if temperature is not None and temperature > 1.0:
        raise ValueError(
            f"Anthropic temperature must be in [0, 1], got {temperature}. "
            "Update vibeforge.yaml to use a lower temperature."
        )

    # Anthropic doesn't use base_url in the same way
    kwargs.pop("base_url", None)

    return ChatAnthropic(**kwargs)


def _create_deepseek_llm(kwargs: Dict[str, Any]) -> "BaseChatModel":
    """Create DeepSeek LLM (OpenAI-compatible API)."""
    from langchain_openai import ChatOpenAI
    
    # DeepSeek uses OpenAI-compatible API
    kwargs["base_url"] = kwargs.get("base_url") or "https://api.deepseek.com/v1"
    
    return ChatOpenAI(**kwargs)


def _create_groq_llm(kwargs: Dict[str, Any]) -> "BaseChatModel":
    """Create Groq LLM."""
    try:
        from langchain_groq import ChatGroq
        
        # Groq has its own API endpoint
        kwargs.pop("base_url", None)
        
        return ChatGroq(**kwargs)
    except ImportError:
        # Fallback to OpenAI-compatible with Groq base URL
        from langchain_openai import ChatOpenAI
        
        kwargs["base_url"] = "https://api.groq.com/openai/v1"
        
        return ChatOpenAI(**kwargs)


def _create_ollama_llm(kwargs: Dict[str, Any]) -> "BaseChatModel":
    """Create Ollama LLM (local)."""
    from langchain_ollama import ChatOllama
    
    # Extract base_url for Ollama
    base_url = kwargs.pop("base_url", "http://localhost:11434")
    model = kwargs.pop("model", "llama2")
    
    return ChatOllama(
        model=model,
        base_url=base_url,
        temperature=kwargs.get("temperature", 0.4),
    )


class LLMRouter:
    """
    Router class for managing multiple LLM instances.
    
    Caches created LLM instances to avoid recreating them.
    """
    
    def __init__(self, providers: Dict[str, ProviderConfig]):
        """
        Initialize the router with provider configurations.
        
        Args:
            providers: Dictionary mapping provider names to configurations
        """
        self.providers = providers
        self._cache: Dict[str, "BaseChatModel"] = {}
    
    def get_llm(self, agent_config: AgentConfig) -> "BaseChatModel":
        """
        Get or create an LLM for the given agent configuration.
        
        Args:
            agent_config: Configuration for the agent
            
        Returns:
            A ChatModel instance
        """
        cache_key = f"{agent_config.provider}:{agent_config.model}"
        
        if cache_key not in self._cache:
            self._cache[cache_key] = create_llm(agent_config, self.providers)
        
        return self._cache[cache_key]
    
    def clear_cache(self) -> None:
        """Clear the LLM instance cache."""
        self._cache.clear()
