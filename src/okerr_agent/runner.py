"""Running checks: errors of one check do not stop the others."""

import logging
from dataclasses import dataclass

from .check import Check, Context, Result

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    check: Check
    results: list[Result]
    error: str = ""


def select(checks: list[Check], names: list[str] | None) -> list[Check]:
    """Filter by names: 'run' (all instances) or 'run.nginx' (one)."""
    if not names:
        return checks
    return [c for c in checks if c.name in names or c.label in names]


def collect(checks: list[Check], hostname: str) -> list[Outcome]:
    ctx = Context(hostname=hostname)
    outcomes = []
    for c in sorted(checks, key=lambda c: c.last):  # 'last' checks (agent) at the end
        try:
            results = c.run(ctx)
            ctx.checks_run += 1
            outcomes.append(Outcome(c, results))
        except Exception as e:  # noqa: BLE001 - a broken check must not stop the others
            log.debug("check %s failed", c.label, exc_info=True)
            msg = f"{c.label}: {e}"
            ctx.errors.append(msg)
            outcomes.append(Outcome(c, [], msg))
    return outcomes
