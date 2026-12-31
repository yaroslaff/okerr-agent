import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote

import pytest

from okerr_agent import cli, config, systemd
from okerr_agent.check import REGISTRY, Check, Context, register
from okerr_agent.cli import main
from okerr_agent.config import ConfigError, load, set_values, tomllib
from okerr_agent.runner import collect, select

BASE = 'url = "{url}"\nproject = "demo"\nsecret = "s3"\nprefix = "h:"\n'
X = BASE.format(url="http://x/")


def labels(cfg):
    return [c.label for c in cfg.checks]


# ---------- config ----------

def test_load(write_config):
    cfg = load(write_config(X, agent="", df='mounts = ["/"]', la="enabled = false\nperiod = 5",
                            run='[a]\ncommand = "true"\n[b]\ncommand = "false"\n'
                                '[c]\nenabled = false\ncommand = "true"\n'))
    assert cfg.url == "http://x" and cfg.full_name("df:root") == "h:df:root"
    assert labels(cfg) == ["agent", "df", "run.a", "run.b"]
    assert [c.label for c in select(cfg.checks, ["run"])] == ["run.a", "run.b"]
    assert [c.label for c in select(cfg.checks, ["run.b", "df"])] == ["df", "run.b"]
    with pytest.raises(ConfigError, match="la"):
        select(cfg.checks, ["la"])
    assert cfg.warnings == [] and cfg.errors == []


@pytest.mark.parametrize("text,msg", [
    ('project = "p"\n', "'url' is required"),
    ('url = "x"\nproject = "p"\nfoo = 1\n', "unknown setting"),
    ('url = "x"\nproject = "p"\n[checks.df]\n', "okerr-agent enable"),
    ('url = "x"\nproject = "p"\ntimeout = "a"\n', "must be numbers"),
    ('url = "x"\nproject = = "p"\n', "Invalid"),
])
def test_load_errors(write_config, text, msg):
    with pytest.raises(ConfigError, match=msg):
        load(write_config(text))


@pytest.mark.parametrize("name,text,msg", [
    ("nosuch", "", "unknown check"),
    ("la", 'period = "5"', "must be int"),
    ("la", 'enabled = false\nperiod = "5"', "must be int"),  # disabled ones are validated too
    ("la", 'enabled = "no"', "enabled must be true or false"),
    ("la", "period = = 1", "Invalid"),
    ("run", 'command = "true"', "must be in a section"),
])
def test_broken_check_does_not_stop_others(write_config, name, text, msg):
    cfg = load(write_config(X, agent="", df='mounts = ["/"]', **{name: text}))
    assert labels(cfg) == ["agent", "df"]
    assert len(cfg.errors) == 1 and msg in cfg.errors[0] and f"{name}.toml" in cfg.errors[0]
    ctx = Context("h", errors=list(cfg.errors))
    last = list(collect(cfg.checks, ctx))[-1]
    assert last.results[0].value == "ERR" and msg in last.results[0].details


def test_secret_permissions_warning(write_config):
    assert "chmod 600" in load(write_config(X, mode=0o644)).warnings[0]


def test_unsafe_files_as_root(write_config, script, monkeypatch, tmp_path):
    """Files here do not belong to root."""
    path = write_config(X, agent="")
    s = script("a", "echo hi")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    if os.getuid() == 0:
        os.chown(s, 1000, 1000)
        cfg = load(path)
        assert labels(cfg) == ["agent"] and "not only by root" in cfg.errors[0]
        return
    with pytest.raises(ConfigError, match="not only by root"):
        load(path)
    checks, errors = config.load_checks(path, 30)
    assert checks == [] and len(errors) == 2


def test_set_values():
    text = '# url = "old"\nurl = "a"\n# note\nprefix = "x"\n[run]\nurl = "stay"\n'
    out = set_values(text, {"url": 'b"\\1', "secret": "s"})
    assert tomllib.loads(out) == {"url": 'b"\\1', "prefix": "x", "secret": "s", "run": {"url": "stay"}}
    assert '# url = "old"' in out and "# note" in out
    assert tomllib.loads(set_values("a = 1", {"b": True})) == {"a": 1, "b": True}


