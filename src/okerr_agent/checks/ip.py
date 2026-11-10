"""ip: external IP address of the host (as seen from the internet)."""

import ipaddress
import urllib.error
import urllib.request

from .. import __version__
from ..check import Check, CheckError, Context, Param, Result, register

MAX_RESPONSE = 100


@register
class Ip(Check):
    name = "ip"
    description = "External IP address (from a 'what is my IP' service); a change is notified"
    params = {
        "url": Param(str, "https://checkip.amazonaws.com",
                     "service returning the IP as plain text (e.g. https://api.ipify.org, https://ifconfig.me/ip)"),
        "timeout": Param(int, 10, "seconds"),
        "proxy": Param(bool, True, "use http(s)_proxy from the environment; false: connect directly "
                                   "(otherwise the service sees the proxy's address)"),
    }

    def run(self, ctx: Context) -> list[Result]:
        url = self.cfg["url"]
        req = urllib.request.Request(url, headers={"User-Agent": f"okerr-agent/{__version__}"})
        # empty ProxyHandler: ignore proxy environment variables
        opener = urllib.request.build_opener() if self.cfg["proxy"] else \
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=self.cfg["timeout"]) as resp:
                text = resp.read(MAX_RESPONSE).decode(errors="replace").strip()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise CheckError(f"{url}: {getattr(e, 'reason', e)}") from None
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            raise CheckError(f"{url} returned not an IP address: {text[:40]!r}") from None
        # string + dynamic: any new value is notified, status stays OK
        via = "" if self.cfg["proxy"] else ", no proxy"
        return [Result(name="ip", value=str(ip), type="string", details=f"IPv{ip.version}, from {url}{via}",
                       description="External IP address", params={"dynamic": True})]
