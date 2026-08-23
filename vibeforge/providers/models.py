"""Model configuration dataclasses."""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class AgentConfig:
    """Configuration for a single agent."""
    model: str = "gpt-4o"
    provider: str = "openai"
    temperature: float = 0.4
    base_url: Optional[str] = None
    # BUG-026 fix: relay proxies and certain models cap the response
    # length far below what an interactive-prototype-grade PRD/tech-stack
    # requires. When this is None, we let the provider default; when set
    # we pass it through to ChatOpenAI/etc. so the upstream agent isn't
    # silently truncated mid-section.
    max_tokens: Optional[int] = None
    # Fallback LLM specs tried in order after the primary LLM is
    # exhausted by ``resilient_invoke`` (LLMUnavailable). Each entry is
    # a dict shaped like ``AgentConfig`` (model, provider, temperature,
    # base_url, max_tokens). ``model`` and ``provider`` are required;
    # other fields default to the primary agent's settings when
    # omitted. Cached LLM instances are keyed on (provider, model) so
    # the same fallback is reused across calls.
    fallback: List["AgentConfig"] = field(default_factory=list)

    def __post_init__(self):
        """Validate configuration."""
        if not self.model:
            raise ValueError("model cannot be empty")
        if not self.provider:
            raise ValueError("provider cannot be empty")
        if self.max_tokens is not None and self.max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        for i, fb in enumerate(self.fallback):
            if not fb.model:
                raise ValueError(f"fallback[{i}].model cannot be empty")
            if not fb.provider:
                raise ValueError(f"fallback[{i}].provider cannot be empty")


@dataclass
class ProviderConfig:
    """Configuration for a LLM provider."""

    api_key: str = ""
    base_url: Optional[str] = None
    timeout: int = 60
    max_retries: int = 3

    def __post_init__(self):
        """Validate configuration.

        BUG-011 fix: an empty api_key is now allowed so local providers
        (e.g. Ollama) can be configured without a placeholder key. The
        router is the only place that actually needs a non-empty key,
        and it raises a clear error there.
        """
        return
