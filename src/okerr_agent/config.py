"""Agent configuration.

agent.toml    connection: url, project, secret, prefix, ... ($OKERR_AGENT_CONFIG,
              /etc/okerr/agent.toml, ~/.config/okerr/agent.toml, or -c PATH)
agent.d/      next to it: <check>.toml with settings of the check; a check without a file
              or with "enabled = false" does not run
scripts/      next to it: executable files of the user (see scripts.py)

A broken file in agent.d or scripts stops only that check; the 'agent' indicator reports it.
"""

from __future__ import annotations

import json
import os
import re
import socket
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from .check import REGISTRY, Check, CheckError
from .checks import load_all
from .scripts import Script, candidates

DEFAULT_PATHS = [Path("/etc/okerr/agent.toml"), Path("~/.config/okerr/agent.toml").expanduser()]
ENV = "OKERR_AGENT_CONFIG"

TOP_KEYS = {"url", "project", "secret", "prefix", "policy", "timeout", "script_timeout"}


class ConfigError(Exception):
    pass


@dataclass
class Config:
    path: Path
    url: str
    project: str
    secret: str = ""        # token of the project
    prefix: str = "{hostname}:"
    policy: str = ""        # policy for autocreated indicators ("" = core default)
    timeout: float = 10     # HTTP timeout, seconds
    script_timeout: float = 30
    checks: list[Check] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # broken files of checks and scripts
    warnings: list[str] = field(default_factory=list)

    @property
    def hostname(self) -> str:
        return hostname()

    def full_name(self, name: str) -> str:
        prefix = self.prefix.replace("{hostname}", self.hostname)
        if "{fqdn}" in prefix:
            prefix = prefix.replace("{fqdn}", socket.getfqdn())
        return prefix + name


def hostname() -> str:
    return socket.gethostname().split(".")[0]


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


def checks_dir(path: Path) -> Path:
    return path.parent / "agent.d"


def scripts_dir(path: Path) -> Path:
    return path.parent / "scripts"


def check_safe(path: Path) -> None:
    """Run by root: a file that others can change would give them root."""
    if os.geteuid() != 0 or not path.exists():
        return
    st = path.stat()  # of the target, if it is a symlink
    if st.st_uid != 0 or st.st_mode & stat.S_IWOTH or (st.st_mode & stat.S_IWGRP and st.st_gid != 0):
        raise ConfigError(f"{path} can be changed not only by root: chown root, chmod go-w")


def read_toml(path: Path) -> dict:
    check_safe(path)
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"config not found: {path}") from None
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from None


def _enabled(settings: dict) -> bool:
    """Take 'enabled' out of the settings (default true)."""
    value = settings.pop("enabled", True)
    if not isinstance(value, bool):
        raise ConfigError(f"enabled must be true or false, got {value!r}")
    return value


def build_checks(name: str, settings: dict) -> list[Check]:
    """Enabled checks of agent.d/<name>.toml (disabled ones are validated too)."""
    cls = REGISTRY.get(name)
    if cls is None:
        raise ConfigError(f"unknown check (known: {', '.join(sorted(REGISTRY))})")
    settings = dict(settings)
    on = _enabled(settings)
    if not cls.multi:
        check = cls(settings)
        return [check] if on else []
    result = []
    for inst, sect in settings.items():
        if not isinstance(sect, dict):
            raise ConfigError(f"{inst!r} must be in a section: [<name>]")
        sect = dict(sect)
        inst_on = _enabled(sect)
        check = cls(sect, instance=inst)
        if on and inst_on:
            result.append(check)
    return result


def load_checks(path: Path, script_timeout: float) -> tuple[list[Check], list[str]]:
    """Checks and scripts of the config at path, errors of broken ones."""
    load_all()
    checks: list[Check] = []
    errors = []
    try:
        check_safe(checks_dir(path))
        for p in sorted(checks_dir(path).glob("*.toml")):
            try:
                checks += build_checks(p.stem, read_toml(p))
            except (ConfigError, CheckError) as e:
                text = str(e)
                errors.append(text if text.startswith(str(p)) else f"{p}: {text}")
    except ConfigError as e:
        errors.append(str(e))
    try:
        check_safe(scripts_dir(path))
        for p, executable in candidates(scripts_dir(path)):
            if executable:
                try:
                    check_safe(p)
                    checks.append(Script(p, script_timeout))
                except ConfigError as e:
                    errors.append(str(e))
    except ConfigError as e:
        errors.append(str(e))
    return checks, errors


