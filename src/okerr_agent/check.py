"""Check framework: base class, parameters, results, registry.

A check is a class in okerr_agent/checks/<name>.py decorated with @register.
It declares its parameters (local settings: what to collect and how) and returns
results. Limits for evaluation (e.g. max for disk usage) are NOT client settings:
a check only provides built-in initial limits, sent once when the core autocreates
the indicator; after that they are managed in the core.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, ClassVar

NAME_RE = re.compile(r"[^A-Za-z0-9_.:-]")
LIMITS = {"min", "max", "diffmin", "diffmax"}  # core numerical params, not agent settings


class CheckError(Exception):
    """Check cannot produce a result (bad parameters, missing data)."""


class PartialError(CheckError):
    """Some results are good: they are sent, the error is reported too."""

    def __init__(self, message: str, results: list[Result]):
        super().__init__(message)
        self.results = results


@dataclass
class Param:
    type: type            # int, float, str, bool, list
    default: Any = None   # None and required=True: must be given in config
    help: str = ""
    required: bool = False

    def convert(self, name: str, value):
        t = self.type
        if t is bool:
            if isinstance(value, bool):
                return value
        elif t is float:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
        elif t is int:
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        elif t is list:
            if isinstance(value, list) and all(isinstance(x, str) for x in value):
                return value
        elif t is str:
            if isinstance(value, str):
                return value
        raise CheckError(f"parameter {name!r} must be {t.__name__}, got {value!r}")


@dataclass
class Result:
    """One indicator value. name is relative (without host prefix), e.g. "df:root"."""
    name: str
    value: str
    type: str = "heartbeat"               # core indicator type: heartbeat, numerical, string
    details: str = ""                     # human readable text about the value
    description: str = ""                 # used only when the core autocreates the indicator
    params: dict = field(default_factory=dict)  # initial limits, only on autocreate


@dataclass
class Context:
    """Run information available to checks."""
    hostname: str
    errors: list[str] = field(default_factory=list)  # errors of checks run before
    checks_run: int = 0


class Check:
    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    # enabled by 'setup'
    default: ClassVar[bool] = False
    # several configured instances: sections [<instance>] in its file (e.g. run.nginx)
    multi: ClassVar[bool] = False
    # run after the other checks (e.g. "agent" reports their errors)
    last: ClassVar[bool] = False
    params: ClassVar[dict[str, Param]] = {}

    def __init__(self, settings: dict | None = None, instance: str | None = None):
        self.instance = instance
        self.cfg = self.configure(settings or {})

    @classmethod
    def configure(cls, settings: dict) -> dict:
        """Validate settings against params, fill defaults."""
        unknown = set(settings) - set(cls.params)
        if unknown:
            hint = ""
            if unknown & LIMITS:
                hint = "; limits are set in the okerr core, the agent only sends initial ones"
            raise CheckError(f"unknown parameter(s) for {cls.name}: {', '.join(sorted(unknown))}"
                             f" (known: {', '.join(cls.params) or 'none'}){hint}")
        cfg = {}
        for pname, p in cls.params.items():
            if pname in settings:
                cfg[pname] = p.convert(pname, settings[pname])
            elif p.required:
                raise CheckError(f"parameter {pname!r} is required for {cls.name}")
            else:
                cfg[pname] = p.default
        return cfg

    @property
    def label(self) -> str:
        return f"{self.name}.{self.instance}" if self.instance else self.name

    def run(self, ctx: Context) -> list[Result]:
        raise NotImplementedError


REGISTRY: dict[str, type[Check]] = {}


def register(cls: type[Check]) -> type[Check]:
    if not cls.name:
        raise ValueError(f"{cls.__name__}: name is required")
    REGISTRY[cls.name] = cls
    return cls


def safe_name(s: str) -> str:
    """Make a string usable in an indicator name (allowed: A-Z a-z 0-9 _ . : -)."""
    return NAME_RE.sub("_", s)
