"""Capture documentation screenshots of the GUI in demo mode.

    python -m stereopatch.gui.screenshots [outdir]

Uses ``PIL.ImageGrab`` on the live window (so it needs an interactive
desktop). Runs the demo backend only: nothing real is touched.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageGrab

from .app_window import AppWindow
from .demo_backend import DemoBackend


def _frame_rect(win, top=None) -> tuple:
    """Outer window bounds (including the title bar) in screen pixels."""
    root = top or win.root
    root.update_idletasks()
    hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
    rect = ctypes.wintypes.RECT()
    # DWMWA_EXTENDED_FRAME_BOUNDS = 9 (excludes the invisible resize border)
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def grab(win: AppWindow, path: Path, widget=None, settle: float = 0.35, top=None) -> Path:
    win.root.lift()
    win.root.attributes("-topmost", True)
    end = time.time() + settle          # keep pumping so tweens/animations really finish
    while time.time() < end:
        win.update_now(1)
        time.sleep(0.01)
    win.update_now()
    if top is not None:
        top.lift()
        l, t, r, b = _frame_rect(win, top)
        box = (l + 1, t + 1, r - 1, b - 1)
    elif widget is not None:
        widget.update_idletasks()
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        box = (x, y, x + widget.winfo_width(), y + widget.winfo_height())
    else:
        l, t, r, b = _frame_rect(win)
        box = (l + 1, t + 1, r - 1, b - 1)     # drop the 1px shadow/border ring that shows the desktop behind
    img = ImageGrab.grab(bbox=box, all_screens=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, optimize=True)
    print(f"saved {path} {img.size}")
    return path


def settle_patch(win: AppWindow, timeout: float = 5.0) -> None:
    patch = win.pages["patch"]
    end = time.time() + timeout
    while time.time() < end and not patch.loaded:
        win.update_now(1)
        time.sleep(0.02)
    win.update_now()


def run(outdir: Path) -> None:
    import ctypes.wintypes  # noqa: F401  (RECT)

    backend = DemoBackend("licensed", delay=0.0)
    win = AppWindow(backend, fade=False)
    win.confirm = lambda *a, **k: True   # type: ignore[assignment]  # no modal in unattended shots
    win.root.attributes("-topmost", True)
    win.update_now(6)

    def scenario(name: str, page: str = "patch") -> None:
        win.toasts.clear()
        win.navigate(page, animate=False)
        win.set_demo_scenario(name)
        settle_patch(win)
        win.update_now(6)

    # --- patch page states -------------------------------------------------
    scenario("licensed")
    grab(win, outdir / "patch_licensed.png")

    scenario("active")
    grab(win, outdir / "patch_active_on.png")

    scenario("off")
    grab(win, outdir / "patch_off_original_restored.png")

    scenario("update")
    grab(win, outdir / "patch_update_needed.png")

    scenario("custom")
    grab(win, outdir / "patch_custom_set.png")

    # Advanced group (collapsed by default): expanded in a taller window so the whole page is visible
    scenario("licensed")
    patch = win.pages["patch"]
    if not patch.adv_open:
        patch._toggle_advanced()
    win.root.geometry("1040x1010+200+0")
    win.update_now(10)
    grab(win, outdir / "patch_advanced_expanded.png", settle=0.5)
    patch._toggle_feature("bitrate", True)
    win.update_now(4)
    grab(win, outdir / "patch_advanced_bitrate_on.png", settle=0.3)
    patch._toggle_feature("bitrate", False)
    patch._toggle_advanced()
    win.root.geometry("1040x820+200+80")
    win.update_now(10)

    # keyboard focus ring + hover state
    scenario("licensed")
    win.pages["patch"].patch_btn.focus_force()
    win.pages["patch"].dry_btn._enter()
    grab(win, outdir / "patch_keyboard_focus_and_hover.png")
    win.pages["patch"].dry_btn._leave()

    # unlicensed: the banner makes the page taller than 820 px, so grab it in a taller window
    win.root.geometry("1040x1010+200+0")
    win.update_now(8)
    scenario("unlicensed")
    grab(win, outdir / "patch_unlicensed_locked.png", settle=0.5)
    win.root.geometry("1040x820+200+80")
    win.update_now(8)

    scenario("nodiscord")
    grab(win, outdir / "patch_no_discord.png")

    # --- live patch progress -----------------------------------------------
    scenario("licensed")
    backend.delay = 0.9
    patch = win.pages["patch"]
    patch.start_patch(False)
    t_end = time.time() + 1.9
    while time.time() < t_end:
        win.update_now(1)
        time.sleep(0.02)
    grab(win, outdir / "patch_in_progress.png", settle=0.05)
    while patch.busy:
        win.update_now(1)
        time.sleep(0.02)
    backend.delay = 0.0
    win.update_now(6)
    grab(win, outdir / "patch_done_toast.png", settle=0.3)

    # --- master switch OFF -> confirm dialog screenshot --------------------
    shot = {"done": False}
    real_confirm = win.__class__.confirm

    def confirm_with_shot(title, message, confirm_text="Continue", **kw):
        def snap():
            dlg = [w for w in win.root.winfo_children() if w.winfo_class() == "Toplevel" and w.winfo_viewable()]
            if dlg:
                dlg[-1].attributes("-topmost", True)
                grab(win, outdir / "confirm_dialog.png", top=dlg[-1], settle=0.25)
                shot["done"] = True
            for d in dlg:
                try:
                    d.event_generate("<Escape>")
                except Exception:
                    pass
        win.root.after(500, snap)
        return real_confirm(win, title, message, confirm_text, **kw)

    win.confirm = confirm_with_shot   # type: ignore[assignment]
    patch._on_master(False)
    win.update_now(4)

    # --- other pages -------------------------------------------------------
    win.confirm = lambda *a, **k: True   # type: ignore[assignment]
    win.toasts.clear()
    win.set_demo_scenario("unlicensed")
    win.navigate("license", animate=False)
    win.update_now(8)
    grab(win, outdir / "license_not_activated.png")

    win.set_demo_scenario("licensed")
    win.navigate("license", animate=False)
    win.update_now(8)
    grab(win, outdir / "license_licensed.png")

    win.set_demo_scenario("expired")
    win.update_now(6)
    grab(win, outdir / "license_expired.png")

    win.navigate("log", animate=False)
    win.update_now(8)
    grab(win, outdir / "log.png")

    win.navigate("about", animate=False)
    win.update_now(8)
    grab(win, outdir / "about.png")

    # --- minimum window size ----------------------------------------------
    win.toasts.clear()
    win.navigate("patch", animate=False)
    win.set_demo_scenario("licensed")
    settle_patch(win)
    win.root.geometry("900x620")
    win.update_now(10)
    grab(win, outdir / "patch_min_size_900x620.png", settle=0.5)

    win.root.destroy()


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    out = Path(argv[0]) if argv else Path(__file__).resolve().parents[3] / "docs" / "screenshots"
    run(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
