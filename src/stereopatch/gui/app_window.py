"""Main window: sidebar navigation, page host, toasts, background-work pump."""
from __future__ import annotations

import sys
import tkinter as tk
from typing import Callable, Dict, List, Optional

from PIL import ImageTk

from . import __version__, render, theme
from .backend import Backend
from .runner import TaskRunner
from .theme import S
from .viewmodel import LicenseInfo, LogBuffer
from .widgets import NavButton, Pill, ToastManager, confirm_dialog, label, set_dark_titlebar, tween

SIDEBAR_BG = "#0B0D12"

NAV = (
    ("patch", "Patch", "patch"),
    ("license", "License", "license"),
    ("log", "Log", "log"),
    ("about", "About", "about"),
)


class AppWindow:
    def __init__(self, backend: Backend, *, start_page: str = "patch", size: Optional[tuple] = None,
                 fade: bool = True, log: Optional[LogBuffer] = None):
        theme.enable_dpi_awareness()
        self._set_app_id()
        self.root = tk.Tk()
        self.root.withdraw()          # the dark title bar only repaints if applied while hidden
        theme.init(self.root)
        self.backend = backend
        self.runner = TaskRunner()
        self.log = log or LogBuffer()
        self.license: LicenseInfo = self._safe_license()
        self._license_listeners: List[Callable[[], None]] = []
        self.pages: Dict[str, object] = {}
        self.nav: Dict[str, NavButton] = {}
        self.current: Optional[str] = None
        self._building = True

        root = self.root
        root.title("StereoPatch")
        root.configure(bg=theme.BG)
        w, h = size or (theme.WIN_W, theme.WIN_H)
        root.minsize(S(theme.MIN_W), S(theme.MIN_H))
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(S(w), sw - S(40)), min(S(h), sh - S(80))
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self._icon = ImageTk.PhotoImage(render.app_icon(64))
        root.iconphoto(True, self._icon)
        if fade:
            root.attributes("-alpha", 0.0)

        self._build_sidebar()
        self.content = tk.Frame(root, bg=theme.BG, bd=0, highlightthickness=0)
        self.content.pack(side="left", fill="both", expand=True)
        self.toasts = ToastManager(root)
        self._build_pages()

        for i, (key, _t, _i) in enumerate(NAV, start=1):
            root.bind(f"<Control-Key-{i}>", lambda e, k=key: self.navigate(k))
        root.bind("<F5>", lambda e: self.pages["patch"].reload())
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.log.add("info", f"StereoPatch {__version__} started ({'demo' if backend.demo else 'live'} backend).")
        if backend.demo and not getattr(backend, "forced", True):
            self.log.add("warn", "Core modules (app, license, discovery) were not found; using the demo backend. "
                                 "Nothing will be changed.")
        self._building = False
        self.navigate(start_page, animate=False)
        root.update_idletasks()
        set_dark_titlebar(root)
        root.deiconify()
        root.after(30, self._pump)
        if fade:
            root.update_idletasks()
            root.after(40, lambda: tween(root, 220, lambda p: root.attributes("-alpha", p)))

    # ------------------------------------------------------------------ setup
    @staticmethod
    def _set_app_id() -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StereoPatch.Gui")
        except Exception:  # pragma: no cover
            pass

    def _safe_license(self) -> LicenseInfo:
        try:
            return self.backend.get_license()
        except Exception as exc:  # never fail to start because of the licence module
            return LicenseInfo(state="invalid", valid=False, reason=str(exc))

    def _build_sidebar(self) -> None:
        sb = tk.Frame(self.root, bg=SIDEBAR_BG, width=S(theme.SIDEBAR_W), bd=0, highlightthickness=0)
        sb.pack(side="left", fill="y")
        sb.pack_propagate(False)
        tk.Frame(self.root, bg=theme.BORDER, width=1, bd=0).pack(side="left", fill="y")
        self.sidebar = sb

        brand = tk.Frame(sb, bg=SIDEBAR_BG)
        brand.pack(fill="x", padx=S(18), pady=(S(24), S(26)))
        self._brand_img = ImageTk.PhotoImage(render.logo_mark(S(38)))
        tk.Label(brand, image=self._brand_img, bg=SIDEBAR_BG, bd=0).pack(side="left")
        words = tk.Frame(brand, bg=SIDEBAR_BG)
        words.pack(side="left", padx=(S(11), 0))
        label(words, "StereoPatch", "heading", theme.TEXT, SIDEBAR_BG).pack(fill="x")
        label(words, "voice module", "caption", theme.TEXT_3, SIDEBAR_BG).pack(fill="x")

        nav = tk.Frame(sb, bg=SIDEBAR_BG)
        nav.pack(fill="x", padx=S(12))
        buttons: List[NavButton] = []
        for key, text, icon in NAV:
            b = NavButton(nav, text, icon, lambda k=key: self.navigate(k), bg=SIDEBAR_BG,
                          width=theme.SIDEBAR_W - 25)
            b.pack(pady=(0, S(4)))
            self.nav[key] = b
            buttons.append(b)
        for i, b in enumerate(buttons):
            b.bind("<Down>", lambda e, i=i: buttons[(i + 1) % len(buttons)].focus_set())
            b.bind("<Up>", lambda e, i=i: buttons[(i - 1) % len(buttons)].focus_set())

        bottom = tk.Frame(sb, bg=SIDEBAR_BG)
        bottom.pack(side="bottom", fill="x", padx=S(18), pady=(0, S(20)))
        self.version_label = label(bottom, f"v{__version__}", "caption", theme.TEXT_3, SIDEBAR_BG)
        self.version_label.pack(side="bottom", anchor="w", pady=(S(10), 0))
        self.lic_pill = Pill(bottom, "Not activated", "muted", bg=SIDEBAR_BG, height=26, role="caption_bold")
        self.lic_pill.pack(side="bottom", anchor="w")
        if self.backend.demo:
            Pill(bottom, "DEMO MODE", "info", bg=SIDEBAR_BG, height=24, role="caption_bold",
                 dot=False).pack(side="bottom", anchor="w", pady=(0, S(8)))
        self._update_sidebar_license()

    def _build_pages(self) -> None:
        from .pages.about import AboutPage
        from .pages.license import LicensePage
        from .pages.log import LogPage
        from .pages.patch import PatchPage

        for cls in (PatchPage, LicensePage, LogPage, AboutPage):
            self.pages[cls.key] = cls(self, self.content)

    # ----------------------------------------------------------------- public
    def navigate(self, key: str, animate: bool = True) -> None:
        if key not in self.pages or key == self.current:
            return
        old = self.pages.get(self.current) if self.current else None
        page = self.pages[key]
        if old is not None:
            old.place_forget()
        page.place(x=S(16) if animate else 0, y=0, relwidth=1.0, relheight=1.0)
        page.lift()
        self.current = key
        for k, b in self.nav.items():
            b.set_active(k == key)
        page.scroll.scroll_top()
        page.on_show()
        if animate:
            tween(page, 170, lambda p: page.place_configure(x=int(S(16) * (1 - p))))

    def confirm(self, title: str, message: str, confirm_text: str = "Continue", *, danger: bool = False,
                detail: Optional[str] = None) -> bool:
        return confirm_dialog(self.root, title, message, confirm_text, danger=danger, detail=detail)

    def set_license(self, info: LicenseInfo) -> None:
        self.license = info
        self._update_sidebar_license()
        for page in self.pages.values():
            page.on_license_changed()

    def reload_license(self) -> None:
        self.runner.submit(self.backend.get_license, self._license_loaded,
                           lambda e: self.log.add("error", f"License check failed: {e}"))

    def _license_loaded(self, info: LicenseInfo) -> None:
        if info != self.license:
            self.set_license(info)

    def set_demo_scenario(self, name: str) -> None:
        if not self.backend.demo or not hasattr(self.backend, "set_scenario"):
            return
        self.backend.set_scenario(name)  # type: ignore[attr-defined]
        self.log.add("info", f"Demo scenario: {name}")
        self.set_license(self._safe_license())
        patch = self.pages["patch"]
        patch.busy = False
        patch.index = 0
        patch.loaded = False
        patch.reload()

    def _update_sidebar_license(self) -> None:
        info = self.license
        if info.state == "licensed":
            self.lic_pill.set("Licensed", "ok")
        elif info.state == "expired":
            self.lic_pill.set("License expired", "warn")
        elif info.state == "invalid":
            self.lic_pill.set("License invalid", "error")
        else:
            self.lic_pill.set("Locked", "accent")

    # ------------------------------------------------------------------ loop
    def _pump(self) -> None:
        self.runner.pump()
        self.root.after(30, self._pump)

    def _on_close(self) -> None:
        if self.runner.busy:
            if not self.confirm("Work in progress",
                                "A task is still running. Quitting now may leave Discord closed. Quit anyway?",
                                "Quit", danger=True):
                return
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0

    def update_now(self, rounds: int = 4) -> None:
        """Process pending events (used by the screenshot tool and tests)."""
        for _ in range(rounds):
            self.root.update_idletasks()
            self.runner.pump()
            self.root.update()


def run(demo: bool = False, scenario: str = "licensed", start_page: str = "patch",
        size: Optional[tuple] = None, delay: float = 0.6) -> int:
    from .backend import get_backend

    backend = get_backend(demo=demo, scenario=scenario, delay=delay)
    return AppWindow(backend, start_page=start_page, size=size).run()
