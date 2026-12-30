"""Running commands and scripts of the user with a time limit."""

from __future__ import annotations

import os
import signal
import subprocess

from .check import CheckError


def execute(command: str | list[str], timeout: float) -> tuple[int, str, str]:
    """(exit code, stdout, stderr). str: shell command. Raises CheckError on timeout.

    The command gets its own process group: with only the shell killed, its children
    would hold the pipes and we would wait for them.
    """
    try:
        p = subprocess.Popen(command, shell=isinstance(command, str), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             errors="replace", start_new_session=True)
    except OSError as e:  # e.g. no #! line
        raise CheckError(f"cannot run: {e.strerror}") from None
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            p.communicate(timeout=2)
        except subprocess.TimeoutExpired:  # a child left the group and still holds the pipes
            p.stdout.close()
            p.stderr.close()
        raise CheckError(f"timeout after {timeout:g}s") from None
    return p.returncode, out, err


def first_line(out: str, err: str, limit: int = 200) -> str:
    lines = (out.strip() or err.strip()).splitlines()
    return lines[0][:limit] if lines else ""
