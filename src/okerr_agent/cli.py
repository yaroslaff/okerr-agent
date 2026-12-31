"""okerr-agent: run host checks and report them to okerr core.

okerr-agent setup            connect this host to a project, run every hour
okerr-agent list             checks and scripts, which are enabled
okerr-agent enable CHECK     also 'disable'
okerr-agent show [CHECK]     run checks, print results (nothing is sent)
okerr-agent run [CHECK]      run checks and send results to the core
okerr-agent remove           stop running every hour
"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import random
import re
import secrets
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, systemd
from .check import REGISTRY, Context, safe_name
from .checks import load_all
from .client import SendError, join, ping, send
from .config import (DEFAULT_PATHS, ConfigError, check_safe, checks_dir, disable, enable, find_path,
                     hostname, load, load_checks, read_toml, scripts_dir, set_values, write)
from .runner import collect, select
from .scripts import candidates

EXIT_OK, EXIT_ERROR, EXIT_PARTIAL, EXIT_LOCKED = 0, 1, 2, 3

DEFAULT_URL = "https://dev.okerr.com"

OWN_TOKEN = re.compile(r"okt_[A-Za-z0-9_-]{40,}$")  # made by the agent, not by the web UI
WAIT_APPROVAL, WAIT_STEP = 600, 3  # seconds

TEMPLATE = """\
# okerr agent: connection. Checks: agent.d/, your scripts: scripts/
url = ""
# ID of the project
project = ""
# token of the project (keep this file private)
secret = ""
# names of indicators: <prefix><check>, e.g. web1:la. {hostname} and {fqdn} are replaced
prefix = ""

