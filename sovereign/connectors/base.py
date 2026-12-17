"""Connector base class and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class ObservedTrace:
    """Normalised representation every connector must produce."""

    model: str | None = None
    provider: str | None = None
    input: list[dict[str, Any]] = field(default_factory=list)
    output: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None
    latency_ms: float = 0.0
    status: str = "success"
    error: str | None = None
    created_at: datetime | None = None
    user_id: str | None = None
    team: str | None = None
    project: str | None = None
    session_id: str | None = None
    agent: str | None = None
    task: str | None = None
    operation: str = "chat"
    spans: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class Connector(ABC):
    name: str = "base"
    description: str = ""
    example: dict[str, Any] = {}

    @abstractmethod
    def parse(self, payload: dict[str, Any]) -> list[ObservedTrace]:
        """Convert a raw payload into one or more ObservedTrace records."""


CONNECTORS: dict[str, Connector] = {}


def register(cls: type[Connector]) -> type[Connector]:
    CONNECTORS[cls.name] = cls()
    return cls
