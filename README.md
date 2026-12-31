# okerr agent

Small Linux client for [okerr](https://dev.okerr.com) monitoring: every hour it checks the
host (disk usage, load, memory, reboots) and runs your own scripts, then sends the results.
No process between the runs. Python 3.9+, no dependencies (`tomli` on Python before 3.11).

## Install

```sh
sudo pipx install --global git+https://github.com/yaroslaff/okerr-agent
sudo okerr-agent setup
```

`setup` asks the project ID (web UI: Projects, "Agents"; or `-i ID`), sends a request to the project and shows a code.
Approve the request with the same code in the web UI. Then the agent sends the first results and starts a systemd timer.
Indicators appear in okerr by themselves: `web1:la`, `web1:df:root`, ... The server may send values only
for its own prefix (`web1:`).

For scripts: with a token from the web UI (`setup -i ID -s TOKEN`) no approval is needed.

pipx before 1.5 (Ubuntu 22.04 and 24.04, Debian 12) has no `--global`, the same for it:

```sh
sudo PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install git+https://github.com/yaroslaff/okerr-agent
```

Python older than 3.9 (Ubuntu 20.04): `uv` brings its own Python:

```sh
sudo UV_TOOL_DIR=/opt/uv/tools UV_TOOL_BIN_DIR=/usr/local/bin UV_PYTHON_INSTALL_DIR=/opt/uv/python \
  uv tool install --managed-python --python 3.12 git+https://github.com/yaroslaff/okerr-agent
```

## Checks

```sh
okerr-agent list                     # what is enabled
sudo okerr-agent enable ip           # creates /etc/okerr/agent.d/ip.toml with all settings
sudo okerr-agent disable la          # settings are kept
sudo okerr-agent show                # run now, print, send nothing
```

Limits (e.g. disk usage 85%) are changed in okerr, not here.

## Your scripts

Put an executable file (or a symlink) into `/etc/okerr/scripts/`. Exit code 0 is OK:

```sh
#!/bin/sh
systemctl is-active nginx
```

or print a number, with an initial limit:

```sh
#!/bin/sh
echo "VALUE: $(find /var/spool/postfix/deferred -type f | wc -l)"
echo "MAX: 100"
```

The indicator is `web1:<file name>`. Try it: `sudo okerr-agent show mailq`. One script may
give several indicators, see [doc/agent.md](doc/agent.md).

## Remove

```sh
sudo okerr-agent remove              # stops the timer; /etc/okerr stays
sudo pipx uninstall --global okerr-agent
```

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```
