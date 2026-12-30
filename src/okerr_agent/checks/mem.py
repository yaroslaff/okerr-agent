"""mem: available memory, %."""

from ..check import Check, CheckError, Context, Result, register
from .df import human

INITIAL_MIN = 10  # % available; initial limit for the core, tuned there afterwards


def read_meminfo(path: str = "/proc/meminfo") -> dict:
    """{'MemTotal': bytes, ...}"""
    result = {}
    with open(path) as f:
        for line in f:
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts and parts[0].isdigit():
                result[key] = int(parts[0]) * (1024 if parts[1:] == ["kB"] else 1)
    return result


@register
class Mem(Check):
    name = "mem"
    description = "Available memory, %"
    default = True

    def run(self, ctx: Context) -> list[Result]:
        m = read_meminfo()
        if not m.get("MemTotal") or "MemAvailable" not in m:
            raise CheckError("no MemTotal / MemAvailable in /proc/meminfo")
        details = f"{human(m['MemAvailable'])} of {human(m['MemTotal'])} available"
        swap = m.get("SwapTotal", 0)
        if swap:
            details += f", swap: {human(swap - m.get('SwapFree', 0))} of {human(swap)} used"
        return [Result(name="mem", value=f"{m['MemAvailable'] * 100 / m['MemTotal']:.1f}",
                       type="numerical", details=details, description="Available memory, %",
                       params={"min": INITIAL_MIN})]