def load(path: Path) -> Config:
    data = read_toml(path)
    if "checks" in data:
        raise ConfigError(f"{path}: [checks] is not used since 0.3: 'okerr-agent enable CHECK' creates "
                          f"files in {checks_dir(path)}, move the settings there")
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise ConfigError(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")
    for key in ("url", "project"):
        if not data.get(key):
            raise ConfigError(f"{path}: '{key}' is required")
    try:
        timeout, script_timeout = (float(data.get(k, d)) for k, d in (("timeout", 10), ("script_timeout", 30)))
    except (TypeError, ValueError):
        raise ConfigError(f"{path}: timeout and script_timeout must be numbers (seconds)") from None
    checks, errors = load_checks(path, script_timeout)
    cfg = Config(path=path, url=str(data["url"]).rstrip("/"), project=str(data["project"]),
                 secret=str(data.get("secret", "")), prefix=str(data.get("prefix", "{hostname}:")),
                 policy=str(data.get("policy", "")), timeout=timeout, script_timeout=script_timeout,
                 checks=checks, errors=errors)
    if cfg.secret and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        cfg.warnings.append(f"{path} contains the secret and is readable by others: chmod 600 {path}")
    return cfg


# ---------- writing ----------

def toml_value(value) -> str:
    """JSON strings, numbers, booleans and lists of them are valid TOML."""
    return json.dumps(value, ensure_ascii=False)


def set_values(text: str, values: dict) -> str:
    """Change 'key = value' lines before the first section, the rest (comments) stays."""
    m = re.search(r"^\s*\[", text, re.M)
    head, tail = (text[:m.start()], text[m.start():]) if m else (text, "")
    for key, value in values.items():
        line = f"{key} = {toml_value(value)}"
        head, n = re.subn(rf"^[ \t]*{key}[ \t]*=.*$", lambda _: line, head, count=1, flags=re.M)
        if not n:
            head = head + ("" if not head or head.endswith("\n") else "\n") + line + "\n"
    return head + tail


def write(path: Path, text: str, mode: int = 0o644) -> None:
    """Atomic: a run at this moment sees the old file or the new one. An existing file keeps
    its mode, if it is stricter."""
    if path.exists():
        mode &= stat.S_IMODE(path.stat().st_mode)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def check_template(cls: type[Check]) -> str:
    """agent.d/<check>.toml with all parameters and their default values."""
    lines = [f"# {cls.description}", "enabled = true"]
    params = []
    for name, p in cls.params.items():
        params += ["", f"# {p.help}", f"{name} = {toml_value('' if p.default is None else p.default)}"]
    if cls.multi:  # an example: nothing to run until the user writes a section
        lines += ["", f"# One section for every {cls.name}:", "# [example]"]
        params = [f"# {line}" if line and not line.startswith("#") else line for line in params if line]
    return "\n".join(lines + params) + "\n"


def enable(path: Path, name: str) -> tuple[Path, bool]:
    """Create agent.d/<name>.toml, or set enabled = true in it. Returns (file, created)."""
    load_all()
    file = checks_dir(path) / f"{name}.toml"
    if file.exists():
        settings = read_toml(file)
        if settings.get("enabled", True) is not True:
            write(file, set_values(file.read_text(), {"enabled": True}))
        return file, False
    file.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    write(file, check_template(REGISTRY[name]))
    return file, True


def disable(path: Path, name: str) -> Path | None:
    """enabled = false; settings stay. None: there is no file, the check is not enabled."""
    file = checks_dir(path) / f"{name}.toml"
    if not file.exists():
        return None
    read_toml(file)
    write(file, set_values(file.read_text(), {"enabled": False}))
    return file
