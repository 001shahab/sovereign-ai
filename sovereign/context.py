"""Request context shared by gateway, routing, policy and tracing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import new_id

AUTO_MODELS = {"", "auto", "sovereign/auto", "sovereign-auto"}


@dataclass
class RequestContext:
    """Who is asking, through which path, for what."""

    path: str = "managed"  # managed | observe
    source: str = "gateway"
    trace_id: str = field(default_factory=new_id)
    user_id: str | None = None
    team: str | None = None
    project: str | None = None
    session_id: str | None = None
    agent: str | None = None
    task: str | None = None
    requested_model: str | None = None
    api_key_id: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def wants_auto_routing(self) -> bool:
        return (self.requested_model or "").strip().lower() in AUTO_MODELS

    def subject(self) -> dict[str, Any]:
        return {
            "user": self.user_id,
            "team": self.team,
            "project": self.project,
            "agent": self.agent,
            "session": self.session_id,
        }


def estimate_tokens(messages: list[dict[str, Any]] | str | None) -> int:
    """Cheap, offline token estimate (~4 characters per token).

    Used for pre-flight checks only; real usage comes from the provider.
    Deliberately avoids tokenizer downloads so nothing leaves the host.
    """
    if not messages:
        return 0
    if isinstance(messages, str):
        return max(1, len(messages) // 4)
    chars = 0
    for message in messages:
        chars += len(message_text(message)) + 4
    return max(1, chars // 4)


def message_text(message: dict[str, Any]) -> str:
    """Flatten OpenAI-style content (string or list of parts) into plain text."""
    content = message.get("content")
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
            elif isinstance(part, str):
                parts.append(part)
        return "\n".join(parts)
    return str(content)


def last_user_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages or []):
        if message.get("role") == "user":
            return message_text(message)
    return ""


def all_text(messages: list[dict[str, Any]]) -> str:
    return "\n".join(message_text(m) for m in messages or [])
