import pytest

from okerr_agent.check import CheckError, Context
from okerr_agent.runner import collect
from okerr_agent.scripts import Script, candidates, parse


def run(path, timeout=5):
    (o,) = collect([Script(path, timeout)], Context("h"))
    return o


def one(path):
    o = run(path)
    assert not o.error
    (r,) = o.results
    return r


def test_simple(script):
    r = one(script("nginx", "echo active; echo more"))
    assert (r.name, r.type, r.value, r.details) == ("nginx", "heartbeat", "OK", "active")
    r = one(script("nginx", "echo dead >&2; exit 3"))
    assert (r.value, r.details) == ("ERR", "exit code 3: dead")
    assert one(script("empty", "")).value == "OK"


def test_number(script):
    r = one(script("mailq", 'echo "VALUE: 12"; echo "MAX: 100"; echo "DETAILS: a: b"'))
    assert (r.name, r.type, r.value, r.params, r.details) == ("mailq", "numerical", "12", {"max": "100"}, "a: b")


def test_blocks():
    a, b, c, d = parse("NAME: raid:md0\nSTATUS: ok\n\n\nNAME: md1\nSTATUS: ERR\n\nVALUE: v1.2\n\n"
                       "NAME: s\nVALUE: x\nDYNAMIC: on\n", "raid")
    assert (a.name, a.value, a.type) == ("raid:md0", "OK", "heartbeat")
    assert (b.name, b.value) == ("md1", "ERR")
    assert (c.name, c.type, c.params) == ("raid", "string", {"autoinit": True})
    assert d.params == {"dynamic": "on"}


@pytest.mark.parametrize("text,msg", [
    ("VALUE: 1\nSTATUS: OK", "one of them"),
    ("NAME: a", "is needed"),
    ("STATUS: maybe", "OK or ERR"),
    ("NAME: a b\nVALUE: 1", "bad NAME"),
    ("VALUE: 1\nMAXX: 2", "unexpected line"),
    ("VALUE: text\nMAX: 2", "MAX is not for"),
])
def test_bad_output(text, msg):
    with pytest.raises(CheckError, match=msg):
        parse(text, "s")


def test_failed_with_values(script):
    o = run(script("raid", 'echo "VALUE: 1"; echo oops >&2; exit 2'))
    assert [r.value for r in o.results] == ["1"] and o.error == "raid: exit code 2: oops"


def test_broken(script, tmp_path):
    assert "timeout after 0.5s" in run(script("slow", "sleep 5 | cat"), 0.5).error
    assert "rename the script" in run(script("df", "")).error
    p = tmp_path / "scripts" / "noshebang"
    p.write_text("echo hi\n")
    p.chmod(0o755)
    assert "cannot run" in run(p).error
    p = tmp_path / "scripts" / "gone"
    p.symlink_to(tmp_path / "nosuch")
    assert "cannot run" in run(p).error


def test_reserved_name(script):
    assert "already used" in run(script("x", 'echo "NAME: agent"; echo "STATUS: OK"')).error


def test_candidates(script, tmp_path):
    script("b", "")
    script("a", "", 0o644)
    script(".hidden", "")
    script("b~", "")
    (tmp_path / "scripts" / "dir").mkdir()
    (tmp_path / "scripts" / "link").symlink_to(script("../target", ""))
    assert [(p.name, x) for p, x in candidates(tmp_path / "scripts")] == [("a", False), ("b", True), ("link", True)]
    assert candidates(tmp_path / "nosuch") == []
