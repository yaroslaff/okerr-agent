"""uptime: seconds since boot; smaller than the last time: the host was rebooted."""

from ..check import Check, Context, Result, register


def text(sec: int) -> str:
    days, rest = divmod(sec, 86400)
    return (f"{days}d " if days else "") + f"{rest // 3600}h {rest % 3600 // 60}m"


@register
class Uptime(Check):
    name = "uptime"
    description = "Seconds since boot; after a reboot: ERR until the next run"
    default = True

    def run(self, ctx: Context) -> list[Result]:
        with open("/proc/uptime") as f:
            sec = int(float(f.read().split()[0]))
        return [Result(name="uptime", value=str(sec), type="numerical", details=f"up {text(sec)}",
                       description="Seconds since boot (a reboot is an error)",
                       params={"diffmin": 0})]
