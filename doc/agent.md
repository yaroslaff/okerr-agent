# okerr agent

## How it works
`okerr-agent run` is a one-shot run (from cron): read config, run enabled checks, send
every value to the core (`POST /api/update/{project}/{prefix}{name}`, core doc/api.md),
exit. There is no daemon: if the agent stops running, the core notices it because the
indicators stop updating and expire (`period + patience`), `<host>:agent` first.

Run frequency and the policy period belong together: with cron every 5 minutes use a
policy like `agent` (period 5m, patience 5m) to notice a dead agent quickly; the core
`default` policy (1h) works too, just slower. Set `policy = "agent"` in the config (used
when indicators are created).

Retries of passive indicators in the core are time based (core doc/data-model.md), so
running the agent more often than planned does not confirm errors faster.

Safety:
- one check failing (exception, bad data) does not stop the others; failed checks are
  reported by the `agent` indicator (ERR with the errors in details) and on stderr;
- core not reachable: one error, nothing more is sent in this run (no timeout per indicator);
- a lock (`/run/lock/okerr-agent.lock`, or `$XDG_RUNTIME_DIR`, or `/tmp/okerr-agent-<uid>.lock`)
  prevents parallel runs: if the previous run still works (e.g. a hanging command), the
  new one exits with code 3;
- timeouts: HTTP `timeout` (10 s), `run` command `timeout` (30 s).
- HTTP proxy settings (`http_proxy`, `https_proxy`, `no_proxy`) are honoured.

## Commands
| Command | Description |
|---|---|
| `okerr-agent list` (`l`) | available checks and their parameters |
| `okerr-agent show [CHECK...]` (`s`) | run checks, print results, send nothing (`--json`) |
| `okerr-agent run [CHECK...]` (`r`) | run checks and send (`-q`: only errors, for cron) |
| `okerr-agent setup` | create config (`--url`, `--project`, `--secret`, `-f`), mode 600 |

`CHECK`: check name (`df`, `run` = all instances) or instance (`run.nginx`).
Options: `-c CONFIG`, `-v` (debug). Exit codes: 0 ok, 1 config error, 2 some checks or
sends failed, 3 another run is in progress.

## Config
TOML. Search order: `-c`, `$OKERR_AGENT_CONFIG`, `/etc/okerr/agent.toml`,
`~/.config/okerr/agent.toml`. Contains the secret: keep it mode 600 (the agent warns).

```toml
url = "https://okerr.example.com"   # core API
project = "myproj"
secret = ""                         # policy / indicator secret, empty if not set
prefix = "{hostname}:"              # {hostname} (short), {fqdn}
policy = ""                         # for autocreated indicators, "" = core default
timeout = 10                        # HTTP timeout, s

[checks.agent]                      # a check is enabled if its section exists
[checks.df]
[checks.la]
enabled = false                     # ... unless it has enabled = false
[checks.run.nginx]                  # checks with instances: [checks.<check>.<instance>]
command = "systemctl is-active --quiet nginx"
```

Enable / disable a check: add / remove its section, or set `enabled = false` (keeps its
settings; for `[checks.run]` disables all instances, for `[checks.run.<instance>]` one).
Settings of disabled checks are still validated. When a check is disabled for good,
delete its indicators in the core (or set maintenance), otherwise they expire and
become ERR.

The config has no limits (`max = 90` is rejected): limits are evaluated by the core.

## Checks
| Check | Indicators | Type | Initial limit | Parameters |
|---|---|---|---|---|
| `agent` | `agent` | heartbeat: OK, or ERR if a check failed | - | - |
| `df` | `df:<mount>` (`/` -> `root`, `/var/log` -> `var-log`) | numerical, % used (like df(1)), details: used / total / free | `max=85` | `mounts` (only these), `ignore_mount`, `ignore_device` (regex) |
| `la` | `la` | numerical, load average | `max` = number of CPUs | `period` (1, 5, 15; default 5) |
| `run` | `run:<instance>` | heartbeat: exit code 0 -> OK, else ERR with exit code and first output line; timeout -> ERR | - | `command` (required, shell), `timeout` (30) |
| `ip` | `ip` | string, external IP; `dynamic`: a new value is notified (`value` event), status stays OK | `dynamic=true` | `url` (default `https://checkip.amazonaws.com`), `timeout` (10), `proxy` (true; false: ignore proxy environment) |

`ip` asks a third party service (one GET, User-Agent `okerr-agent/<version>`); the answer
must be an IP address. Through an HTTP proxy (`https_proxy`) the service sees the proxy's
address: set `proxy = false` to connect directly (only this check; sending to the core
still honours the proxy settings). To get an ERR instead of a notification on change, switch the indicator in the
core to `autoinit` (reference = first IP). It is disabled in the `setup` template.

`df` reports real filesystems only (block devices `/dev/...`, not loop devices, not
`/snap`, `/run`, `/sys`, `/proc`, `/dev`), one per device (bind mounts once).

Planned: `mem`, `uptime` (reboot: numerical `diffmin=0`), `opentcp` (listening ports:
string with autoinit), `backups`, `dirsize`, `traffic`.

## Writing a check
One file `src/okerr_agent/checks/<name>.py`:

```python
from ..check import Check, Context, Param, Result, register

@register
class Mem(Check):
    name = "mem"
    description = "Available memory, %"
    params = {"include_swap": Param(bool, False, "count swap as memory")}  # local settings only

    def run(self, ctx: Context) -> list[Result]:
        avail = ...
        return [Result(name="mem", value=f"{avail:.1f}", type="numerical",
                       details="1.2G of 8G available", description="Available memory, %",
                       params={"min": 10})]     # initial limit, sent only on autocreate
```

- `params`: typed parameters (`int`, `float`, `str`, `bool`, `list`), validated with
  defaults; unknown keys in the config are errors.
- `multi = True`: several instances (`[checks.<name>.<instance>]`, `self.instance`).
- `last = True`: run after the others (`ctx.errors`, `ctx.checks_run`).
- Raise `CheckError` (or any exception) if the check cannot produce a result.
- `Result.name` is relative (prefix is added); use `safe_name()` for parts from the system.
- Modules in `checks/` are loaded automatically. Add tests in `tests/test_checks.py`.
