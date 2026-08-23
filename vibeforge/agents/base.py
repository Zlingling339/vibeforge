"""Base Agent class for all VibeForge agents."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Iterable, TYPE_CHECKING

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
        fallback_llms: Iterable["BaseChatModel"] = (),
        **kwargs: Any,
    ):
        """
        Initialize the agent.

        Args:
            agent_config: Configuration for this agent
            llm: The primary language model instance to use
            name: Name of the agent for logging purposes
            fallback_llms: Optional iterable of pre-built LLM instances to
                use as fallbacks when the primary LLM is exhausted by
                ``resilient_invoke``. They are tried in order; each
                failure to that one (transient + retries exhausted) jumps
                to the next, and only when all are exhausted does the
                agent raise ``LLMUnavailable`` so the workflow can HALT.
            **kwargs: Subclass-specific configuration (e.g., memory_dir)
        """
        self.config = agent_config
        self.llm = llm
        self.name = name
        self.fallback_llms = list(fallback_llms)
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
        output_validator: "Callable[[str], bool] | None" = None,
        **kwargs,
    ) -> str:
        """
        Invoke the LLM and extract response content.

        Args:
            messages: Formatted messages
            output_validator: Optional callable that receives the raw
                LLM response text and returns True iff it's a usable
                answer. When False, the LLM is treated as if it raised
                ``LLMUnavailable`` for that single attempt, which
                triggers the next entry in the fallback chain. This
                catches "the model returned 200 OK but its content is
                a refusal / empty / off-topic", which resilient_invoke
                (transport-level only) cannot detect.
            **kwargs: Additional arguments for the LLM

        Returns:
            Response content as string

        BUG-016 fix: previously an LLM that returned ``None`` for any
        reason was written straight back into the state under
        ``prd``/``tech_stack``/etc, hiding the error from downstream
        agents. We now coerce ``None`` to ``""`` and log a warning so the
        error surfaces in iteration_log rather than silently producing a
        blank document.

        Resilience: transient failures (timeout / 429 / 5xx) are retried
        with exponential backoff + jitter. After exhaustion we raise
        ``LLMUnavailable`` so the caller can HALT or fall back rather
        than silently pushing an empty string downstream.

        Fallback chain: when the agent was constructed with
        ``fallback_llms``, the primary LLM's exhaustion (LLMUnavailable)
        is treated as a signal to try the next fallback LLM with the
        same messages and retry budget. Only when every fallback is
        exhausted do we surface ``LLMUnavailable`` to the caller.
        """
        from vibeforge.agents.resilient import resilient_invoke, LLMUnavailable

        import logging
        log = logging.getLogger("vibeforge.resilient")

        llms_to_try: list["BaseChatModel"] = [self.llm, *self.fallback_llms]
        last_exc: BaseException | None = None

        for idx, llm in enumerate(llms_to_try):
            label = self.name if idx == 0 else f"{self.name}#fallback{idx}"
            try:
                response = resilient_invoke(
                    llm.invoke, messages,
                    label=label,
                    **kwargs,
                )
            except LLMUnavailable as e:
                last_exc = e
                if idx == len(llms_to_try) - 1:
                    log.error("%s LLM unavailable: %s", self.name, e)
                    raise
                log.warning(
                    "%s LLM exhausted (model=%s) — trying next fallback: %s",
                    self.name, getattr(llm, "model_name", "?"),
                    type(llms_to_try[idx + 1]).__name__,
                )
                continue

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
                logging.getLogger("vibeforge.agents").warning(
                    "%s received None content from LLM; returning ''", self.name
                )
                return ""

            # Content-level validation: refuse the output and try the
            # next fallback if the validator says so. This is how we
            # catch models that return 200 OK but emit a refusal
            # ("I cannot generate code without tools"), or any other
            # content-level failure mode resilient_invoke cannot see.
            if output_validator is not None and not output_validator(str(raw)):
                refusal_exc = LLMUnavailable(
                    f"[{label}] output rejected by validator"
                )
                if idx == len(llms_to_try) - 1:
                    log.error("%s all LLMs rejected by validator", self.name)
                    raise refusal_exc
                log.warning(
                    "%s LLM output rejected by validator (model=%s) — trying next fallback",
                    self.name, getattr(llm, "model_name", "?"),
                )
                last_exc = refusal_exc
                continue

            return raw

        # Unreachable: loop either returns or raises, but type-checkers
        # need a fall-through.
        if last_exc is not None:
            raise last_exc
        raise LLMUnavailable(f"{self.name}: no LLM configured")

    def _invoke_llm_with_fallback(
        self,
        messages: list["BaseMessage"],
        fallback_func: "Callable[[], Any] | None" = None,
        fallback_doc: str = "",
        **kwargs,
    ) -> tuple[str, bool]:
        """Like ``_invoke_llm`` but on retry-exhaustion uses a fallback to
        avoid losing the whole workflow.

        Returns:
            (content, used_fallback). ``used_fallback`` is True iff the
            primary LLM failed and we produced a degraded result. Callers
            can use this to flag the iteration_log entry as "degraded".

        Note: the configured ``self.fallback_llms`` chain is tried first
        (via ``_invoke_llm``). Only if *every* configured fallback
        raises ``LLMUnavailable`` do we delegate to the caller's
        ``fallback_func`` (typically a deterministic template that
        produces an empty-but-valid document so the workflow can
        continue past the failure).
        """
        from vibeforge.agents.resilient import LLMUnavailable

        try:
            return self._invoke_llm(messages, **kwargs), False
        except LLMUnavailable:
            if fallback_func is None:
                raise
            try:
                content = fallback_func()
            except Exception as e:
                import logging
                logging.getLogger("vibeforge.resilient").error(
                    "%s fallback failed too: %s", self.name, e,
                )
                raise LLMUnavailable(
                    f"{self.name}: both primary and fallback failed"
                ) from e
            return content, True

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(model={self.config.model}, provider={self.config.provider})"
