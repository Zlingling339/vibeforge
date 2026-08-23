"""Frontend Agent - Implements frontend code based on PRD.

v3: 不限制屏幕数量，输出 JSON manifest 包含 wiring / error_path /
interaction_audit_robust，供下游 drift_checker / tester 验证。
"""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import as_text
from vibeforge.agents.frontend_parser import parse_frontend_output, render_manifest
from vibeforge.agents.prompts.frontend import FRONTEND_SYSTEM_PROMPT  # noqa: F401 (re-export)
from vibeforge.agents.pm import _collect_rejections, _build_user_message, _consume_human_feedback


class FrontendAgent(BaseAgent):
    """Frontend Developer Agent that implements frontend code."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="FrontendAgent", **kwargs)

    def run(self, state: AgentState) -> Command:
        prd = state.get("prd", "")
        tech_stack = state.get("tech_stack", "")
        human_feedback = state.get("human_feedback", "")

        previous_rejections = _collect_rejections(state, "frontend_code")

        preamble = f"""Implement frontend code based on the PRD.

## Product Requirements
{prd}

{f"## Technical Architecture{chr(10)}{tech_stack}" if tech_stack else ""}

## Output Contract

Emit a JSON manifest inside ```json ... ```.

CRITICAL — the `role` field MUST contain the exact screen name from the
PRD Screen Inventory header (e.g. `MenuScreen`, `CartModal`, `SuccessScreen`).
The HardRuleEngine matches PRD screen headers → `role` field; if `role` is
empty or does not contain the screen name, the workflow will HARD-REJECT.

Example of CORRECT role values:
  "role": "MenuScreen"
  "role": "CartModal"
  "role": "SuccessScreen"

Every Interactive Element listed in the PRD must appear as 'wired' in the
`interaction_audit_robust` section. Do not skip any, do not limit screen
count, do not collapse screens."""

        user_message = _build_user_message(preamble, previous_rejections, human_feedback)

        messages = self._format_messages(FRONTEND_SYSTEM_PROMPT, user_message, state)
        # BUG-035: the third-tier fallback LLM (Claude Opus) has been
        # observed to "safely refuse" by emitting an empty manifest with
        # a prose-style summary claiming it cannot read or modify the
        # workspace ("当前环境没有可读写工作区的文件系统工具"). Without this
        # validator the refusal flows downstream as a valid-looking empty
        # manifest, drift_checker raises ``frontend.has_output`` /
        # ``frontend.has_files`` as critical, and the workflow HALTs.
        #
        # The validator treats "empty manifest + refusal-flavoured
        # summary" as a failed attempt, so BaseAgent's fallback chain
        # retries with the next model.
        def _validator(raw: str) -> bool:
            peek = parse_frontend_output(raw)
            if peek.get("files"):
                return True
            return not _looks_like_refusal(peek.get("summary", ""))

        response = self._invoke_llm(messages, output_validator=_validator)

        raw = as_text(response, field="frontend_code")
        manifest = parse_frontend_output(raw)
        manifest_json = render_manifest(manifest)

        _, clear_cmd = _consume_human_feedback(state)
        merged = {
            **clear_cmd.update,
            "frontend_code": manifest_json,
            "frontend_file_count": len(manifest.get("files", [])),
            "interaction_audit": manifest.get("interaction_audit", {}),
            "interaction_audit_robust": manifest.get("interaction_audit_robust", {}),
            "current_phase": "frontend_done",
            # BUG-034: clear drift_target_owner so a stale value from a
            # previous PM-frontend retry loop doesn't leak into the test phase.
            "drift_target_owner": None,
        }
        return Command(update=merged)


# Refusal-detection keywords. If the LLM emits an empty manifest AND its
# summary contains any of these, it means the model hallucinated a tool
# limitation that doesn't exist -- treat as a failed LLM call so the
# fallback chain retries with a different model.
_REFUSAL_HINTS = (
    "无法", "不能", "工具", "文件系统", "workspace", "shell", "调用",
    "无法生成", "cannot", "unable", "no tools", "no file system",
    "tool", "read or modify",
)


def _looks_like_refusal(summary: str) -> bool:
    if not summary:
        return False
    lowered = summary.lower()
    return any(h in lowered for h in _REFUSAL_HINTS)