"""Requests to okerr core: POST /api/update/{project}/{indicator}, GET /api/ping/{project}
(core doc/api.md)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .check import Result
from .config import Config


class SendError(Exception):
    def __init__(self, message: str, fatal: bool = False, code: int = 0):
        super().__init__(message)
        self.code = code    # HTTP status
        self.fatal = fatal  # core not reachable: do not try the other indicators


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would repeat POST as GET, and send the token to another server."""

    def redirect_request(self, *args, **kwargs):
        return None


def request(url: str, path: str, secret: str, timeout: float, fields: dict | None = None) -> dict:
    headers = {"User-Agent": f"okerr-agent/{__version__}"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    data = None if fields is None else urllib.parse.urlencode(fields).encode()
    try:
        req = urllib.request.Request(url + path, data=data, headers=headers)
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as resp:
            answer = json.loads(resp.read())
        if not isinstance(answer, dict):
            raise ValueError
        return answer
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            raise SendError(f"{url} redirects to {e.headers.get('Location')}: change url", fatal=True) from None
        try:
            msg = json.loads(e.read())["error"]
        except (ValueError, LookupError, TypeError, OSError):
            msg = e.reason
        raise SendError(f"HTTP {e.code} {msg}", code=e.code) from None
    except OSError as e:  # URLError, timeouts
        raise SendError(f"core not reachable at {url}: {getattr(e, 'reason', e)}", fatal=True) from None
    except ValueError:  # bad address, not JSON
        raise SendError(f"{url} is not an okerr server", fatal=True) from None


def send(cfg: Config, result: Result) -> dict:
    """Send one value. Returns core response {result, status, changed, created, ...}."""
    name = cfg.full_name(result.name)
    fields = {"value": result.value, "details": result.details, "type": result.type,
              "description": result.description}
    if cfg.policy:
        fields["policy"] = cfg.policy
    for k, v in result.params.items():  # initial limits, used only on autocreate
        fields[f"param.{k}"] = str(v)
    path = f"/api/update/{urllib.parse.quote(cfg.project, safe='')}/{urllib.parse.quote(name, safe='')}"
    try:
        return request(cfg.url, path, cfg.secret, cfg.timeout, fields)
    except SendError as e:
        raise e if e.fatal else SendError(f"{name}: {e}") from None


def join(url: str, project: str, secret: str, prefix: str, timeout: float = 10) -> dict:
    """Ask the project to accept this token for this prefix: {status: "waiting" | "approved", code}."""
    return request(url, f"/api/join/{urllib.parse.quote(project, safe='')}", secret, timeout,
                   {"prefix": prefix, "version": __version__})


def ping(url: str, project: str, secret: str, timeout: float = 10) -> dict:
    """Are the project and the token right: {project, prefix, disabled}."""
    return request(url, f"/api/ping/{urllib.parse.quote(project, safe='')}", secret, timeout)
