import os

import pytest

from okerr_agent.check import REGISTRY, CheckError, Context, Param
from okerr_agent.checks.df import Df, human, mount_name


def ctx():
    return Context(hostname="h")


def test_registry():
    assert {"agent", "df", "la", "mem", "run", "uptime"} <= set(REGISTRY)


def test_param_convert():
    assert Param(float, 1).convert("x", 5) == 5.0
    with pytest.raises(CheckError):
        Param(int, 1).convert("x", True)
    with pytest.raises(CheckError):
        Param(list, []).convert("x", "a")


def test_configure():
    with pytest.raises(CheckError, match="limits are set in the okerr core"):
        Df({"max": 90})
    with pytest.raises(CheckError, match="required"):
        REGISTRY["run"]({}, instance="x")
    assert REGISTRY["la"]({}).cfg == {"period": 15}


def test_mount_name():
    assert mount_name("/") == "root"
    assert mount_name("/var/log") == "var-log"
    assert mount_name("/media/my disk") == "media-my_disk"
    assert human(1536) == "1.5K"


def test_df_filesystems(tmp_path):
    mounts = tmp_path / "mounts"
    mounts.write_text(
        "/dev/sda1 / ext4 rw 0 0\n"
        "proc /proc proc rw 0 0\n"
        "tmpfs /run tmpfs rw 0 0\n"
        "/dev/loop0 /snap/core squashfs ro 0 0\n"
        f"/dev/sdc1 {mounts} ext4 rw 0 0\n"           # a mounted file (containers)
        "/dev/sda1 /srv/bind ext4 rw 0 0\n"           # same device: bind mount
        "/dev/sdb1 /media/my\\040disk ext4 rw 0 0\n")  # escaped space
    assert Df().filesystems(str(mounts)) == ["/", "/media/my disk"]
    assert Df({"mounts": ["/srv/bind"]}).filesystems(str(mounts)) == ["/srv/bind"]
    with pytest.raises(CheckError, match="not mounted"):
        Df({"mounts": ["/nope"]}).filesystems(str(mounts))


def test_df_run():
    results = Df({"mounts": ["/"]}).run(ctx())
    assert len(results) == 1
    r = results[0]
    assert r.name == "df:root" and r.type == "numerical" and r.params == {"max": 85}
    assert 0 <= float(r.value) <= 100 and "used" in r.details


def test_la():
    r = REGISTRY["la"]({"period": 15}).run(ctx())[0]
    assert r.name == "la" and float(r.value) >= 0 and r.params == {"max": float(os.cpu_count())}
    with pytest.raises(CheckError):
        REGISTRY["la"]({"period": 2}).run(ctx())


@pytest.mark.parametrize("command,timeout,value,details", [
    ("echo hello", 5, "OK", "hello"),
    ("echo oops >&2; exit 3", 5, "ERR", "exit code 3: oops"),
    ("sleep 3", 1, "ERR", "timeout after 1s"),
])
def test_run(command, timeout, value, details):
    r = REGISTRY["run"]({"command": command, "timeout": timeout}, instance="my svc").run(ctx())[0]
    assert (r.name, r.value, r.details) == ("run:my_svc", value, details)


def test_agent():
    agent = REGISTRY["agent"]()
    assert agent.run(Context("h", checks_run=3))[0].value == "OK"
    r = agent.run(Context("h", errors=["df: boom"]))[0]
    assert r.value == "ERR" and r.details == "df: boom"


@pytest.fixture
def ip_service():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    answer = {"text": "203.0.113.7\n"}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(answer["text"].encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/", answer
    srv.shutdown()


def test_ip(ip_service):
    url, answer = ip_service
    r = REGISTRY["ip"]({"url": url}).run(ctx())[0]
    assert (r.name, r.value, r.type, r.params) == ("ip", "203.0.113.7", "string", {"dynamic": True})
    # proxy = false: direct connection even if a (broken) proxy is configured
    import os
    os.environ["http_proxy"] = "http://127.0.0.1:1"
    try:
        with pytest.raises(CheckError):
            REGISTRY["ip"]({"url": url, "timeout": 2}).run(ctx())
        r = REGISTRY["ip"]({"url": url, "proxy": False}).run(ctx())[0]
        assert r.value == "203.0.113.7" and "no proxy" in r.details
    finally:
        del os.environ["http_proxy"]
    answer["text"] = "<html>blocked</html>"
    with pytest.raises(CheckError, match="not an IP"):
        REGISTRY["ip"]({"url": url}).run(ctx())
    with pytest.raises(CheckError):
        REGISTRY["ip"]({"url": "http://127.0.0.1:1/", "timeout": 2}).run(ctx())


def test_mem(tmp_path):
    from okerr_agent.checks.mem import read_meminfo
    p = tmp_path / "meminfo"
    p.write_text("MemTotal:  1000 kB\nHugePages_Total:  3\n")
    assert read_meminfo(str(p)) == {"MemTotal": 1024000, "HugePages_Total": 3}
    (r,) = REGISTRY["mem"]().run(ctx())
    assert 0 < float(r.value) <= 100 and r.params == {"min": 10} and "available" in r.details


def test_uptime():
    from okerr_agent.checks.uptime import text
    assert text(90061) == "1d 1h 1m" and text(120) == "0h 2m"
    (r,) = REGISTRY["uptime"]().run(ctx())
    assert int(r.value) > 0 and r.params == {"diffmin": 0}
