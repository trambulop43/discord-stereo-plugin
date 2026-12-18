"""Task runner and the `gui` CLI hook. No display needed."""
from __future__ import annotations

import argparse
import threading

import pytest

from stereopatch.gui import cli_hook
from stereopatch.gui.runner import TaskRunner


def test_runner_marshals_result_back_through_pump():
    r = TaskRunner()
    got, tid = [], []

    def work():
        tid.append(threading.get_ident())
        return 21 * 2

    t = r.submit(work, got.append)
    assert r.busy
    t.join(2)
    assert got == []                      # nothing is delivered until the UI thread pumps
    assert r.pump() == 1
    assert got == [42] and tid[0] != threading.get_ident() and not r.busy


def test_runner_delivers_exceptions():
    r = TaskRunner()
    errs = []

    def boom():
        raise ValueError("nope")

    r.submit(boom, on_error=errs.append, threaded=False)
    r.pump()
    assert len(errs) == 1 and isinstance(errs[0], ValueError) and not r.busy


def test_runner_post_from_worker_thread_runs_on_pump():
    r = TaskRunner()
    seen = []
    t = threading.Thread(target=lambda: r.post(lambda: seen.append(threading.get_ident())))
    t.start()
    t.join()
    assert r.pump() == 1 and seen == [threading.get_ident()]


def test_runner_pump_survives_a_failing_callback():
    r = TaskRunner()
    ran = []
    r.post(lambda: 1 / 0)
    r.post(lambda: ran.append(1))
    assert r.pump() == 2 and ran == [1]


def test_cli_hook_registers_gui_subcommand():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    cli_hook.register(sub)
    args = parser.parse_args(["gui", "--demo", "--scenario", "off", "--page", "log"])
    assert args.cmd == "gui" and args.demo is True
    assert args.scenario == "off" and args.page == "log"
    assert callable(args.func)
    defaults = parser.parse_args(["gui"])
    assert defaults.demo is False and defaults.scenario == "licensed" and defaults.page == "patch"


def test_cli_hook_rejects_unknown_scenario():
    parser = argparse.ArgumentParser()
    cli_hook.register(parser.add_subparsers(dest="cmd"))
    with pytest.raises(SystemExit):
        parser.parse_args(["gui", "--scenario", "bogus"])


def test_run_gui_passes_arguments_to_the_window(monkeypatch):
    seen = {}

    def fake_run(**kw):
        seen.update(kw)
        return 0

    monkeypatch.setattr("stereopatch.gui.app_window.run", fake_run)
    ns = argparse.Namespace(demo=True, scenario="active", page="about")
    assert cli_hook.run_gui(ns) == 0
    assert seen == {"demo": True, "scenario": "active", "start_page": "about"}


def test_module_entrypoint_parser():
    from stereopatch.gui.__main__ import build_parser

    ns = build_parser().parse_args(["--demo", "--page", "license"])
    assert ns.demo and ns.page == "license"
