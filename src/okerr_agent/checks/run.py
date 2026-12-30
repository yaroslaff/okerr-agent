"""run: run a command, OK if exit code is 0."""

from ..check import Check, CheckError, Context, Param, Result, register, safe_name
from ..process import execute, first_line


@register
class Run(Check):
    name = "run"
    description = "Run a command: OK if exit code is 0 (sections [<name>] in run.toml)"
    multi = True
    params = {
        "command": Param(str, None, "shell command", required=True),
        "timeout": Param(int, 30, "seconds; ERR if the command runs longer"),
    }

    def run(self, ctx: Context) -> list[Result]:
        name = f"run:{safe_name(self.instance or 'command')}"
        cmd = self.cfg["command"]
        base = dict(name=name, type="heartbeat", description=f"Command: {cmd}")
        try:
            code, out, err = execute(cmd, self.cfg["timeout"])
        except CheckError as e:  # timeout
            return [Result(value="ERR", details=str(e), **base)]
        line = first_line(out, err)
        if code == 0:
            return [Result(value="OK", details=line, **base)]
        return [Result(value="ERR", details=f"exit code {code}" + (f": {line}" if line else ""), **base)]
