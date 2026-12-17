"""Connectors — adapters that feed external AI activity into Atlas.

This is the **observe-only** path: traffic that does not flow through the
gateway (existing apps, agent frameworks, vendor logs) is reported here.
Nothing is blocked or changed; policies run in shadow mode and would-be
interventions are recorded in the audit log.

Add a connector by subclassing :class:`Connector` and decorating it with
:func:`register` — it is then available at ``POST /v1/observe/<name>``.
"""

from .base import CONNECTORS, Connector, ObservedTrace, register  # noqa: F401
from . import builtin  # noqa: F401  — registers the bundled connectors
