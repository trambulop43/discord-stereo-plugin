"""``stereopatch trace`` and the extra ``status`` line for the index.js hook."""
from __future__ import annotations

import json

import pytest

from stereopatch import cli, jspatches


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("STEREOPATCH_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def run(capsys, *argv):
    code = cli.main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_on_creates_the_flag_and_off_removes_it(capsys, home):
    code, out, _ = run(capsys, "trace", "on")
    assert code == 0 and "ON" in out and (home / jspatches.TRACE_FLAG).is_file()
    code, out, _ = run(capsys, "trace", "off")
    assert code == 0 and "OFF" in out and not (home / jspatches.TRACE_FLAG).exists()
    assert run(capsys, "trace", "off")[0] == 0                       # idempotent


def test_show_without_a_log_explains_what_to_do(capsys):
    code, out, _ = run(capsys, "trace", "show")
    assert code == 0 and "trace on" in out


def test_show_summarises_what_the_hook_changed(capsys, home):
    home.mkdir(parents=True)
    rec = {"t": "2026-12-19T10:00:00.000Z",
           "before": {"keys": ["audioEncoder"], "audioEncoder": {"channels": 1, "rate": 64000},
                      "encodingVoiceBitRate": 64000, "fec": True},
           "after": {"keys": ["audioEncoder"], "audioEncoder": {"channels": 2, "rate": 64000},
                     "encodingVoiceBitRate": 256000, "fec": True}}
    (home / jspatches.TRACE_LOG).write_text(json.dumps(rec) + "\nnot json\n" + json.dumps(rec) + "\n",
                                            encoding="utf-8")
    code, out, _ = run(capsys, "trace", "show", "--lines", "1")
    assert code == 0 and out.count("2026-12-19") == 1
    assert "channels 1 -> 2" in out and "voice bitrate 64000 -> 256000" in out and "fec True" in out
    code, out, _ = run(capsys, "trace", "show", "--raw")
    assert "before:" in out and "after :" in out
    code, out, _ = run(capsys, "trace", "show", "--json")
    assert len(json.loads(out)["records"]) == 2                      # the bad line is skipped


def test_clear(capsys, home):
    home.mkdir(parents=True)
    (home / jspatches.TRACE_LOG).write_text("{}\n")
    assert run(capsys, "trace", "clear")[0] == 0 and not (home / jspatches.TRACE_LOG).exists()
    assert "no log" in run(capsys, "trace", "clear")[1]


def test_trace_needs_no_license_and_status_shows_the_hook(env_install, fake_gate, capsys):
    assert run(capsys, "trace", "on")[0] == 0                          # no gate involved
    run(capsys, "patch")
    code, out, _ = run(capsys, "status")
    assert code == 0 and "index.js     : hooked (js-stereo-channels)" in out
    assert "js-stereo-channels: already" in out
    run(capsys, "restore")
    assert "index.js     : not hooked" in run(capsys, "status")[1]
