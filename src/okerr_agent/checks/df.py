"""df: disk usage per mounted filesystem, %."""

import os
import re

from ..check import Check, CheckError, Context, Param, Result, register, safe_name

INITIAL_MAX = 85  # % used; initial limit for the core, tuned there afterwards


def human(n: float) -> str:
    for unit in ("B", "K", "M", "G", "T", "P"):
        if abs(n) < 1024 or unit == "P":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return str(n)


def mount_name(mountpoint: str) -> str:
    """/ -> root, /var/log -> var-log"""
    if mountpoint == "/":
        return "root"
    return safe_name(mountpoint.strip("/").replace("/", "-"))


def unescape(s: str) -> str:
    """/proc/mounts escapes space, tab, newline, backslash as octal (\\040)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def read_mounts(path: str = "/proc/mounts") -> list[tuple[str, str, str]]:
    """[(device, mountpoint, fstype)]"""
    result = []
    with open(path) as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 3:
                result.append((unescape(parts[0]), unescape(parts[1]), parts[2]))
    return result


@register
class Df(Check):
    name = "df"
    description = "Disk usage of mounted filesystems, % (one indicator per filesystem)"
    default = True
    params = {
        "mounts": Param(list, [], "only these mount points (empty: all real filesystems)"),
        "ignore_mount": Param(str, r"^/(snap|run|sys|proc|dev)(/|$)", "skip mount points matching regex"),
        "ignore_device": Param(str, r"^/dev/loop", "skip devices matching regex"),
    }

    def filesystems(self, mounts_file: str = "/proc/mounts") -> list[str]:
        only = self.cfg["mounts"]
        ign_mount = re.compile(self.cfg["ignore_mount"]) if self.cfg["ignore_mount"] else None
        ign_dev = re.compile(self.cfg["ignore_device"]) if self.cfg["ignore_device"] else None
        seen_dev = set()
        result = []
        for dev, mp, _fstype in read_mounts(mounts_file):
            if only:
                if mp in only and mp not in result:
                    result.append(mp)
                continue
            # real filesystems only: backed by a block device
            if not dev.startswith("/dev/"):
                continue
            if ign_dev and ign_dev.search(dev):
                continue
            if ign_mount and ign_mount.search(mp):
                continue
            if os.path.isfile(mp):  # containers: /etc/hostname and others are mounted files
                continue
            if dev in seen_dev:  # bind mounts / btrfs subvolumes: report a device once
                continue
            seen_dev.add(dev)
            result.append(mp)
        if only:
            missing = [m for m in only if m not in result]
            if missing:
                raise CheckError(f"not mounted: {', '.join(missing)}")
        return result

    def run(self, ctx: Context) -> list[Result]:
        results = []
        for mp in self.filesystems():
            st = os.statvfs(mp)
            total = st.f_blocks * st.f_frsize
            free = st.f_bavail * st.f_frsize          # available to non-root
            used = (st.f_blocks - st.f_bfree) * st.f_frsize
            if total == 0:
                continue
            pct = used * 100 / (used + free) if used + free else 0.0  # like df(1)
            results.append(Result(
                name=f"df:{mount_name(mp)}", value=f"{pct:.1f}", type="numerical",
                details=f"{human(used)} of {human(total)} used, {human(free)} free on {mp}",
                description=f"Disk usage of {mp}, %",
                params={"max": INITIAL_MAX}))
        return results
