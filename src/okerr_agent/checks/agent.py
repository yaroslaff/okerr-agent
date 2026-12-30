"""agent: heartbeat of the agent itself."""

from .. import __version__
from ..check import Check, Context, Result, register


@register
class Agent(Check):
    name = "agent"
    description = "Heartbeat of the agent: ERR if any check failed to run"
    default = True
    last = True

    def run(self, ctx: Context) -> list[Result]:
        if ctx.errors:
            return [Result(name="agent", value="ERR", details="; ".join(ctx.errors)[:500],
                           description="okerr agent")]
        return [Result(name="agent", value="OK",
                       details=f"{ctx.checks_run} checks, okerr-agent {__version__}",
                       description="okerr agent")]
