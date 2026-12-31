# okerr agent

## How it works
`okerr-agent run` is a one-shot run, started every hour by a systemd timer: read the config,
run enabled checks and scripts, send every value to the core (`POST /api/update/{project}/{prefix}{name}`,
core doc/api.md), exit. If the agent stops running, the core notices it: the indicators
expire after `period + patience` of their policy (default: 1 hour + 20 minutes).

- One check failing (exception, bad data, broken settings, value refused by the core) does not
  stop the others: the indicator `agent` becomes ERR with the reason, also on stderr
  (`journalctl -u okerr-agent`).
- Core not reachable: one error, nothing more is sent in this run.
- A lock prevents parallel runs (exit code 3). Time limits: HTTP 10 s, a script 30 s; a
  command is killed together with its children.
- HTTP proxy settings (`http_proxy`, `https_proxy`, `no_proxy`) are honoured. For the timer:
  `systemctl edit okerr-agent.service`, `[Service]`, `Environment=https_proxy=...`.
- Redirects are not followed: the token would go to another server.

## Commands
| Command | Description |
|---|---|
| `okerr-agent setup [-i ID] [-s TOKEN] [-p PREFIX] [--url URL] [--no-wait]` | connect the host to a project, see below |
| `okerr-agent list` (`l`) | checks and scripts: `+` enabled, `-` disabled; `-v`: parameters |
| `okerr-agent enable CHECK...` (`en`) | create `agent.d/<check>.toml` with all settings and their defaults, or turn it on again |
| `okerr-agent disable CHECK...` (`dis`) | `enabled = false` in its file, settings are kept |
| `okerr-agent show [NAME...]` (`s`) | run, print results, send nothing (`--json`) |
| `okerr-agent run [NAME...]` (`r`) | run and send (`-q`: only errors) |
| `okerr-agent remove` | stop the timer, delete its units; `/etc/okerr` stays |

`NAME`: a check (`df`; `run`: all its commands), one command (`run.nginx`) or a script (`mailq`).
Options: `-c CONFIG`, `-v` (debug). Exit codes: 0 ok, 1 config error, 2 some checks or
sends failed, 3 another run is in progress.

### setup
1. Asks the project ID, if it is neither given nor in the config.
2. A token given (`-s`) or in the config: checks it, `GET /api/ping/{project}`. Without a token that works the
   agent makes its own one and sends a request, `POST /api/join/{project}`: it shows a code, the owner of the project
   approves the request with this code in the web UI (Projects, "Agents"). The token is good only for the prefix of this
   server. Refused: nothing is changed.
3. Writes `agent.toml`, enables the default checks that have no file yet, creates `scripts/`.
4. Waits for approval up to 10 minutes (not with `--no-wait` or without a terminal) and sends the first results.
   Approved later: they come with the hourly run. A request is kept for a day; `setup` again repeats it with the same code.
5. root: creates and starts `okerr-agent.timer` (2 minutes after boot, then every hour).
   Without root, without systemd or with `-c`: prints a line for crontab.

Run again, it changes only what is given (`setup -p db1:`), everything else and comments stay. Another prefix needs a new
request, if the token is not good for it. `-s` stays in the shell history.

The prefix is `<short host name>:`, saved in the config: a renamed host keeps its indicators.
A token with a prefix (for a server that is not trusted) sets this prefix.

## Files
`/etc/okerr/` (without root: `~/.config/okerr/`; `$OKERR_AGENT_CONFIG` or `-c`: next to that file):

| | |
|---|---|
| `agent.toml` | `url`, `project`, `secret` (token), `prefix`; optional `policy` (for new indicators), `timeout`, `script_timeout`. Mode 600 |
| `agent.d/<check>.toml` | settings of a check. No file or `enabled = false`: it does not run |
| `scripts/` | executable files of the user |

For images that are cloned: `prefix = "{hostname}:"` (or `{fqdn}`) is computed at every run.

The agent runs as root, so it refuses files and scripts (targets of symlinks too) that do not
belong to root or that others can change.

When a check is disabled for good, delete its indicators in okerr, otherwise they expire and
become ERR.

There are no limits here (`max = 90` is rejected): they are evaluated and changed in the core.

## Checks
`+`: enabled by `setup`.

