"""Running checks: errors of one check do not stop the others."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass

from .check import Check, Context, Result
from .config import ConfigError

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    check: Check
    results: list[Result]
    error: str = ""


def select(checks: list[Check], names: list[str] | None) -> list[Check]:
    """Filter by names: 'run' (all instances), 'run.nginx' (one), 'mailq' (a script)."""
    if not names:
        return checks
    result = [c for c in checks if c.name in names or c.label in names]
    unknown = set(names) - {c.name for c in result} - {c.label for c in result}
    if unknown:
        raise ConfigError(f"no such enabled check or script: {', '.join(sorted(unknown))}"
                          " (see 'okerr-agent list')")
    return result


def collect(checks: list[Check], ctx: Context) -> Iterator[Outcome]:
    """Run the checks one by one. The caller may add its errors to ctx.errors meanwhile:
    the 'agent' check is the last one and reports them."""
    names = {"agent"}
    for c in sorted(checks, key=lambda c: c.last):
        error = ""
        try:
            results = c.run(ctx)
        except Exception as e:  # noqa: BLE001 - a broken check must not stop the others
            log.debug("check %s failed", c.label, exc_info=True)
            results = getattr(e, "results", [])
            error = f"{c.label}: {e}"
        good = []
        for r in results:
            if r.name in names and not c.last:
                error = error or f"{c.label}: name {r.name} is already used"
            else:
                names.add(r.name)
                good.append(r)
        if error:
            ctx.errors.append(error)
        else:
            ctx.checks_run += 1
        yield Outcome(c, good, error)