def test_enable_disable(write_config, tmp_path, capsys):
    path = str(write_config(X))
    names = sorted(n for n in REGISTRY if not n.startswith("test_"))
    assert main(["enable", *names, "-c", path]) == 0
    cfg = load(tmp_path / "agent.toml")
    assert cfg.errors == [] and labels(cfg) == [n for n in names if n != "run"]  # run: only an example
    la = tmp_path / "agent.d" / "la.toml"
    assert "period = 15" in la.read_text() and "# load average period" in la.read_text()
    # the defaults in the file are the defaults of the check
    for c in cfg.checks:
        assert c.cfg == type(c)().cfg

    la.write_text("period = 5  # mine\n")
    la.chmod(0o600)
    assert main(["disable", "la", "-c", path]) == 0
    assert "la" not in labels(load(tmp_path / "agent.toml")) and "# mine" in la.read_text()
    assert main(["enable", "la", "-c", path]) == 0
    assert [c.cfg for c in load(tmp_path / "agent.toml").checks if c.name == "la"] == [{"period": 5}]
    assert la.stat().st_mode & 0o777 == 0o600
    assert main(["enable", "nosuch", "-c", path]) == 1
    assert "known: agent" in capsys.readouterr().err


def test_run_example_works_uncommented(write_config, tmp_path):
    text = config.check_template(REGISTRY["run"])
    path = write_config(X, run=text.replace("# [example]", "[example]").replace("# command = ", "command = ")
                        .replace("# timeout = ", "timeout = "))
    assert labels(load(path)) == ["run.example"]


def test_list(write_config, script, capsys):
    path = str(write_config(X, df=""))
    script("on", "")
    script("off", "", 0o644)
    assert main(["list", "-c", path]) == 0
    out = capsys.readouterr().out
    assert "+ df" in out and "- la" in out and "+ on\n" in out and "- off  (not executable)" in out


# ---------- running ----------

@register
class Boom(Check):
    name = "test_boom"
    description = "always fails"

    def run(self, ctx):
        raise RuntimeError("boom")


def test_collect_errors_do_not_stop_others():
    checks = [REGISTRY["agent"](), Boom(), REGISTRY["run"]({"command": "true"}, instance="t"),
              REGISTRY["run"]({"command": "true"}, instance="t")]
    outcomes = list(collect(checks, Context("h")))
    assert [o.check.label for o in outcomes] == ["test_boom", "run.t", "run.t", "agent"]  # agent last
    assert outcomes[0].error == "test_boom: boom"
    assert outcomes[1].results[0].value == "OK"
    assert outcomes[2].results == [] and "already used" in outcomes[2].error
    assert outcomes[3].results[0].value == "ERR" and "boom" in outcomes[3].results[0].details


def test_command_timeout_kills_children(tmp_path):
    flag = tmp_path / "flag"
    c = REGISTRY["run"]({"command": f"(sleep 2; touch {flag}) | cat", "timeout": 1}, instance="t")
    start = time.monotonic()
    (r,) = c.run(Context("h"))
    assert time.monotonic() - start < 1.8 and r.value == "ERR" and "timeout after 1s" in r.details
    time.sleep(1.5)
    assert not flag.exists()


