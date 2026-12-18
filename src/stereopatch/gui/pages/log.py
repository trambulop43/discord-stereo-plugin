"""Log page: monospace live log with copy / clear."""
from __future__ import annotations

import tkinter as tk

from .. import theme
from ..theme import S
from ..viewmodel import LogLine
from ..widgets import Button, make_textbox
from .base import Page

_LEVEL_COLORS = {
    "info": theme.TEXT_2,
    "step": theme.CYAN,
    "ok": theme.OK,
    "warn": theme.WARN,
    "error": theme.ERROR,
}


class LogPage(Page):
    key = "log"
    title = "Log"
    subtitle = "Everything the patcher does is written here."
    max_width = 1200

    def __init__(self, app, parent):
        super().__init__(app, parent)
        # fixed-height body: the textbox scrolls itself, not the page
        self.copy_btn = Button(self.head_right, "Copy", self._copy, kind="secondary", icon="copy", height=38,
                               bg=theme.BG, padx=14)
        self.copy_btn.pack(side="left", padx=(0, S(8)))
        self.clear_btn = Button(self.head_right, "Clear", self._clear, kind="ghost", icon="trash", height=38,
                                bg=theme.BG, padx=14)
        self.clear_btn.pack(side="left")
        self.view = make_textbox(self.col, height=360)
        self.view.pack(fill="both", expand=True, padx=S(self.bleed))
        self.box = self.view.text
        self.scroll.canvas.bind("<Configure>", self._fit, add="+")
        self.box.bind("<Key>", self._block_edit)
        for level, color in _LEVEL_COLORS.items():
            self.box.tag_config(level, foreground=color)
        self.box.tag_config("ts", foreground=theme.TEXT_3)
        for line in app.log.lines():
            self._append(line)
        self.box.configure(state="disabled")
        app.log.subscribe(lambda line: app.runner.post(lambda: self._append(line)))

    def _fit(self, e: tk.Event) -> None:
        """Make the log fill the window (the textbox scrolls itself)."""
        header = self.head.winfo_reqheight() + S(26 + 30 + theme.GAP)
        self.view.set_height(e.height - header)

    def _block_edit(self, e: tk.Event):
        # read-only, but keep Ctrl+C / Ctrl+A / navigation working
        if (e.state & 0x4) and e.keysym.lower() in ("c", "a"):
            return None
        if e.keysym in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next"):
            return None
        return "break"

    def _append(self, line: LogLine) -> None:
        self.box.configure(state="normal")
        self.box.insert("end", line.ts + "  ", "ts")
        self.box.insert("end", line.text + "\n", line.level)
        self.box.configure(state="disabled")
        self.box.see("end")

    def _copy(self) -> None:
        root = self.winfo_toplevel()
        root.clipboard_clear()
        root.clipboard_append(self.app.log.as_text())
        root.update()
        self.app.toasts.show("Log copied to the clipboard.", "ok")

    def _clear(self) -> None:
        self.app.log.clear()
        self.box.configure(state="normal")
        self.box.delete("1.0", "end")
        self.box.configure(state="disabled")
