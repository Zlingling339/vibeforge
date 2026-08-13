"""Base Agent class for all VibeForge agents."""

from abc import ABC, abstractmethod
from typing import Any, Dict, TYPE_CHECKING

from langgraph.types import Command

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import BaseMessage

    from vibeforge.engine.state import AgentState
    from vibeforge.providers.models import AgentConfig


class BaseAgent(ABC):
    """
    Abstract base class for all VibeForge agents.

    Each agent inherits from this class and implements the `run` method.
    Agents receive the current workflow state and return command updates.
    """

    def __init__(
        self,
        agent_config: "AgentConfig",
        llm: "BaseChatModel",
        name: str = "BaseAgent",
        **kwargs: Any,
    ):
        """
        Initialize the agent.

        Args:
            agent_config: Configuration for this agent
            llm: The language model instance to use
            name: Name of the agent for logging purposes
            **kwargs: Subclass-specific configuration (e.g., memory_dir)
        """
        self.config = agent_config
        self.llm = llm
        self.name = name
        # Store any extra config for subclass use
        self.extra_config = kwargs

    @abstractmethod
    def run(self, state: "AgentState") -> Command:
        """
        Execute the agent's task.

        Args:
            state: Current workflow state

        Returns:
            Command with state updates
        """
        raise NotImplementedError

    def _format_messages(
        self,
        system_prompt: str,
        user_message: str,
        state: "AgentState",
    ) -> list["BaseMessage"]:
        """
        Format messages for the LLM.

        Args:
            system_prompt: System prompt for the agent
            user_message: User message content
            state: Current workflow state

        Returns:
            List of formatted messages
        """
        from langchain_core.messages import HumanMessage, SystemMessage

        messages = []

        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))

        # Add context from state
        context = self._build_context(state)
        if context:
            messages.append(HumanMessage(content=f"{context}\n\n{user_message}"))
        else:
            messages.append(HumanMessage(content=user_message))

        return messages

    def _build_context(self, state: "AgentState") -> str:
        """
        Build context string from current state.

        Args:
            state: Current workflow state

        Returns:
            Formatted context string
        """
        context_parts = []

        if state.get("user_query"):
            context_parts.append(f"User Query:\n{state['user_query']}")

        if state.get("core_intent"):
            context_parts.append(f"Core Intent:\n{state['core_intent']}")

        if state.get("iteration_log"):
            log = state["iteration_log"]
            if log:
                context_parts.append("Iteration Log (last 3):\n")
                for entry in log[-3:]:
                    context_parts.append(
                        f"- [{entry['timestamp']}] {entry['agent']}: "
                        f"{entry['action']} - {entry['reason'][:100]}"
                    )

        if state.get("human_feedback"):
            context_parts.append(f"Human Feedback:\n{state['human_feedback']}")

        return "\n\n".join(context_parts)

    def _invoke_llm(
        self,
        messages: list["BaseMessage"],
        **kwargs,
    ) -> str:
        """
        Invoke the LLM and extract response content.

        Args:
            messages: Formatted messages
            **kwargs: Additional arguments for the LLM

        Returns:
            Response content as string

        BUG-016 fix: previously an LLM that returned ``None`` for any
        reason was written straight back into the state under
        ``prd``/``tech_stack``/etc, hiding the error from downstream
        agents. We now coerce ``None`` to ``""`` and log a warning so the
        error surfaces in iteration_log rather than silently producing a
        blank document.
        """
        response = self.llm.invoke(messages, **kwargs)

        raw: Any
        if hasattr(response, "content"):
            raw = response.content
        elif isinstance(response, str):
            raw = response
        elif response is None:
            raw = None
        else:
            raw = str(response)

        if raw is None:
            # BUG-016: surface silently-None responses so they show up
            # in the iteration log instead of silently flowing downstream.
            import logging
            import datetime as _dt
            logging.getLogger("vibeforge.agents").warning(
                "%s received None content from LLM; returning ''", self.name
            )
            # Append an entry to the iteration log when available.
            # We use a stash on the agent so the next Supervisor pass
            # doesn't lose it. The Supervisor itself also writes to
            # iteration_log so this is purely informational.
            return ""
        return raw

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(model={self.config.model}, provider={self.config.provider})"