@pytest.fixture
def core():
    """Fake core: records updates; refuse: {indicator}; ping: answer or None (403)."""
    class Core:
        received = []
        refuse = set()
        ping = {"project": "demo", "prefix": "", "disabled": False}
        pings = []
        joins = []

    core = Core()
    core.received, core.pings, core.joins = [], [], []

    class H(BaseHTTPRequestHandler):
        def answer(self, code, data):
            body = json.dumps(data).encode()
            self.send_response(code)
            if code == 301:
                self.send_header("Location", "http://127.0.0.1:1/")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            core.pings.append((self.path, self.headers["Authorization"]))
            if isinstance(core.ping, list):  # answers one after another, texts are errors
                now = core.ping.pop(0)
            else:
                now = core.ping or "wrong project or token"
            self.answer(*((403, {"error": now}) if isinstance(now, str) else (200, now)))

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            name = unquote(self.path).split("/")[-1]
            if self.path == "/api/join/demo":
                core.joins.append((self.headers["Authorization"][7:], parse_qs(body)["prefix"][0]))
                return self.answer(200, {"status": "waiting", "code": "3FA9-12BC"})
            assert self.path.startswith("/api/update/demo/") and self.headers["User-Agent"].startswith("okerr-agent/")
            if name in core.refuse:
                return self.answer(403, {"error": "limit"})
            if core.ping == 301:
                return self.answer(301, {})
            fields = {k: v[0] for k, v in parse_qs(body).items()}
            core.received.append((name, {**fields, "auth": self.headers["Authorization"]}))
            self.answer(200, {"result": "OK", "status": "OK", "changed": False, "created": True})

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    core.url = f"http://127.0.0.1:{srv.server_port}"
    yield core
    srv.shutdown()


def test_run_sends(core, write_config, capsys):
    path = write_config(BASE.format(url=core.url) + 'policy = "agent"\n', df='mounts = ["/"]',
                        run='[ok]\ncommand = "true"\n')
    assert main(["run", "-c", str(path)]) == 0
    assert [n for n, _ in core.received] == ["h:df:root", "h:run:ok"]
    df = core.received[0][1]
    assert df["type"] == "numerical" and df["param.max"] == "85" and df["auth"] == "Bearer s3"
    assert df["policy"] == "agent" and df["description"] == "Disk usage of /, %" and "used" in df["details"]
    assert "h:df:root" in capsys.readouterr().out


def test_refused_value_is_reported_by_agent(core, write_config):
    core.refuse = {"h:la"}
    path = write_config(BASE.format(url=core.url), la="", mem="", agent="")
    assert main(["run", "-q", "-c", str(path)]) == 2
    received = dict(core.received)
    assert set(received) == {"h:mem", "h:agent"}
    assert received["h:agent"]["value"] == "ERR" and "h:la: HTTP 403 limit" in received["h:agent"]["details"]


def test_run_core_unreachable(write_config, capsys):
    path = write_config(BASE.format(url="http://127.0.0.1:1"), la="", mem="")
    assert main(["run", "-q", "-c", str(path)]) == 2
    err = capsys.readouterr().err
    assert err.count("not reachable") == 1 and "nothing more was sent" in err


def test_lock(write_config, capsys):
    path = str(write_config(X, la=""))
    with cli.acquire_lock():
        assert main(["run", "-c", path]) == 3
    assert "already running" in capsys.readouterr().err


def test_redirect_is_not_followed(core, write_config, capsys):
    core.ping = 301
    assert main(["run", "-c", str(write_config(BASE.format(url=core.url), la=""))]) == 2
    assert "redirects to http://127.0.0.1:1/: change url" in capsys.readouterr().err


# ---------- setup ----------

@pytest.fixture
def setup(core, tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "okerr-agent"
    exe.parent.mkdir()
    exe.touch(0o755)
    monkeypatch.setattr("sys.argv", [str(exe)])
    path = tmp_path / "etc" / "agent.toml"
    monkeypatch.setattr(cli, "DEFAULT_PATHS", [path, path])
    monkeypatch.setattr(config, "DEFAULT_PATHS", [path, path])
    monkeypatch.setattr(cli, "hostname", lambda: "web1")

    def run(*args, url=True):
        return main(["setup", *(["--url", core.url] if url else []), *args])
    run.path = path
    return run


def test_setup(setup, core, capsys):
    assert setup("-i", "demo", "-s", "okt_1") == 0
    path = setup.path
    assert core.pings == [("/api/ping/demo", "Bearer okt_1")]
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    cfg = load(path)
    assert (cfg.project, cfg.secret, cfg.prefix) == ("demo", "okt_1", "web1:")
    assert labels(cfg) == ["agent", "df", "la", "mem", "uptime"]
    names = [n for n, _ in core.received]
    assert {"web1:la", "web1:mem", "web1:uptime"} <= set(names) and names[-1] == "web1:agent"
    assert (path.parent / "scripts").is_dir()
    assert f"{path.parent.parent}/bin/okerr-agent run -q\n" in capsys.readouterr().out

    # again: only what is given is changed
    path.write_text(path.read_text() + "# mine\n")
    main(["disable", "la"])
    (path.parent / "agent.d" / "mem.toml").unlink()
    assert setup("-p", "db:", url=False) == 0
    cfg = load(path)
    assert (cfg.project, cfg.secret, cfg.prefix, cfg.url) == ("demo", "okt_1", "db:", core.url)
    assert labels(cfg) == ["agent", "df", "mem", "uptime"] and "# mine" in path.read_text()


def test_setup_refused(setup, core, capsys):
    core.ping = None
    assert setup("-i", "demo", "-s", "bad") == 1
    assert "wrong project or token" in capsys.readouterr().err
    assert not setup.path.parent.exists() and core.received == []


def test_setup_asks(setup, monkeypatch, capsys):
    assert setup("-s", "okt_2") == 1  # no terminal
    assert "Project ID" in capsys.readouterr().err
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda q: "demo")
    assert setup("-s", "okt_2") == 0
    assert load(setup.path).secret == "okt_2"


