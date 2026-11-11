# okerr agent

Small Linux client for okerr: runs basic host checks (disk usage, load average,
commands) and reports them to okerr core as passive indicators. No dependencies
(Python 3.11+ standard library only).

## Install

```sh
pipx install okerr-agent              # or from a checkout: pipx install ./agent
okerr-agent setup --url https://okerr.example.com --project myproj --secret S
okerr-agent show                      # what would be sent
okerr-agent run                       # send once
crontab -e                            # */5 * * * * /path/to/okerr-agent run -q
```

System wide (config in `/etc/okerr/agent.toml`): `sudo pipx install --global okerr-agent`
(pipx >= 1.5), `sudo okerr-agent setup ...`, cron line in `/etc/cron.d/okerr-agent`.

## What it sends

Indicators `<hostname>:<check>`, e.g. `web1:df:root`, `web1:la`, `web1:run:nginx`,
`web1:agent`. They are created automatically on the first run with built-in initial
limits (e.g. disk usage `max=85`); limits, period, retries are then managed in the core.

Documentation: [doc/agent.md](doc/agent.md)

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

Cheatsheet (all components): `~/repo/okerr/core/doc/cheatsheet.md`.
