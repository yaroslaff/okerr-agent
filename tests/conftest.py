import pytest

from okerr_agent.checks import load_all

load_all()


@pytest.fixture
def write_config(tmp_path):
    def write(text: str, mode: int = 0o600):
        p = tmp_path / "agent.toml"
        p.write_text(text)
        p.chmod(mode)
        return p
    return write


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    # urllib honours http_proxy; tests talk to local fake servers directly
    for v in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(v, raising=False)
