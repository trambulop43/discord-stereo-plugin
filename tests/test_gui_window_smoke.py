"""End-to-end window logic against the demo backend.

Needs a real desktop (it opens a window), so it is opt-in:
    set STEREOPATCH_GUI_SMOKE=1
"""
from __future__ import annotations

import os
import time

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("STEREOPATCH_GUI_SMOKE"),
                                reason="set STEREOPATCH_GUI_SMOKE=1 to open a real window")


@pytest.fixture
def win():
    from stereopatch.gui.app_window import AppWindow
    from stereopatch.gui.demo_backend import DemoBackend

    w = AppWindow(DemoBackend("licensed", delay=0), fade=False)
    w.confirm = lambda *a, **k: True
    yield w
    try:
        w.root.destroy()
    except Exception:
        pass


def _settle(w, cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        w.update_now(1)
        time.sleep(0.01)
    w.update_now(2)
    assert cond()


def test_navigation_and_states(win):
    patch = win.pages["patch"]
    _settle(win, lambda: patch.loaded)
    for key in ("license", "log", "about", "patch"):
        win.navigate(key, animate=False)
        win.update_now(2)
        assert win.current == key
    assert patch.state_pill.text == "Not patched"
    assert patch.patch_btn.enabled and patch.restore_btn.enabled


def test_patch_then_master_off_then_on(win):
    patch = win.pages["patch"]
    _settle(win, lambda: patch.loaded)
    patch.start_patch(False)
    _settle(win, lambda: not patch.busy and patch.status.patched)
    assert patch.state_pill.text == "Active" and patch.master_switch.get()

    patch._on_master(False)                                  # turn OFF
    _settle(win, lambda: not patch.busy and patch.status.user_disabled)
    assert patch.state_pill.text.startswith("Off") and not patch.master_switch.get()

    patch._on_master(True)                                   # turn back ON
    _settle(win, lambda: not patch.busy and patch.status.patched)
    assert patch.state_pill.text == "Active"


def test_unlicensed_disables_patch_but_not_restore_or_off(win):
    patch = win.pages["patch"]
    _settle(win, lambda: patch.loaded)
    win.set_demo_scenario("unlicensed")
    _settle(win, lambda: patch.loaded)
    assert not patch.patch_btn.enabled and not patch.dry_btn.enabled
    assert patch.restore_btn.enabled and patch.master_switch._enabled
    assert patch.state_pill.text == "Locked"
    patch._on_master(True)                                   # ON while unlicensed routes to License
    win.update_now(3)
    assert win.current == "license"


def test_no_discord_shows_empty_state(win):
    patch = win.pages["patch"]
    _settle(win, lambda: patch.loaded)
    win.set_demo_scenario("nodiscord")
    _settle(win, lambda: patch.loaded and patch.mode == "empty")


def test_activate_unlocks_patching(win):
    from stereopatch.gui.demo_backend import DEMO_SAMPLE_TOKEN

    win.set_demo_scenario("unlicensed")
    lic = win.pages["license"]
    patch = win.pages["patch"]
    _settle(win, lambda: patch.loaded)
    lic.entry.set_text(DEMO_SAMPLE_TOKEN)
    lic._activate()
    _settle(win, lambda: win.license.valid)
    _settle(win, lambda: patch.patch_btn.enabled)


def test_advanced_group_is_collapsed_and_off_by_default(win):
    patch = win.pages["patch"]
    _settle(win, lambda: patch.loaded)
    assert not patch.adv_open and not patch.adv_body.winfo_ismapped()
    assert patch.adv_pill.text == "off"
    assert patch._selected_features() == ["stereo", "highpass", "gain"]      # nothing opt-in sneaks in
    patch._toggle_advanced()
    _settle(win, lambda: patch.adv_body.winfo_ismapped())
    assert patch.adv_btn._text == "Hide"
    patch._toggle_feature("bitrate", True)
    assert patch.adv_pill.text == "1 on" and "bitrate" in patch._selected_features()
    patch.start_patch(False)
    _settle(win, lambda: not patch.busy and patch.status.patched)
    assert patch.state_pill.text == "Active"


def test_custom_set_scenario_reads_as_active(win):
    patch = win.pages["patch"]
    _settle(win, lambda: patch.loaded)
    win.set_demo_scenario("custom")
    _settle(win, lambda: patch.status.state == "partial")
    assert patch.state_pill.text.startswith("Active") and patch.master_switch.get()
    assert patch.patch_btn.enabled