def test_setup_request(setup, core, monkeypatch, capsys):
    """Without a token: the agent makes its own, somebody approves it in the web UI."""
    waits = []
    monkeypatch.setattr(cli.time, "sleep", waits.append)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    good = {"project": "demo", "prefix": "web1:", "disabled": False}
    core.ping = ["waiting for approval in the web UI", good]
    assert setup("-i", "demo") == 0
    cfg = load(setup.path)
    assert core.joins == [(cfg.secret, "web1:")] and cli.OWN_TOKEN.match(cfg.secret) and len(waits) == 2
    out = capsys.readouterr().out
    assert "3FA9-12BC" in out and cfg.secret not in out and core.received
    # connected: nothing new is asked
    core.ping = good
    assert setup() == 0 and len(core.joins) == 1
    # another prefix: another token
    core.ping = [good, "waiting", {**good, "prefix": "db:"}]
    assert setup("-p", "db") == 0
    assert load(setup.path).prefix == "db:" and core.joins[1] == (load(setup.path).secret, "db:")
    assert core.joins[1][0] != core.joins[0][0]


def test_setup_request_later(setup, core, monkeypatch, capsys):
    core.ping = "waiting for approval in the web UI"
    assert setup("-i", "demo") == 0  # no terminal: does not wait
    token = load(setup.path).secret
    assert core.received == [] and "every hour" in capsys.readouterr().out
    assert setup("--no-wait") == 0
    assert core.joins == [(token, "web1:")] * 2  # the same request
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    core.ping = ["waiting", "wrong project or token"]
    assert setup() == 1 and "rejected" in capsys.readouterr().err
    # a token given by hand is never replaced
    core.ping = "wrong project or token"
    assert setup("-s", "okt_x") == 1 and len(core.joins) == 3


def test_setup_token_with_prefix(setup, core, capsys):
    core.ping = {"project": "demo", "prefix": "web9:", "disabled": False}
    assert setup("-i", "demo", "-s", "t", "-p", "web1:") == 1
    assert "only for the prefix web9:" in capsys.readouterr().err and not setup.path.exists()
    assert setup("-i", "demo", "-s", "t") == 0
    assert load(setup.path).prefix == "web9:"


def test_systemd_units(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(systemd, "UNIT_DIR", tmp_path)
    monkeypatch.setattr(systemd, "available", lambda: True)
    monkeypatch.setattr(systemd, "systemctl", lambda *a: calls.append(a))
    assert systemd.install("/usr/local/bin/okerr-agent")
    assert "ExecStart=/usr/local/bin/okerr-agent run -q\n" in (tmp_path / systemd.SERVICE).read_text()
    assert calls == [("daemon-reload",), ("enable", "--now", systemd.TIMER)]
    assert not systemd.install("/usr/local/bin/okerr-agent")  # the same: nothing written
    assert systemd.remove() and not list(tmp_path.iterdir())
    assert not systemd.remove()
