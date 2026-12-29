"""Anthropic Messages API behind the LLM interface."""

from __future__ import annotations

import re
from typing import Any

import anthropic

from meeting_assist.llm import LLMError, Message

# Models from 4.6 on accept `effort`, and from 5 on they think before they
# answer unless told otherwise. Thinking counts towards max_tokens, so the
# caller's limit, which is meant for the reply, gets this much on top.
THINKING_ROOM = 4000
_VERSION = re.compile(r"^claude-[a-z]+-(\d+)(?:-(\d{1,2}))?(?!\d)", re.IGNORECASE)


def _accepts_effort(model: str) -> bool:
    m = _VERSION.match(model)
    return m is not None and (int(m.group(1)), int(m.group(2) or 0)) >= (4, 6)


class AnthropicLLM:
    def __init__(self, api_key: str, model: str, client: Any | None = None) -> None:
        self.model = model
        self._client: Any = client or anthropic.Anthropic(api_key=api_key)

    def complete(self, system: str, messages: list[Message], max_tokens: int) -> str:
        options: dict[str, Any] = {"max_tokens": max_tokens}
        if _accepts_effort(self.model):
            # Low effort keeps live translation quick.
            options = {
                "max_tokens": max_tokens + THINKING_ROOM,
                "output_config": {"effort": "low"},
            }
        try:
            response = self._client.messages.create(
                model=self.model,
                system=system,
                messages=[{"role": m.role, "content": m.content} for m in messages],
                **options,
            )
        except Exception as exc:
            raise LLMError(str(exc)) from exc
        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None) or "no category given"
            raise LLMError(f"{self.model} declined the request ({category})")
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        if not text:
            raise LLMError(f"{self.model} returned no text (stop reason: {response.stop_reason})")
        return text
