"""Configuration loading with cascade (local override shared) and fingerprint."""

import os
import sys
import yaml
import logging
from pathlib import Path
from typing import Dict, Optional
from pydantic import BaseModel, Field

from vibeforge.providers.models import AgentConfig, ProviderConfig


logger = logging.getLogger("vibeforge.config")


class Config(BaseModel):
    """VibeForge configuration container."""
    project_name: str = "VibeForge Project"
    agents: Dict[str, AgentConfig] = Field(default_factory=dict)
    providers: Dict[str, ProviderConfig] = Field(default_factory=dict)

    # Non-serialized metadata for startup fingerprint.
    _loaded_paths: list[str] = []

    @classmethod
    def from_yaml(cls, path: str | Path) -> "Config":
        """Load configuration from a single YAML file."""
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Configuration file not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

        cfg = cls._parse_raw(raw)
        cfg._loaded_paths = [str(path)]
        return cfg

    @classmethod
    def _parse_raw(cls, raw: dict) -> "Config":
        """Parse raw YAML dict into Config object."""
        project_name = raw.get("project_name", "VibeForge Project")

        agents = {}
        for name, ag_conf in raw.get("agents", {}).items():
            fallback_specs = []
            for fb_conf in ag_conf.get("fallback", []) or []:
                fallback_specs.append(AgentConfig(
                    model=fb_conf.get("model", "gpt-4o"),
                    provider=fb_conf.get("provider", "openai"),
                    temperature=fb_conf.get("temperature", ag_conf.get("temperature", 0.4)),
                    base_url=fb_conf.get("base_url", ag_conf.get("base_url")),
                    max_tokens=fb_conf.get("max_tokens", ag_conf.get("max_tokens")),
                ))
            agents[name] = AgentConfig(
                model=ag_conf.get("model", "gpt-4o"),
                provider=ag_conf.get("provider", "openai"),
                temperature=ag_conf.get("temperature", 0.4),
                base_url=ag_conf.get("base_url"),
                max_tokens=ag_conf.get("max_tokens"),
                fallback=fallback_specs,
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
        """Resolve ${VAR} references in api_key and base_url fields."""
        resolved_agents = {}
        for name, agent in self.agents.items():
            base_url = agent.base_url
            if base_url:
                base_url = resolve_env_var(base_url)
            resolved_fallback = []
            for fb in agent.fallback:
                fb_base_url = fb.base_url
                if fb_base_url:
                    fb_base_url = resolve_env_var(fb_base_url)
                resolved_fallback.append(AgentConfig(
                    model=fb.model,
                    provider=fb.provider,
                    temperature=fb.temperature,
                    base_url=fb_base_url,
                    max_tokens=fb.max_tokens,
                ))
            resolved_agents[name] = AgentConfig(
                model=agent.model,
                provider=agent.provider,
                temperature=agent.temperature,
                base_url=base_url,
                max_tokens=agent.max_tokens,
                fallback=resolved_fallback,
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
    """Resolve ${VAR} format environment variables. Unresolved -> empty string."""
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        var_name = value[2:-1]
        return os.environ.get(var_name, "")
    return value


def deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge override into base (override wins on scalar, recurse on dict)."""
    for key, val in override.items():
        if key in base and isinstance(base[key], dict) and isinstance(val, dict):
            base[key] = deep_merge(base[key], val)
        else:
            base[key] = val
    return base


# Cascade order: low priority -> high priority. Higher wins.
# Team-shared config is read first; user-local override wins.
DEFAULT_SEARCH_PATHS = [
    Path("vibeforge.yaml"),                  # team-shared (commit-able)
    Path("vibeforge.local.yaml"),            # local override (gitignored)
    Path.home() / ".vibeforge" / "config.yaml",  # user-global fallback
]


def load_config_cascade(
    search_paths: list[Path] | None = None,
    *,
    require_at_least_one: bool = True,
) -> Config:
    """
    Load and merge multiple YAML config files in cascade order.

    Files later in the list override earlier ones. Missing files are skipped.
    Raises FileNotFoundError only if require_at_least_one=True and none found.
    """
    if search_paths is None:
        search_paths = DEFAULT_SEARCH_PATHS

    merged: dict = {}
    loaded: list[str] = []
    for path in search_paths:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                layer = yaml.safe_load(f) or {}
            merged = deep_merge(merged, layer)
            loaded.append(str(path))

    if require_at_least_one and not loaded:
        raise FileNotFoundError(
            f"No configuration file found in cascade search: "
            f"{[str(p) for p in search_paths]}"
        )

    config = Config._parse_raw(merged)
    config = config.resolve_env_vars()
    config._loaded_paths = loaded
    return config


# --- Backwards-compatible aliases ------------------------------------------- #


def load_config(path: str | Path = "vibeforge.yaml") -> Config:
    """Legacy single-file loader. Prefer load_config_cascade()."""
    config = Config.from_yaml(path)
    return config.resolve_env_vars()


def load_config_optional(path: str | Path = "vibeforge.yaml") -> Optional[Config]:
    """Load single config if exists."""
    try:
        return load_config(path)
    except FileNotFoundError:
        return None


# --- Startup fingerprint ---------------------------------------------------- #


def _key_fingerprint(key: str) -> str:
    """Show first 4 + last 4 of an API key. Never the full key."""
    if not key:
        return "(empty)"
    if len(key) <= 8:
        return "***"
    return f"{key[:4]}...{key[-4:]}"


def _source_tag(env_value: str) -> str:
    """Tag the key with where it came from. Compares against .env directly."""
    from dotenv import dotenv_values as _dv

    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent / ".env",
        Path.home() / ".vibeforge" / ".env",
    ]
    for p in candidates:
        if p.exists():
            env_vals = _dv(p)
            if env_vals.get("OPENAI_API_KEY") == env_value:
                return "(from .env)"
            return "(from shell env)"
    return ""


def print_config_fingerprint(config: Config, stream=sys.stderr) -> None:
    """
    Print which config files loaded and a non-secret fingerprint of each provider.

    Always emits to stderr so it doesn't pollute stdio JSON-RPC when called from
    MCP server entry. Use this for debugging "why is my key not picked up?"
    """
    print("[VibeForge] Config cascade (low -> high priority):", file=stream)
    if config._loaded_paths:
        for p in config._loaded_paths:
            print(f"  - {p}", file=stream)
    else:
        print("  (no config files found)", file=stream)

    for name, provider in config.providers.items():
        fp = _key_fingerprint(provider.api_key or "")
        url = provider.base_url or "(provider default)"
        tag = _source_tag(provider.api_key or "") if fp != "(empty)" else ""
        print(f"  provider.{name}: api_key={fp} {tag}  base_url={url}", file=stream)

    for name, agent in config.agents.items():
        url = agent.base_url or "(inherit provider)"
        print(f"  agent.{name}: model={agent.model}  provider={agent.provider}  base_url={url}",
              file=stream)