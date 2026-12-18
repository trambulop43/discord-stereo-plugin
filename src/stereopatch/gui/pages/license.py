"""License page: state, machine id (copy), key entry + activate."""
from __future__ import annotations

import tkinter as tk
from typing import Optional

from PIL import ImageTk

from .. import render, theme
from ..theme import S
from ..viewmodel import (
    BackendError,
    LicenseInfo,
    clean_token,
    format_machine_id,
    license_badge,
    license_headline,
    looks_like_token,
)
from ..widgets import Button, Card, Pill, WrapLabel, divider, label, make_entry
from .base import Page

_STATE_STYLE = {
    "licensed": ("check", "ok"),
    "none": ("license", "accent"),
    "expired": ("alert", "warn"),
    "invalid": ("error", "error"),
}


class LicensePage(Page):
    key = "license"
    title = "License"
    subtitle = "Patching needs a key issued by the developer. Turning off and restoring never do."

    def __init__(self, app, parent):
        super().__init__(app, parent)
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._mid = ""
        self._build_state()
        self._build_machine()
        self._build_activate()
        self.render(app.license)
        self._load_machine_id()

    # ------------------------------------------------------------------ build
    def _build_state(self) -> None:
        card = self.state_card = Card(self.col, pad=20, pad_y=18)
        b = card.body
        self.icon_lbl = tk.Label(b, bg=theme.SURFACE, bd=0)
        self.icon_lbl.pack(side="left", padx=(0, S(16)))
        self.badge = Pill(b, "Not activated", "muted", bg=theme.SURFACE, height=28, role="label")
        self.badge.pack(side="right", anchor="n")
        mid = tk.Frame(b, bg=theme.SURFACE)
        mid.pack(side="left", fill="x", expand=True)
        self.state_title = label(mid, "", "title", theme.TEXT, theme.SURFACE)
        self.state_title.pack(fill="x")
        self.state_detail = WrapLabel(mid, "", "label", theme.TEXT_2, theme.SURFACE)
        self.state_detail.pack(fill="x", pady=(S(3), 0), padx=(0, S(16)))
        self.add(card)

    def _build_machine(self) -> None:
        card = Card(self.col, pad=20, pad_y=18)
        b = card.body
        label(b, "Your machine ID", "heading", theme.TEXT, theme.SURFACE).pack(fill="x")
        WrapLabel(b, "Send this to the developer to request a key. It identifies this PC without revealing "
                     "anything personal.", "label", theme.TEXT_3, theme.SURFACE).pack(fill="x", pady=(S(3), S(12)))
        row = tk.Frame(b, bg=theme.SURFACE)
        row.pack(fill="x")
        self.copy_btn = Button(row, "Copy", self._copy, kind="secondary", icon="copy", height=44, bg=theme.SURFACE,
                               width=104)
        self.copy_btn.pack(side="right", padx=(S(10), 0), anchor="n")
        box = Card(row, fill=theme.SURFACE_2, border=theme.BORDER, bg=theme.SURFACE, radius=10, pad=14, pad_y=11)
        box.pack(side="left", fill="x", expand=True)
        self.mid_label = label(box.body, "loading\u2026", "mono", theme.TEXT, theme.SURFACE_2)
        self.mid_label.pack(fill="x")
        self.add(card)

    def _build_activate(self) -> None:
        card = self.activate_card = Card(self.col, pad=20, pad_y=18)
        b = card.body
        self.act_title = label(b, "Activate", "heading", theme.TEXT, theme.SURFACE)
        self.act_title.pack(fill="x")
        WrapLabel(b, "Paste the key you received from the developer.", "label", theme.TEXT_3,
                  theme.SURFACE).pack(fill="x", pady=(S(3), S(12)))
        row = tk.Frame(b, bg=theme.SURFACE)
        row.pack(fill="x")
        self.activate_btn = Button(row, "Activate", self._activate, kind="primary", height=44, width=120,
                                   bg=theme.SURFACE, padx=18)
        self.activate_btn.pack(side="right", padx=(S(6), 0))
        self.paste_btn = Button(row, "Paste", self._paste, kind="ghost", icon="paste", height=44, bg=theme.SURFACE,
                                padx=14)
        self.paste_btn.pack(side="right", padx=(S(8), 0))
        self.entry = make_entry(row, "Paste license key here", height=44)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self._activate())
        self.msg = WrapLabel(b, "", "label", theme.TEXT_3, theme.SURFACE)   # packed only while it has text
        self.add(card)

    # ------------------------------------------------------------------ state
    def render(self, info: LicenseInfo) -> None:
        icon, tone = _STATE_STYLE.get(info.state, _STATE_STYLE["none"])
        fg, soft = theme.TONES[tone]
        tile = render.rounded_rect(S(52), S(52), S(15), soft, theme.mix(soft, fg, 0.35), 1).copy()
        g = render.icon(icon, S(28), fg)
        tile.alpha_composite(g, ((tile.width - g.width) // 2, (tile.height - g.height) // 2))
        self._photo = ImageTk.PhotoImage(tile)
        self.icon_lbl.configure(image=self._photo)
        title, detail = license_headline(info)
        if info.state == "licensed" and info.features:
            detail = f"Patching is unlocked on this machine. Includes: {', '.join(info.features)}."
        self.state_title.configure(text=title)
        self.state_detail.configure(text=detail)
        pill = license_badge(info)
        self.badge.set(pill.text, pill.tone)
        self.act_title.configure(text="Replace key" if info.state == "licensed" else "Activate")

    def on_license_changed(self) -> None:
        self.render(self.app.license)

    def on_show(self) -> None:
        self.app.reload_license()
        self.after(60, self.entry.focus_set) if not self.app.license.valid else None

    def _load_machine_id(self) -> None:
        self.app.runner.submit(self.app.backend.machine_id, self._got_mid,
                               lambda e: self.mid_label.configure(text="unavailable", fg=theme.ERROR))

    def _got_mid(self, mid: str) -> None:
        self._mid = mid
        self.mid_label.configure(text=format_machine_id(mid))

    # ---------------------------------------------------------------- actions
    def _copy(self) -> None:
        if not self._mid:
            return
        root = self.winfo_toplevel()
        root.clipboard_clear()
        root.clipboard_append(self._mid)
        root.update()
        self.copy_btn.set_text("Copied")
        self.copy_btn.set_icon("check")
        self.app.toasts.show("Machine ID copied. Send it to the developer.", "ok")
        self.after(1800, lambda: (self.copy_btn.set_text("Copy"), self.copy_btn.set_icon("copy")))

    def _paste(self) -> None:
        try:
            text = self.winfo_toplevel().clipboard_get()
        except tk.TclError:
            self._message("The clipboard is empty.", "warn")
            return
        self.entry.delete(0, "end")
        self.entry.insert(0, clean_token(text))
        self.entry.focus_set()

    def _message(self, text: str, tone: str = "muted") -> None:
        fg = theme.TONES.get(tone, theme.TONES["muted"])[0]
        self.msg.configure(text=text, fg=fg)
        if text:
            self.msg.pack(fill="x", pady=(S(10), 0))
        else:
            self.msg.pack_forget()

    def _activate(self) -> None:
        token = clean_token(self.entry.get())
        if not token:
            self._message("Paste your key first.", "warn")
            self.entry.focus_set()
            return
        if not looks_like_token(token):
            self._message("That does not look like a license key. Keys are one long line containing a single dot.",
                          "error")
            return
        self.activate_btn.set_enabled(False)
        self.activate_btn.set_text("Checking\u2026")
        self._message("Verifying key\u2026", "muted")
        self.app.log.add("info", "Verifying license key\u2026")
        backend = self.app.backend
        self.app.runner.submit(lambda: backend.activate(token), self._done, self._error)

    def _reset_btn(self) -> None:
        self.activate_btn.set_enabled(True)
        self.activate_btn.set_text("Activate")

    def _done(self, info: LicenseInfo) -> None:
        self._reset_btn()
        if info.valid:
            self.entry.delete(0, "end")
            self._message("Key accepted. Patching is unlocked.", "ok")
            self.app.log.add("ok", "License activated.")
            self.app.toasts.show("Patching is unlocked on this machine.", "ok", "License activated")
            self.app.set_license(info)
        else:
            reason = info.reason or "The key was not accepted."
            self._message(f"Not accepted: {reason}", "error")
            self.app.log.add("error", f"License rejected: {reason}")
            self.app.toasts.show(reason, "error", "Key not accepted")

    def _error(self, exc: BaseException) -> None:
        self._reset_btn()
        text = str(exc) or type(exc).__name__
        self._message(f"Could not activate: {text}", "error")
        self.app.log.add("error", f"Activation failed: {text}")
        self.app.toasts.show(text, "error", "Activation failed")
