"""Sending values to okerr core: POST /api/update/{project}/{indicator} (see core doc/api.md)."""

import json
import urllib.error
import urllib.parse
import urllib.request

from .check import Result
from .config import Config


class SendError(Exception):
    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal  # core not reachable: do not try the other indicators


def send(cfg: Config, result: Result) -> dict:
    """Send one value. Returns core response {result, status, changed, created, ...}."""
    name = cfg.full_name(result.name)
    fields = {"value": result.value, "details": result.details, "type": result.type,
              "description": result.description}
    if cfg.secret:
        fields["secret"] = cfg.secret
    if cfg.policy:
        fields["policy"] = cfg.policy
    for k, v in result.params.items():  # initial limits, used only on autocreate
        fields[f"param.{k}"] = str(v)
    url = (f"{cfg.url}/api/update/{urllib.parse.quote(cfg.project, safe='')}/"
           f"{urllib.parse.quote(name, safe='')}")
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", "")
        except ValueError:
            msg = ""
        raise SendError(f"{name}: HTTP {e.code} {msg or e.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SendError(f"core not reachable at {cfg.url}: {reason}", fatal=True) from None