| Check | Indicators | Type | Initial limit | Parameters |
|---|---|---|---|---|
| `agent` + | `agent` | heartbeat: OK, or ERR if something failed | - | - |
| `df` + | `df:<mount>` (`/` -> `root`, `/var/log` -> `var-log`) | numerical, % used (like df(1)) | `max=85` | `mounts` (only these), `ignore_mount`, `ignore_device` (regex) |
| `la` + | `la` | numerical, load average; all three are in details | `max` = number of CPUs | `period` (1, 5, 15 minutes; default 15) |
| `mem` + | `mem` | numerical, % of memory available; swap in details | `min=10` | - |
| `uptime` + | `uptime` | numerical, seconds since boot. After a reboot: ERR until the next run | `diffmin=0` | - |
| `ip` | `ip` | string, external IP; `dynamic`: a new value is notified, status stays OK | `dynamic=true` | `url` (default `https://checkip.amazonaws.com`), `timeout` (10), `proxy` (true; false: ignore proxy environment) |
| `run` | `run:<name>` | heartbeat: exit code 0 -> OK, else ERR; timeout -> ERR | - | sections `[<name>]`: `command` (shell), `timeout` (30) |

`df` reports real filesystems only (block devices `/dev/...`, not loop devices, not
`/snap`, `/run`, `/sys`, `/proc`, `/dev`), one per device (bind mounts once).

`ip` asks a third party service (one GET); through a proxy it sees the proxy's address: set
`proxy = false`. To get an ERR on change, switch the indicator in the core to `autoinit`.

Planned: `files`, `dirsize`, `backups` (size and age), `ports` (listening), `traffic`.

## Scripts
Every executable file or symlink in `scripts/` runs with the checks (`chmod -x` turns it off; hidden
files and `*~` are skipped). No arguments, no input. The name of a built-in check is refused.

**Simple**: exit code 0 is OK, another one is ERR, the first line of the output goes to details.
The indicator is `<prefix><file name>`.

**With values**: the output has a line `VALUE:`, `STATUS:` or `NAME:`. One block of lines is one
indicator, blocks are separated by empty lines:

```
NAME: raid:md0
STATUS: OK
DETAILS: 2 of 2 disks

NAME: md1
VALUE: 98.5
MIN: 90
```

| Line | |
|---|---|
| `NAME` | full name after the prefix, may have `:`; default: file name. Not used by another check |
| `VALUE` | a number: numerical indicator; other text: string, the first value becomes the right one |
| `STATUS` | `OK` or `ERR`: heartbeat. One of `VALUE` and `STATUS` is required |
| `DETAILS` | text about the value |
| `MIN`, `MAX`, `DIFFMIN`, `DIFFMAX` | number: limits |
| `AUTOINIT`, `DYNAMIC` | string: `DYNAMIC: on` - a change is notified, status stays OK |
| `DESCRIPTION` | of the indicator |

Limits, `DYNAMIC` and `DESCRIPTION` are used only when the indicator is created, then they are
changed in okerr. A wrong line, a timeout, or an exit code other than 0 after values: `agent`
becomes ERR; good values are sent anyway.

Example, SQL (PostgreSQL):
```sh
#!/bin/sh
echo "VALUE: $(runuser -u postgres -- psql -Atc 'select count(*) from pg_stat_activity')"
echo "MAX: 90"
```

## Writing a check
One file `src/okerr_agent/checks/<name>.py` (for one host a script is simpler):

```python
from ..check import Check, Context, Param, Result, register

@register
class Mem(Check):
    name = "mem"
    description = "Available memory, %"
    default = True                   # enabled by setup
    params = {"include_swap": Param(bool, False, "count swap as memory")}  # local settings only

    def run(self, ctx: Context) -> list[Result]:
        avail = ...
        return [Result(name="mem", value=f"{avail:.1f}", type="numerical",
                       details="1.2G of 8G available", description="Available memory, %",
                       params={"min": 10})]     # initial limit, sent only on autocreate
```

- `params`: typed parameters (`int`, `float`, `str`, `bool`, `list`), validated with
  defaults; unknown keys in the config are errors.
- `multi = True`: several instances (sections of `<name>.toml`, `self.instance`).
- `last = True`: run after the others (`ctx.errors`, `ctx.checks_run`).
- Raise `CheckError` (or any exception) if the check cannot produce a result, `PartialError`
  to send some results and report an error.
- `Result.name` is relative (prefix is added); use `safe_name()` for parts from the system.
- Modules in `checks/` are loaded automatically. Add tests in `tests/test_checks.py`.
