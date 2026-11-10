"""run: run a command, OK if exit code is 0."""

import subprocess

from ..check import Check, Context, Param, Result, register, safe_name

MAX_OUTPUT = 200


@register
class Run(Check):
    name = "run"
    description = "Run a command: OK if exit code is 0 (instances: [checks.run.<name>])"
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
            p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                               timeout=self.cfg["timeout"])
        except subprocess.TimeoutExpired:
            return [Result(value="ERR", details=f"timeout after {self.cfg['timeout']}s", **base)]
        output = (p.stdout.strip() or p.stderr.strip()).splitlines()
        first = output[0][:MAX_OUTPUT] if output else ""
        if p.returncode == 0:
            return [Result(value="OK", details=first, **base)]
        details = f"exit code {p.returncode}" + (f": {first}" if first else "")
        return [Result(value="ERR", details=details, **base)]
