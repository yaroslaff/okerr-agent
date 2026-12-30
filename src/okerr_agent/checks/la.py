"""la: load average."""

import os

from ..check import Check, CheckError, Context, Param, Result, register


@register
class La(Check):
    name = "la"
    description = "Load average (initial limit: number of CPUs)"
    default = True
    params = {
        "period": Param(int, 15, "load average period, minutes: 1, 5 or 15"),
    }

    def run(self, ctx: Context) -> list[Result]:
        period = self.cfg["period"]
        if period not in (1, 5, 15):
            raise CheckError(f"period must be 1, 5 or 15, got {period}")
        la1, la5, la15 = os.getloadavg()
        value = {1: la1, 5: la5, 15: la15}[period]
        cpus = os.cpu_count() or 1
        return [Result(
            name="la", value=f"{value:.2f}", type="numerical",
            details=f"{la1:.2f} {la5:.2f} {la15:.2f} (1/5/15 min), {cpus} CPU",
            description=f"Load average, {period} min",
            params={"max": float(cpus)})]
