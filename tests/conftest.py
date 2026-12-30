import pytest

from okerr_agent.checks import load_all

load_all()


@pytest.fixture
def write_config(tmp_path):
    """agent.toml, agent.d/<name>.toml for every keyword."""
    def write(text: str, mode: int = 0o600, **checks: str):
        p = tmp_path / "agent.toml"
        p.write_text(text)
        p.chmod(mode)
        (tmp_path / "agent.d").mkdir(exist_ok=True)
        for name, body in checks.items():
            (tmp_path / "agent.d" / f"{name}.toml").write_text(body)
        return p
    return write


@pytest.fixture
def script(tmp_path):
    def write(name: str, body: str, mode: int = 0o755):
        p = tmp_path / "scripts" / name
        p.parent.mkdir(exist_ok=True)
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(mode)
        return p
    return write


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    # urllib honours http_proxy; tests talk to local fake servers directly
    for v in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(v, raising=False)


@pytest.fixture(autouse=True)
def own_lock(monkeypatch, tmp_path):
    """Not the one of a real agent of this user."""
    from okerr_agent import cli
    monkeypatch.setattr(cli, "lock_path", lambda: tmp_path / "lock")
