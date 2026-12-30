"""systemd timer: 'okerr-agent run' every hour. No process between the runs."""

from __future__ import annotations

import subprocess
from pathlib import Path

UNIT_DIR = Path("/etc/systemd/system")
SERVICE, TIMER = "okerr-agent.service", "okerr-agent.timer"

UNITS = {
    SERVICE: """\
[Unit]
Description=okerr agent: send checks of this host to okerr
Documentation=https://github.com/yaroslaff/okerr-agent
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart={exe} run -q
# 2: some checks failed, 3: the previous run is still working; okerr shows it itself
SuccessExitStatus=2 3
TimeoutStartSec=50min
Nice=10
""",
    TIMER: """\
[Unit]
Description=okerr agent every hour

[Timer]
# from the boot, not at :00: hosts do not send at the same moment
OnBootSec=2min
OnUnitActiveSec=1h

[Install]
WantedBy=timers.target
""",
}


def available() -> bool:
    return Path("/run/systemd/system").is_dir()


def systemctl(*args: str) -> None:
    p = subprocess.run(["systemctl", *args], capture_output=True, text=True)
    if p.returncode:
        raise OSError(f"systemctl {' '.join(args)}: {p.stderr.strip() or p.returncode}")


def install(exe: str) -> bool:
    """Create or update the units and start the timer. Returns True if something was written."""
    written = False
    for name, text in UNITS.items():
        path, text = UNIT_DIR / name, text.replace("{exe}", exe)
        if not path.exists() or path.read_text() != text:
            path.write_text(text)
            path.chmod(0o644)
            written = True
    if written:
        systemctl("daemon-reload")
    systemctl("enable", "--now", TIMER)
    return written


def remove() -> bool:
    """Stop the timer, delete the units. False: they were not there."""
    paths = [p for p in (UNIT_DIR / name for name in UNITS) if p.exists()]
    if not paths:
        return False
    if available():
        systemctl("disable", "--now", TIMER)
    for p in paths:
        p.unlink()
    if available():
        systemctl("daemon-reload")
    return True
