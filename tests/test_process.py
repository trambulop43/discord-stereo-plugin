import subprocess

import pytest

from stereopatch import process

TASKLIST = (
    '"System","4","Services","0","12 K"\r\n'
    '"Discord.exe","1001","Console","1","100,000 K"\r\n'
    '"Discord.exe","1002","Console","1","90,000 K"\r\n'
    '"DiscordPTB.exe","2001","Console","1","80,000 K"\r\n'
    '"discordcanary.exe","3001","Console","1","80,000 K"\r\n'
    '"DiscordHookHelper.exe","4001","Console","1","1,000 K"\r\n'
    '"Update.exe","5001","Console","1","1,000 K"\r\n'
    '"chrome.exe","6001","Console","1","300,000 K"\r\n'
    "garbage line without csv\r\n"
)


def test_guard_blocks_real_processes():
    with pytest.raises(AssertionError, match="real process"):
        process.discord_running()


def test_parse_tasklist():
    parsed = process.parse_tasklist(TASKLIST)
    assert ("Discord.exe", 1001) in parsed and ("chrome.exe", 6001) in parsed
    assert all(isinstance(pid, int) for _, pid in parsed)


def test_discord_running_lists_only_discord_clients(procs):
    procs.processes = [("Discord.exe", 1001), ("Discord.exe", 1002), ("DiscordPTB.exe", 2001),
                       ("DISCORDCANARY.EXE", 3001), ("DiscordHookHelper.exe", 4001),
                       ("Update.exe", 5001), ("chrome.exe", 6001)]
    assert process.discord_running() == [1001, 1002, 2001, 3001]


def test_discord_running_empty_and_errors(procs, monkeypatch):
    assert process.discord_running() == []
    monkeypatch.setattr(process, "_run", lambda *a, **k: (_ for _ in ()).throw(OSError("no tasklist")))
    assert process.discord_running() == []
    monkeypatch.setattr(process, "_run", lambda *a, **k: (_ for _ in ()).throw(
        subprocess.TimeoutExpired("tasklist", 1)))
    assert process.discord_running() == []


def test_close_when_not_running_needs_no_consent(procs):
    assert process.close_discord() is True
    assert procs.kill_calls == []


def test_never_kills_without_consent(procs):
    procs.processes = [("Discord.exe", 1001)]
    assert process.close_discord(timeout=0.3) is False                  # no confirm, no assume_yes
    assert process.close_discord(timeout=0.3, confirm=lambda: False) is False
    assert procs.kill_calls == []
    assert procs.processes == [("Discord.exe", 1001)]


def test_confirm_callback_allows_close(procs):
    procs.processes = [("Discord.exe", 1001), ("Discord.exe", 1002), ("DiscordHookHelper.exe", 4001),
                       ("chrome.exe", 6001), ("Update.exe", 5001)]
    asked = []
    assert process.close_discord(timeout=2, confirm=lambda: asked.append(1) or True) is True
    assert asked == [1]
    [kill] = procs.kill_calls
    pids = [kill[i + 1] for i, a in enumerate(kill) if a == "/PID"]
    assert sorted(pids) == ["1001", "1002", "4001"]          # never chrome / Update.exe
    assert "/F" in kill and "/T" in kill
    assert procs.processes == [("chrome.exe", 6001), ("Update.exe", 5001)]


def test_assume_yes_allows_close(procs):
    procs.processes = [("DiscordPTB.exe", 2001)]
    assert process.close_discord(timeout=2, assume_yes=True) is True
    assert procs.processes == []


def test_close_reports_failure_when_processes_survive(procs):
    procs.processes = [("Discord.exe", 1001)]
    procs.kill_works = False
    assert process.close_discord(timeout=0.3, assume_yes=True) is False
    assert len(procs.kill_calls) == 1
