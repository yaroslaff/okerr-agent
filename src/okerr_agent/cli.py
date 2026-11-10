"""okerr-agent: run host checks and report them to okerr core.

okerr-agent list            available checks and their parameters
okerr-agent show [CHECK]    run checks, print results (nothing is sent)
okerr-agent run [CHECK]     run checks and send results to the core
okerr-agent setup           create config template
"""

import argparse
import fcntl
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

from . import __version__
from .check import REGISTRY
from .checks import load_all
from .client import SendError, send
from .config import DEFAULT_PATHS, ConfigError, find_path, load
from .runner import collect, select

EXIT_OK, EXIT_ERROR, EXIT_PARTIAL, EXIT_LOCKED = 0, 1, 2, 3

TEMPLATE = """\
# okerr agent configuration. Docs: okerr/agent/doc/agent.md
url = "{url}"
project = "{project}"
# secret of the policy / indicators (empty if not set in the core)
secret = "{secret}"
# indicator names: <prefix><check name>, e.g. myhost:df:root. {{hostname}}, {{fqdn}}
prefix = "{{hostname}}:"
# policy for indicators created by the agent (empty: core default). Its period should
# match how often the agent runs (e.g. period 5m for cron every 5 minutes).
# policy = "agent"

# A check is enabled if its section exists ("enabled = false" disables it).
# Limits (e.g. max disk usage) are not set here: the agent sends built-in initial
# limits once, then they are tuned in the core.

[checks.agent]

[checks.df]
# mounts = ["/", "/var"]          # only these (default: all real filesystems)

[checks.la]
# period = 5                      # 1, 5 or 15 minutes

# external IP from a third party service (a change is notified)
[checks.ip]
enabled = false
# url = "https://checkip.amazonaws.com"
# proxy = false                   # ignore http(s)_proxy: the service must see our own address

# [checks.run.nginx]
# command = "systemctl is-active --quiet nginx"
# timeout = 30
"""


def lock_path() -> Path:
    for d in ("/run/lock", os.environ.get("XDG_RUNTIME_DIR", "")):
        if d and os.access(d, os.W_OK):
            return Path(d) / "okerr-agent.lock"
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
    return cfg


# ---------- commands ----------

def cmd_list(args) -> int:
    load_all()
    for name in sorted(REGISTRY):
        cls = REGISTRY[name]
        inst = f"  [checks.{name}.<instance>]" if cls.multi else f"  [checks.{name}]"
        inst += "  (enabled = false to disable)"
        print(f"{name:8} {cls.description}")
        print(f"{'':8}{inst}")
        for pname, p in cls.params.items():
            default = "required" if p.required else f"default {p.default!r}"
            print(f"{'':10}{pname} ({p.type.__name__}, {default}): {p.help}")
    return EXIT_OK


def cmd_show(args) -> int:
    cfg = load_config(args)
    outcomes = collect(select(cfg.checks, args.checks), cfg.hostname)
    if args.json:
        print(json.dumps([{"check": o.check.label, "error": o.error,
                           "results": [{**r.__dict__, "name": cfg.full_name(r.name)} for r in o.results]}
                          for o in outcomes], indent=2))
    else:
        for o in outcomes:
            if o.error:
                print(f"{o.check.label:12} ERROR {o.error}")
            for r in o.results:
                print(f"{cfg.full_name(r.name):30} {r.value:>15}  {r.type:10} {r.details}")
    return EXIT_PARTIAL if any(o.error for o in outcomes) else EXIT_OK


def cmd_run(args) -> int:
    cfg = load_config(args)
    lock = acquire_lock()
    if lock is None:
        print(f"okerr-agent is already running (lock {lock_path()})", file=sys.stderr)
        return EXIT_LOCKED
    failed = False
    unreachable = ""
    with lock:
        for o in collect(select(cfg.checks, args.checks), cfg.hostname):
            if o.error:
                failed = True
                print(f"error: {o.error}", file=sys.stderr)
            for r in o.results:
                name = cfg.full_name(r.name)
                if unreachable:
                    continue
                try:
                    resp = send(cfg, r)
                except SendError as e:
                    failed = True
                    print(f"error: {e}", file=sys.stderr)
                    if e.fatal:
                        unreachable = str(e)
                    continue
                if not args.quiet:
                    note = ", created" if resp.get("created") else ""
                    changed = f", status changed to {resp.get('status')}" if resp.get("changed") else ""
                    print(f"{name} = {r.value}: {resp.get('result')} (status {resp.get('status')}"
                          f"{changed}{note})")
    if unreachable:
        print("error: nothing more was sent", file=sys.stderr)
    return EXIT_PARTIAL if failed else EXIT_OK


def cmd_setup(args) -> int:
    path = Path(args.config).expanduser() if args.config else (
        DEFAULT_PATHS[0] if os.geteuid() == 0 else DEFAULT_PATHS[1])
    if path.exists() and not args.force:
        print(f"error: {path} exists (use --force to overwrite)", file=sys.stderr)
        return EXIT_ERROR
    path.parent.mkdir(parents=True, exist_ok=True)
    text = TEMPLATE.format(url=args.url, project=args.project, secret=args.secret)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # contains the secret
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)
    print(f"created {path}")
    print("check it:   okerr-agent show")
    print("send once:  okerr-agent run")
    # absolute path: cron has a short PATH (pipx installs to ~/.local/bin or /usr/local/bin)
    exe = shutil.which("okerr-agent") or os.path.abspath(sys.argv[0])
    print("schedule (crontab -e, or /etc/cron.d/okerr-agent with a user field):")
    print(f"  */5 * * * * {exe} run -q")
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

    c = sub.add_parser("list", aliases=["l", "ls"], parents=[common], help="available checks")
    c.set_defaults(func=cmd_list)

    c = sub.add_parser("show", aliases=["s"], parents=[common], help="run checks and print results, do not send")
    c.add_argument("checks", nargs="*", metavar="CHECK", help="only these (e.g. df, run.nginx)")
    c.add_argument("--json", action="store_true", help="JSON output")
    c.set_defaults(func=cmd_show)

    c = sub.add_parser("run", aliases=["r"], parents=[common], help="run checks and send results")
    c.add_argument("checks", nargs="*", metavar="CHECK", help="only these (e.g. df, run.nginx)")
    c.add_argument("-q", "--quiet", action="store_true", help="print only errors (for cron)")
    c.set_defaults(func=cmd_run)

    c = sub.add_parser("setup", parents=[common], help="create config template")
    c.add_argument("--url", default="http://127.0.0.1:8000", help="core API URL")
    c.add_argument("--project", default="myproject", help="project textid")
    c.add_argument("--secret", default="", help="secret")
    c.add_argument("-f", "--force", action="store_true", help="overwrite existing config")
    c.set_defaults(func=cmd_setup)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s: %(message)s")
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
