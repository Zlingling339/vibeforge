"""Model configuration dataclasses."""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AgentConfig:
    """Configuration for a single agent."""
    model: str = "gpt-4o"
    provider: str = "openai"
    temperature: float = 0.4
    base_url: Optional[str] = None
    
    def __post_init__(self):
        """Validate configuration."""
        if not self.model:
            raise ValueError("model cannot be empty")
        if not self.provider:
            raise ValueError("provider cannot be empty")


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
