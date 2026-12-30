"""Scripts of the user: every executable file in the 'scripts' directory next to the config.

Simple: exit code 0 is OK, another one is ERR, the first line of the output is the details.
The indicator has the name of the file.

With values: blocks separated by empty lines, one indicator each:
    NAME: raid:md0          full name after the prefix; default: name of the file
    VALUE: 12               a number or a string; or STATUS: OK / ERR
    DETAILS: any text
    MAX: 100                MIN, MAX, DIFFMIN, DIFFMAX, AUTOINIT, DYNAMIC, DESCRIPTION: only for
                            a new indicator, then they are changed in okerr
"""

from __future__ import annotations

import re
from pathlib import Path

from .check import REGISTRY, Check, CheckError, Context, PartialError, Result, safe_name
from .process import execute, first_line

LIMITS = {"MIN": "min", "MAX": "max", "DIFFMIN": "diffmin", "DIFFMAX": "diffmax"}
FLAGS = {"AUTOINIT": "autoinit", "DYNAMIC": "dynamic"}
KEYS = {"NAME", "VALUE", "STATUS", "DETAILS", "DESCRIPTION", *LIMITS, *FLAGS}
LINE_RE = re.compile(r"^([A-Z]+):\s*(.*?)\s*$")
VALUES_RE = re.compile(r"^(NAME|VALUE|STATUS):", re.M)


def parse_block(lines: list[str], default_name: str) -> Result:
    f = {}
    for line in lines:
        m = LINE_RE.match(line)
        if not m or m[1] not in KEYS:
            raise CheckError(f"unexpected line {line[:60]!r} (known: {', '.join(sorted(KEYS))})")
        f[m[1]] = m[2]
    name = f.get("NAME") or default_name
    if safe_name(name) != name:
        raise CheckError(f"bad NAME {name!r} (allowed: A-Z a-z 0-9 _ . : -)")
    if ("VALUE" in f) == ("STATUS" in f):
        raise CheckError(f"{name}: VALUE or STATUS is needed (one of them)")
    params: dict = {}
    if "STATUS" in f:
        value, itype = f["STATUS"].upper(), "heartbeat"
        if value not in ("OK", "ERR"):
            raise CheckError(f"{name}: STATUS must be OK or ERR, got {f['STATUS']!r}")
        allowed: dict = {}
    else:
        value = f["VALUE"]
        try:
            float(value)
            itype, allowed = "numerical", LIMITS
        except ValueError:
            itype, allowed = "string", FLAGS
            params = {} if "DYNAMIC" in f else {"autoinit": True}  # the first value is the right one
    for key in f:
        if key in LIMITS or key in FLAGS:
            if key not in allowed:
                raise CheckError(f"{name}: {key} is not for this value ({itype})")
            params[allowed[key]] = f[key]
    return Result(name=name, value=value, type=itype, details=f.get("DETAILS", ""),
                  description=f.get("DESCRIPTION", ""), params=params)


def parse(output: str, name: str) -> list[Result]:
    blocks: list[list[str]] = [[]]
    for line in output.splitlines():
        if line.strip():
            blocks[-1].append(line.strip())
        elif blocks[-1]:
            blocks.append([])
    return [parse_block(b, name) for b in blocks if b]


class Script(Check):
    name = "script"
    description = "user's script"

    def __init__(self, path: Path, timeout: float = 30):
        super().__init__()
        self.path = path
        self.timeout = timeout

    @property
    def label(self) -> str:
        return self.path.name

    def run(self, ctx: Context) -> list[Result]:
        if self.label in REGISTRY:
            raise CheckError(f"{self.path}: there is a check with this name, rename the script")
        code, out, err = execute([str(self.path)], self.timeout)
        name = safe_name(self.label)
        if VALUES_RE.search(out):
            results = parse(out, name)
            if code:
                raise PartialError(f"exit code {code}: {first_line('', err)}".rstrip(": "), results)
            return results
        line = first_line(out, err)
        if code:
            line = f"exit code {code}" + (f": {line}" if line else "")
        return [Result(name=name, value="ERR" if code else "OK", details=line,
                       description=f"Script {self.label}")]


def candidates(directory: Path) -> list[tuple[Path, bool]]:
    """Files of the directory: (path, executable). Hidden files and editor backups are skipped."""
    result = []
    for p in sorted(directory.iterdir()) if directory.is_dir() else []:
        if p.name.startswith(".") or p.name.endswith("~") or p.is_dir():
            continue
        try:
            result.append((p, bool(p.stat().st_mode & 0o111)))
        except OSError:  # broken symlink
            result.append((p, True))
    return result
