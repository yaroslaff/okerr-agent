import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote

import pytest

from okerr_agent.check import Check, Result, register
from okerr_agent.cli import main
from okerr_agent.config import ConfigError, load
from okerr_agent.runner import collect, select

BASE = 'url = "{url}"\nproject = "demo"\nsecret = "s3"\nprefix = "h:"\n'


def test_load(write_config):
    cfg = load(write_config(BASE.format(url="http://x/") + """
[checks.agent]
[checks.df]
mounts = ["/"]
[checks.run.a]
command = "true"
[checks.run.b]
command = "false"
"""))
    assert cfg.url == "http://x" and cfg.full_name("df:root") == "h:df:root"
    assert [c.label for c in cfg.checks] == ["agent", "df", "run.a", "run.b"]
    assert [c.label for c in select(cfg.checks, ["run"])] == ["run.a", "run.b"]
    assert [c.label for c in select(cfg.checks, ["run.b", "df"])] == ["df", "run.b"]
    assert cfg.warnings == []


@pytest.mark.parametrize("text,msg", [
    ('project = "p"\n', "'url' is required"),
    ('url = "x"\nproject = "p"\nfoo = 1\n', "unknown setting"),
    ('url = "x"\nproject = "p"\n[checks.nosuch]\n', "unknown check"),
    ('url = "x"\nproject = "p"\n[checks.run]\n', "needs instances"),
    ('url = "x"\nproject = "p"\n[checks.la]\nperiod = "5"\n', "must be int"),
    ('url = "x"\nproject = = "p"\n', "Invalid"),
])
def test_load_errors(write_config, text, msg):
    with pytest.raises(ConfigError, match=msg):
        load(write_config(text))


def test_secret_permissions_warning(write_config):
    cfg = load(write_config(BASE.format(url="x"), mode=0o644))
    assert "chmod 600" in cfg.warnings[0]


@register
class Boom(Check):
    name = "test_boom"
    description = "always fails"

    def run(self, ctx):
        raise RuntimeError("boom")


def test_collect_errors_do_not_stop_others():
    from okerr_agent.check import REGISTRY
    checks = [REGISTRY["agent"](), Boom(), REGISTRY["run"]({"command": "true"}, instance="t")]
    outcomes = collect(checks, "h")
    assert [o.check.label for o in outcomes] == ["test_boom", "run.t", "agent"]  # agent last
    assert outcomes[0].error == "test_boom: boom"
    assert outcomes[1].results[0].value == "OK"
    assert outcomes[2].results[0].value == "ERR" and "boom" in outcomes[2].results[0].details


@pytest.fixture
def core():
    """Fake core: records POST /api/update/... requests."""
    received = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            fields = {k: v[0] for k, v in parse_qs(body).items()}
            received.append((unquote(self.path), fields))
            data = json.dumps({"result": "OK", "status": "OK", "changed": False, "created": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", received
    srv.shutdown()


def test_run_sends(core, write_config, capsys):
    url, received = core
    path = write_config(BASE.format(url=url) + 'policy = "agent"\n[checks.df]\nmounts = ["/"]\n'
                        '[checks.run.ok]\ncommand = "true"\n')
    assert main(["run", "-c", str(path)]) == 0
    paths = [p for p, _ in received]
    assert paths == ["/api/update/demo/h:df:root", "/api/update/demo/h:run:ok"]
    df = received[0][1]
    assert df["type"] == "numerical" and df["param.max"] == "85" and df["secret"] == "s3"
    assert df["policy"] == "agent" and df["description"] == "Disk usage of /, %" and "used" in df["details"]
    assert "h:df:root" in capsys.readouterr().out


def test_run_core_unreachable(write_config, capsys):
    path = write_config(BASE.format(url="http://127.0.0.1:1") + '[checks.run.a]\ncommand = "true"\n'
                        '[checks.run.b]\ncommand = "true"\n')
    assert main(["run", "-q", "-c", str(path)]) == 2
    err = capsys.readouterr().err
    assert err.count("not reachable") == 1 and "nothing more was sent" in err


def test_setup(tmp_path, capsys):
    p = tmp_path / "x" / "agent.toml"
    assert main(["setup", "-c", str(p), "--project", "demo", "--secret", "s"]) == 0
    assert oct(p.stat().st_mode & 0o777) == "0o600"
    cfg = load(p)
    assert cfg.project == "demo" and cfg.prefix == "{hostname}:"
    assert [c.label for c in cfg.checks] == ["agent", "df", "la"]
    assert main(["setup", "-c", str(p)]) == 1  # exists
    assert main(["show", "-c", str(p)]) == 0


def test_enabled(write_config):
    cfg = load(write_config(BASE.format(url="x") + """
[checks.agent]
[checks.la]
enabled = false
period = 15
[checks.run.a]
command = "true"
[checks.run.b]
command = "true"
enabled = false
"""))
    assert [c.label for c in cfg.checks] == ["agent", "run.a"]
    cfg = load(write_config(BASE.format(url="x") + """
[checks.run]
enabled = false
[checks.run.a]
command = "true"
"""))
    assert cfg.checks == []
    with pytest.raises(ConfigError, match="enabled must be true or false"):
        load(write_config(BASE.format(url="x") + '[checks.la]\nenabled = "no"\n'))
    with pytest.raises(ConfigError, match="must be int"):  # disabled checks are validated too
        load(write_config(BASE.format(url="x") + '[checks.la]\nenabled = false\nperiod = "x"\n'))