# policy for new indicators of the agent (default: "default" of the project)
# policy = "agent"
# time limits, seconds
# timeout = 10
# script_timeout = 30
"""


def lock_path() -> Path:
    if os.geteuid() == 0:  # not in /run/lock: anyone could create the file there first
        return Path("/run/okerr-agent.lock")
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if runtime and os.access(runtime, os.W_OK):
        return Path(runtime) / "okerr-agent.lock"
    return Path(tempfile.gettempdir()) / f"okerr-agent-{os.getuid()}.lock"


def acquire_lock():
    """Non-blocking exclusive lock: a previous run (e.g. hanging command) is still running -> None."""
    f = open(lock_path(), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def load_config(args):
    cfg = load(find_path(args.config))
    for w in cfg.warnings:
        print(f"warning: {w}", file=sys.stderr)
    for e in cfg.errors:
        print(f"error: {e}", file=sys.stderr)
    return cfg


# ---------- commands ----------

def cmd_list(args) -> int:
    load_all()
    try:
        path = find_path(args.config)
        checks, errors = load_checks(path, 0)
    except ConfigError as e:
        print(f"{e}\n", file=sys.stderr)
        path, checks, errors = None, [], []
    active = {c.name for c in checks if c.name in REGISTRY}
    for name in sorted(REGISTRY):
        cls = REGISTRY[name]
        print(f"{'+' if name in active else '-'} {name:10} {cls.description}")
        if args.verbose:
            for pname, p in cls.params.items():
                default = "required" if p.required else f"default {p.default!r}"
                print(f"{'':15}{pname} ({p.type.__name__}, {default}): {p.help}")
    if path:
        print(f"\nscripts in {scripts_dir(path)}:")
        scripts = candidates(scripts_dir(path))
        for p, executable in scripts:
            print(f"{'+' if executable else '-'} {p.name}" + ("" if executable else "  (not executable)"))
        if not scripts:
            print("  none")
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    return EXIT_PARTIAL if errors else EXIT_OK


def _change_checks(args, change) -> int:
    """enable / disable: the same change for every given name."""
    load_all()
    path = find_path(args.config)
    for name in args.checks:
        if name not in REGISTRY:
            script = scripts_dir(path) / name
            hint = (f"{script} is a script: chmod {'+x' if args.command.startswith('e') else '-x'} it"
                    if script.exists() else f"known: {', '.join(sorted(REGISTRY))}")
            raise ConfigError(f"no such check: {name} ({hint})")
    for name in args.checks:
        change(path, name)
    return EXIT_OK


def cmd_enable(args) -> int:
    def change(path, name):
        file, created = enable(path, name)
        print(f"{name}: enabled, settings: {file}")
        if created and REGISTRY[name].multi:
            print(f"  nothing to run yet: add a section to {file}")
    return _change_checks(args, change)


def cmd_disable(args) -> int:
    def change(path, name):
        file = disable(path, name)
        print(f"{name}: disabled (settings are kept in {file})" if file else f"{name}: was not enabled")
        if file:
            print("  delete its indicators in okerr, or they become ERR without updates")
    return _change_checks(args, change)


def cmd_show(args) -> int:
    cfg = load_config(args)
    ctx = Context(hostname=cfg.hostname, errors=list(cfg.errors))
    outcomes = list(collect(select(cfg.checks, args.checks), ctx))
    if args.json:
        print(json.dumps([{"check": o.check.label, "error": o.error,
                           "results": [{**r.__dict__, "name": cfg.full_name(r.name)} for r in o.results]}
                          for o in outcomes], indent=2))
    else:
        for o in outcomes:
            for r in o.results:
                print(f"{cfg.full_name(r.name):30} {r.value:>15}  {r.type:10} {r.details}")
            if o.error:
                print(f"error: {o.error}")
    return EXIT_PARTIAL if ctx.errors else EXIT_OK


def cmd_run(args) -> int:
    cfg = load_config(args)
    lock = acquire_lock()
    if lock is None:
        print(f"okerr-agent is already running (lock {lock_path()})", file=sys.stderr)
        return EXIT_LOCKED
    with lock:
        return run(cfg, args.checks, args.quiet)


def run(cfg, names=None, quiet=False) -> int:
    ctx = Context(hostname=cfg.hostname, errors=list(cfg.errors))
    failed = bool(ctx.errors)
    for o in collect(select(cfg.checks, names), ctx):
        if o.error:
            failed = True
            print(f"error: {o.error}", file=sys.stderr)
        for r in o.results:
            try:
                resp = send(cfg, r)
            except SendError as e:
                print(f"error: {e}", file=sys.stderr)
                if e.fatal:
                    print("error: nothing more was sent", file=sys.stderr)
                    return EXIT_PARTIAL
                failed = True
                ctx.errors.append(str(e))  # the 'agent' check is the last one and reports it
                continue
            if not quiet:
                note = ", created" if resp.get("created") else ""
                changed = f", status changed to {resp.get('status')}" if resp.get("changed") else ""
                print(f"{cfg.full_name(r.name)} = {r.value}: {resp.get('result')} (status {resp.get('status')}"
                      f"{changed}{note})")
    return EXIT_PARTIAL if failed else EXIT_OK


# ---------- setup ----------

def ask(question: str) -> str:
    if not sys.stdin.isatty():
        raise ConfigError(f"{question}: not given (see 'okerr-agent setup --help')")
    try:
        answer = input(f"{question}: ").strip()
    except EOFError:
        answer = ""
    if not answer:
        raise ConfigError("nothing was entered, nothing was changed")
    return answer


def executable() -> str:
    """Path of this program for systemd and cron (they have a short PATH)."""
    exe = os.path.abspath(sys.argv[0]) if os.sep in sys.argv[0] else shutil.which("okerr-agent")
    if not exe or not os.path.exists(exe):
        raise ConfigError("cannot find the path of okerr-agent")
    return exe


def check_prefix(prefix: str) -> str:
    fixed = re.sub(r"\{(hostname|fqdn)\}", "", prefix)
    if safe_name(fixed) != fixed:
        raise ConfigError(f"bad prefix {prefix!r} (allowed: A-Z a-z 0-9 _ . : -)")
    return prefix


def connect(url: str, project: str, given: str, old: str, prefix: str, old_prefix: str) -> tuple[str, str, str]:
    """(token, prefix, code): code of the request to connect, "" if the server knows the token.

    given: token from the command line, old: from the config. If neither works, the agent makes its
    own token and asks the project to accept it.
    """
    secret = given or old
    default = check_prefix(prefix or old_prefix or safe_name(hostname()) + ":")
    if secret:
        try:
            answer = ping(url, project, secret)
        except SendError as e:
            if given or e.code != 403:
                raise ConfigError(f"{e}. Nothing was changed") from None
        else:
            if answer.get("disabled"):
                print("warning: the project is disabled, okerr does not accept values", file=sys.stderr)
            only = answer.get("prefix") or ""
            result = prefix or old_prefix or only or default
            if result.replace("{hostname}", hostname()).startswith(only):
                return secret, check_prefix(result), ""
            if given:
                raise ConfigError(f"this token is only for the prefix {only}, not {result}: use -p {only}")
    if not OWN_TOKEN.match(old) or (prefix and prefix != old_prefix):
        old = "okt_" + secrets.token_urlsafe(32)
    if not default.endswith(":"):  # the server gives rights for a whole branch of names
        default += ":"
    try:
        answer = join(url, project, old, default.replace("{hostname}", hostname()).replace("{fqdn}", socket.getfqdn()))
    except SendError as e:
        raise ConfigError(f"{e}. Nothing was changed") from None
    return old, default, "" if answer.get("status") == "approved" else str(answer.get("code"))


def wait_approval(url: str, project: str, secret: str, code: str, no_wait: bool) -> bool:
    """False: not approved yet. The hourly run goes on trying, nothing has to be done here again."""
    print(f"Approve this server in the web UI: {url}/projects, Agents. The code must be the same: {code}\n"
          "No request there? Check the project ID. A request is kept for a day, then run setup again.")
    if no_wait or not sys.stdin.isatty():
        return False
    print("Waiting for approval... (Ctrl+C: do not wait, values will be sent by the hourly run)", flush=True)
    end = time.monotonic() + WAIT_APPROVAL
    try:
        while time.monotonic() < end:
            time.sleep(WAIT_STEP)
            try:
                ping(url, project, secret)
            except SendError as e:
                if e.code == 403 and "waiting" not in str(e):
                    raise ConfigError("the request was rejected in the web UI") from None
                continue
            print("approved\n")
            return True
        print("not approved yet")
    except KeyboardInterrupt:
        print()
    return False


def cmd_setup(args) -> int:
    """Nothing is written until the server confirms the project and the token, or accepts the request."""
    root = os.geteuid() == 0
    explicit = args.config or os.environ.get("OKERR_AGENT_CONFIG")
    path = Path(explicit).expanduser() if explicit else DEFAULT_PATHS[0 if root else 1]
    old = read_toml(path) if path.exists() else {}
    if "checks" in old:
        load(path)  # explains what to do with the old config
    exe = executable()
    use_systemd = root and not explicit and systemd.available()
    if use_systemd:
        try:
            check_safe(Path(exe))
        except ConfigError as e:
            raise ConfigError(f"{e}. Install the agent for the whole system: pipx install --global") from None

    url = (args.url or old.get("url") or DEFAULT_URL).rstrip("/")
    project = args.id or old.get("project") or ask("Project ID")
    if re.match(r"http://(?!127\.|localhost|\[::1\])", url):
        print("warning: http, the token is sent without encryption", file=sys.stderr)
    secret, prefix, request = connect(url, project, args.secret, old.get("secret", ""),
                                      args.prefix or "", old.get("prefix", ""))

    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    values = {"url": url, "project": project, "secret": secret, "prefix": prefix}
    write(path, set_values(path.read_text() if old else TEMPLATE, values), 0o600)
    print(f"{'updated' if old else 'created'} {path}: project {project}, indicators {prefix}...")
    load_all()
    for name, cls in sorted(REGISTRY.items()):
        if cls.default and not (checks_dir(path) / f"{name}.toml").exists():
            enable(path, name)
    scripts_dir(path).mkdir(mode=0o755, exist_ok=True)
    print(f"checks: {checks_dir(path)}, your scripts: {scripts_dir(path)}\n")

    approved = not request or wait_approval(url, project, secret, request, args.no_wait)
    code = EXIT_OK
    if approved:
        args.config, args.checks, args.quiet = str(path), None, False
        code = cmd_run(args)
        print()
    if use_systemd:
        systemd.install(exe)
        print(f"runs every hour: {systemd.TIMER} (systemctl list-timers okerr-agent)")
    else:
        option = f" -c {path}" if explicit else ""
        print("to run it every hour add to crontab:")
        print(f"{random.randrange(60)} * * * * {exe} run -q{option}")
    return code


def cmd_remove(args) -> int:
    if os.geteuid() != 0:
        raise ConfigError("run it as root (without root there is no timer, only your crontab)")
    print(f"{systemd.TIMER} is removed" if systemd.remove() else "there is no timer")
    print(f"kept: {DEFAULT_PATHS[0].parent}. Delete the indicators in okerr, or they become ERR without updates")
    return EXIT_OK


# ---------- main ----------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", help="config file (default: $OKERR_AGENT_CONFIG, "
                        + ", ".join(str(p) for p in DEFAULT_PATHS) + ")")
    common.add_argument("-v", "--verbose", action="store_true", help="debug output")

    p = argparse.ArgumentParser(prog="okerr-agent", description="okerr agent: host checks for okerr core")
    p.add_argument("-V", "--version", action="version", version=f"okerr-agent {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    c = sub.add_parser("list", aliases=["l", "ls"], parents=[common],
                       help="checks and scripts: + enabled, - disabled (-v: parameters)")
    c.set_defaults(func=cmd_list)

    for name, alias, func, text in (
            ("enable", "en", cmd_enable, "turn checks on: creates files with their settings"),
            ("disable", "dis", cmd_disable, "turn checks off, settings are kept")):
        c = sub.add_parser(name, aliases=[alias], parents=[common], help=text)
        c.add_argument("checks", nargs="+", metavar="CHECK")
        c.set_defaults(func=func)

    c = sub.add_parser("show", aliases=["s"], parents=[common], help="run checks and print results, do not send")
    c.add_argument("checks", nargs="*", metavar="CHECK", help="only these (e.g. df, run.nginx, name of a script)")
    c.add_argument("--json", action="store_true", help="JSON output")
    c.set_defaults(func=cmd_show)

    c = sub.add_parser("run", aliases=["r"], parents=[common], help="run checks and send results")
    c.add_argument("checks", nargs="*", metavar="CHECK", help="only these (e.g. df, run.nginx, name of a script)")
    c.add_argument("-q", "--quiet", action="store_true", help="print only errors (for cron)")
    c.set_defaults(func=cmd_run)

    c = sub.add_parser("setup", parents=[common],
                       help="connect this host to a project, run every hour; again: change only what is given")
    c.add_argument("-i", "--id", metavar="TEXTID", help="project ID (default: asks)")
    c.add_argument("-s", "--secret", metavar="TOKEN", help="token from the web UI; default: makes its own, approve the server in the web UI")
    c.add_argument("--no-wait", action="store_true", help="do not wait for approval")
    c.add_argument("-p", "--prefix", help="prefix of indicators (default: 'HOSTNAME:')")
    c.add_argument("--url", help=f"okerr server (default {DEFAULT_URL})")
    c.set_defaults(func=cmd_setup)

    c = sub.add_parser("remove", parents=[common], help="stop running every hour (before pipx uninstall)")
    c.set_defaults(func=cmd_remove)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s: %(message)s")
    try:
        return args.func(args)
    except (ConfigError, OSError) as e:
        logging.debug("failed", exc_info=True)
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
