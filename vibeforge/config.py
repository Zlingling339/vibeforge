"""Configuration loading and management."""

import os
import yaml
from pathlib import Path
from typing import Dict, Optional
from pydantic import BaseModel, Field

from vibeforge.providers.models import AgentConfig, ProviderConfig


class Config(BaseModel):
    """VibeForge configuration container."""
    project_name: str = "VibeForge Project"
    agents: Dict[str, AgentConfig] = Field(default_factory=dict)
    providers: Dict[str, ProviderConfig] = Field(default_factory=dict)
    
    @classmethod
    def from_yaml(cls, path: str | Path) -> "Config":
        """Load configuration from YAML file."""
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Configuration file not found: {path}")
        
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        
        return cls._parse_raw(raw)
    
    @classmethod
    def _parse_raw(cls, raw: dict) -> "Config":
        """Parse raw YAML dict into Config object."""
        project_name = raw.get("project_name", "VibeForge Project")
        
        agents = {}
        for name, ag_conf in raw.get("agents", {}).items():
            agents[name] = AgentConfig(
                model=ag_conf.get("model", "gpt-4o"),
                provider=ag_conf.get("provider", "openai"),
                temperature=ag_conf.get("temperature", 0.4),
                base_url=ag_conf.get("base_url"),
            )
        
        providers = {}
        for name, p_conf in raw.get("providers", {}).items():
            providers[name] = ProviderConfig(
                api_key=p_conf.get("api_key", ""),
                base_url=p_conf.get("base_url"),
            )
        
        return cls(
            project_name=project_name,
            agents=agents,
            providers=providers,
        )
    
    def resolve_env_vars(self) -> "Config":
        """Resolve environment variables in the configuration."""
        resolved_agents = {}
        for name, agent in self.agents.items():
            base_url = agent.base_url
            if base_url:
                base_url = resolve_env_var(base_url)
            resolved_agents[name] = AgentConfig(
                model=agent.model,
                provider=agent.provider,
                temperature=agent.temperature,
                base_url=base_url,
            )
        
        resolved_providers = {}
        for name, provider in self.providers.items():
            api_key = resolve_env_var(provider.api_key)
            base_url = provider.base_url
            if base_url:
                base_url = resolve_env_var(base_url)
            resolved_providers[name] = ProviderConfig(
                api_key=api_key,
                base_url=base_url,
            )
        
        return Config(
            project_name=self.project_name,
            agents=resolved_agents,
            providers=resolved_providers,
        )


def resolve_env_var(value: str) -> str:
    """Resolve ${VAR} format environment variables."""
    if value.startswith("${") and value.endswith("}"):
        var_name = value[2:-1]
        return os.environ.get(var_name, "")
    return value


def load_config(path: str | Path = "vibeforge.yaml") -> Config:
    """
    Load configuration from YAML file.
    
    Args:
        path: Path to the configuration file. Defaults to vibeforge.yaml in current directory.
        
    Returns:
        Resolved Config object with environment variables substituted.
    """
    config = Config.from_yaml(path)
    return config.resolve_env_vars()


def load_config_optional(path: str | Path = "vibeforge.yaml") -> Optional[Config]:
    """Load configuration if file exists, otherwise return None."""
    try:
        return load_config(path)
    except FileNotFoundError:
        return None
