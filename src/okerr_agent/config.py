"""Agent configuration (TOML).

Search order: -c PATH, $OKERR_AGENT_CONFIG, /etc/okerr/agent.toml,
~/.config/okerr/agent.toml. A check is enabled if its section exists:
[checks.df], or [checks.run.<instance>] for checks with instances.
"""

import os
import socket
import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .check import REGISTRY, Check, CheckError
from .checks import load_all

DEFAULT_PATHS = [Path("/etc/okerr/agent.toml"), Path("~/.config/okerr/agent.toml").expanduser()]
ENV = "OKERR_AGENT_CONFIG"

TOP_KEYS = {"url", "project", "secret", "prefix", "policy", "timeout", "checks"}


class ConfigError(Exception):
    pass


@dataclass
class Config:
    path: Path
    url: str
    project: str
    secret: str = ""
    prefix: str = "{hostname}:"
    policy: str = ""        # policy for autocreated indicators ("" = core default)
    timeout: float = 10     # HTTP timeout, seconds
    checks: list[Check] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def hostname(self) -> str:
        return socket.gethostname().split(".")[0]

    def full_name(self, name: str) -> str:
        prefix = self.prefix.format(hostname=self.hostname, fqdn=socket.getfqdn())
        return prefix + name


def find_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser()
    for p in DEFAULT_PATHS:
        if p.exists():
            return p
    raise ConfigError("no config: create one with 'okerr-agent setup' "
                      f"({', '.join(str(p) for p in DEFAULT_PATHS)}, or -c / ${ENV})")


def build_checks(sections: dict) -> list[Check]:
    load_all()
    result = []
    for name, sect in sections.items():
        cls = REGISTRY.get(name)
        if cls is None:
            raise ConfigError(f"unknown check [checks.{name}] (known: {', '.join(sorted(REGISTRY))})")
        if not isinstance(sect, dict):
            raise ConfigError(f"[checks.{name}] must be a table")
        try:
            if cls.multi:
                if not sect:
                    raise ConfigError(f"[checks.{name}] needs instances: [checks.{name}.<instance>]")
                for inst, settings in sect.items():
                    if not isinstance(settings, dict):
                        raise ConfigError(f"[checks.{name}.{inst}] must be a table")
                    result.append(cls(settings, instance=inst))
            else:
                result.append(cls(sect))
        except CheckError as e:
            raise ConfigError(f"[checks.{name}]: {e}") from None
    return result


def load(path: Path) -> Config:
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"config not found: {path}") from None
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from None
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise ConfigError(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")
    for key in ("url", "project"):
        if not data.get(key):
            raise ConfigError(f"{path}: '{key}' is required")
    cfg = Config(path=path, url=str(data["url"]).rstrip("/"), project=str(data["project"]),
                 secret=str(data.get("secret", "")), prefix=str(data.get("prefix", "{hostname}:")),
                 policy=str(data.get("policy", "")), timeout=float(data.get("timeout", 10)),
                 checks=build_checks(data.get("checks", {})))
    if cfg.secret and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        cfg.warnings.append(f"{path} contains the secret and is readable by others: chmod 600 {path}")
    return cfg
