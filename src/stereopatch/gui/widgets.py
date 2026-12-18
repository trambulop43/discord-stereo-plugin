"""Reusable GUI components (canvas based, anti-aliased through ``render``).

Everything here is DPI aware (sizes go through ``theme.S``), keyboard
operable (Tab to focus, Space/Enter to activate) and shows a cyan focus ring.
"""
from __future__ import annotations

import sys
import tkinter as tk
from typing import Callable, Dict, List, Optional, Tuple

from PIL import ImageTk

from . import render, theme
from .theme import S

Command = Optional[Callable[[], None]]


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def tween(widget: tk.Misc, ms: int, step: Callable[[float], None],
          done: Optional[Callable[[], None]] = None, fps: int = 60) -> None:
    """Run *step(progress 0..1, eased)* for *ms* via after() (never blocks)."""
    frames = max(1, int(ms / (1000 / fps)))
    delay = max(1, int(ms / frames))

    def tick(i: int = 1) -> None:
        try:
            if not widget.winfo_exists():
                return
        except tk.TclError:
            return
        step(theme.ease_out(i / frames))
        if i < frames:
            widget.after(delay, tick, i + 1)
        elif done:
            done()

    tick()


def label(parent: tk.Misc, text: str = "", role: str = "body", fg: str = theme.TEXT,
          bg: str = theme.BG, **kw) -> tk.Label:
    kw.setdefault("anchor", "w")
    kw.setdefault("justify", "left")
    return tk.Label(parent, text=text, font=theme.font(role), fg=fg, bg=bg, bd=0,
                    highlightthickness=0, **kw)


class WrapLabel(tk.Label):
    """Label that re-wraps to its own width (for resizable layouts)."""

    def __init__(self, parent: tk.Misc, text: str = "", role: str = "body", fg: str = theme.TEXT_2,
                 bg: str = theme.BG, **kw):
        kw.setdefault("anchor", "w")
        kw.setdefault("justify", "left")
        super().__init__(parent, text=text, font=theme.font(role), fg=fg, bg=bg, bd=0,
                         highlightthickness=0, **kw)
        self.bind("<Configure>", self._rewrap)

    def _rewrap(self, e: tk.Event) -> None:
        w = max(S(40), e.width)
        if int(str(self.cget("wraplength")) or 0) != w:
            self.configure(wraplength=w)


def divider(parent: tk.Misc, bg: str = theme.BORDER) -> tk.Frame:
    return tk.Frame(parent, height=1, bg=bg, bd=0, highlightthickness=0)


def spacer(parent: tk.Misc, h: int, bg: str = theme.BG) -> tk.Frame:
    return tk.Frame(parent, height=S(h), width=1, bg=bg, bd=0, highlightthickness=0)


def set_dark_titlebar(window: tk.Misc) -> None:
    """Dark title bar on Windows 10 20H1+/11 (best effort, silent on failure)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        window.update_idletasks()
        user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
        vp = ctypes.c_void_p
        user32.GetParent.restype, user32.GetParent.argtypes = vp, [vp]
        user32.SetWindowPos.argtypes = [vp, vp, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        dwm.DwmSetWindowAttribute.argtypes = [vp, ctypes.c_uint, vp, ctypes.c_uint]
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()

        def attr(code: int, value: int) -> int:
            v = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hwnd, code, ctypes.byref(v), 4)

        if attr(20, 1) != 0:       # DWMWA_USE_IMMERSIVE_DARK_MODE (build 18985+)
            attr(19, 1)            # same flag on early 20H1 builds
        r, g, b = theme.hex_to_rgb(theme.BG)
        attr(35, r | (g << 8) | (b << 16))                       # Win11: caption colour
        r, g, b = theme.hex_to_rgb(theme.TEXT_2)
        attr(36, r | (g << 8) | (b << 16))                       # Win11: caption text colour
        # repaint the non-client area so the change shows without a resize
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0010 | 0x0020)
    except Exception:  # pragma: no cover
        pass


# --------------------------------------------------------------------------
# Card: rounded 9-slice surface that sizes to its content
# --------------------------------------------------------------------------


class Card(tk.Canvas):
    """Rounded, bordered surface. Put children in ``card.body`` (a plain Frame)."""

    def __init__(self, master: tk.Misc, *, fill: str = theme.SURFACE, border: str = theme.BORDER,
                 bg: str = theme.BG, radius: int = theme.RADIUS_CARD, pad: int = theme.PAD_CARD,
                 pad_y: Optional[int] = None, accent: Optional[str] = None):
        super().__init__(master, bg=bg, highlightthickness=0, bd=0, height=S(40))
        self.fill, self.base_border, self.accent = fill, border, accent
        self.border = theme.mix(border, accent, 0.45) if accent else border
        self.r = S(radius)
        self.px = S(pad)
        self.py = S(pad if pad_y is None else pad_y)
        self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
        self._win = self.create_window(self.px, self.py, window=self.body, anchor="nw")
        self._tiles: List[ImageTk.PhotoImage] = []
        self._size = (0, 0)
        self.body.bind("<Configure>", self._on_body)
        self.bind("<Configure>", self._on_self)

    def _on_body(self, e: tk.Event) -> None:
        want = e.height + 2 * self.py
        if abs(int(self.cget("height")) - want) > 0:
            self.configure(height=want)

    def _on_self(self, e: tk.Event) -> None:
        self.itemconfigure(self._win, width=max(1, e.width - 2 * self.px))
        if (e.width, e.height) != self._size:
            self._size = (e.width, e.height)
            self._draw(e.width, e.height)

    def set_accent(self, color: Optional[str]) -> None:
        if color != self.accent:
            self.accent = color
            self.border = theme.mix(self.base_border, color, 0.45) if color else self.base_border
            if self._size[0]:
                self._draw(*self._size)

    def _draw(self, w: int, h: int) -> None:
        self.delete("bg")
        r, b = self.r, max(1, S(1))
        r = min(r, w // 2, h // 2)
        if r < 2:
            return
        self.create_rectangle(0, r, w, h - r, fill=self.fill, outline="", tags="bg")
        self.create_rectangle(r, 0, w - r, h, fill=self.fill, outline="", tags="bg")
        for box in ((r, 0, w - r, b), (r, h - b, w - r, h), (0, r, b, h - r), (w - b, r, w, h - r)):
            self.create_rectangle(*box, fill=self.border, outline="", tags="bg")
        tiles = render.card_corners(r, self.fill, self.border, b)
        self._tiles = [ImageTk.PhotoImage(t) for t in tiles]
        for img, pos in zip(self._tiles, ((0, 0), (w - r, 0), (0, h - r), (w - r, h - r))):
            self.create_image(*pos, image=img, anchor="nw", tags="bg")
        self.tag_lower("bg")


# --------------------------------------------------------------------------
# Button
# --------------------------------------------------------------------------


class Button(tk.Canvas):
    """kinds: primary (gradient + glow), secondary, ghost, danger."""

    def __init__(self, master: tk.Misc, text: str = "", command: Command = None, *,
                 kind: str = "secondary", icon: Optional[str] = None, width: Optional[int] = None,
                 height: int = 40, bg: str = theme.BG, role: str = "button", padx: int = 18,
                 fill_x: bool = False):
        self.kind = kind
        self.command = command
        self._text = text
        self._icon_name = icon
        self._role = role
        self._bg = bg
        self.h = S(height)
        self._padx = S(padx)
        self.margin = S(10) if kind == "primary" else 0
        self._fixed_w = S(width) if width else None
        self._fill_x = fill_x
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._focus = False
        self._photos: Dict[tuple, ImageTk.PhotoImage] = {}
        self._icon_cache: Dict[str, ImageTk.PhotoImage] = {}
        self.w = self._natural_w()
        super().__init__(master, width=self.w + 2 * self.margin, height=self.h + 2 * self.margin, bg=bg,
                         highlightthickness=0, bd=0, takefocus=1, cursor="hand2")
        self._bgitem = self.create_image(0, 0, anchor="nw")
        self._iconitem = self.create_image(0, 0, anchor="w")
        self._textitem = self.create_text(0, 0, anchor="w", text=text, font=theme.font(role))
        if fill_x:
            self.bind("<Configure>", self._on_resize)
        for seq, fn in (("<Enter>", self._enter), ("<Leave>", self._leave),
                        ("<ButtonPress-1>", self._press), ("<ButtonRelease-1>", self._release),
                        ("<FocusIn>", self._focus_in), ("<FocusOut>", self._focus_out),
                        ("<Return>", self._key), ("<KP_Enter>", self._key),
                        ("<space>", self._key_down), ("<KeyRelease-space>", self._key_up)):
            self.bind(seq, fn)
        self._render()

    # -- geometry -----------------------------------------------------------
    def _icon_px(self) -> int:
        return S(18) if self._icon_name else 0

    def _natural_w(self) -> int:
        tw = theme.font(self._role).measure(self._text) if self._text else 0
        iw = self._icon_px()
        gap = S(8) if (iw and tw) else 0
        return self._fixed_w or (tw + iw + gap + 2 * self._padx)

    def _on_resize(self, e: tk.Event) -> None:
        w = max(S(40), e.width - 2 * self.margin)
        if w != self.w:
            self.w = w
            self._render()

    # -- state -----------------------------------------------------------------
    def set_text(self, text: str) -> None:
        self._text = text
        if not self._fixed_w:
            self.w = self._natural_w()
            self.configure(width=self.w + 2 * self.margin)
        self._render()

    def set_icon(self, icon: Optional[str]) -> None:
        self._icon_name = icon
        self._render()

    def set_enabled(self, enabled: bool) -> None:
        if enabled != self._enabled:
            self._enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow", takefocus=1 if enabled else 0)
            self._hover = self._pressed = False
            self._render()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def invoke(self) -> None:
        if self._enabled and self.command:
            self.command()

    # -- events -----------------------------------------------------------------
    def _enter(self, _e=None) -> None:
        self._hover = True
        self._render()

    def _leave(self, _e=None) -> None:
        self._hover = self._pressed = False
        self._render()

    def _press(self, _e=None) -> None:
        if self._enabled:
            self.focus_set()
            self._pressed = True
            self._render()

    def _release(self, e: tk.Event) -> None:
        was = self._pressed
        self._pressed = False
        self._render()
        if was and self._enabled and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.invoke()

    def _focus_in(self, _e=None) -> None:
        self._focus = True
        self._render()

    def _focus_out(self, _e=None) -> None:
        self._focus = False
        self._pressed = False
        self._render()

    def _key(self, _e=None) -> str:
        self.invoke()
        return "break"

    def _key_down(self, _e=None) -> str:
        if self._enabled:
            self._pressed = True
            self._render()
        return "break"

    def _key_up(self, _e=None) -> str:
        if self._pressed:
            self._pressed = False
            self._render()
            self.invoke()
        return "break"

    # -- drawing ----------------------------------------------------------------
    def _palette(self) -> Tuple[Optional[str], Optional[str], str]:
        """(fill, border, text colour) for kind/state; fill None = gradient."""
        k = self.kind
        st = "disabled" if not self._enabled else "pressed" if self._pressed else "hover" if self._hover else "normal"
        if k == "primary":
            text = theme.TEXT_ON_ACCENT if st != "disabled" else theme.TEXT_3
            return None, None, text
        if k == "danger":
            table = {"normal": (self._bg, theme.mix(theme.ERROR, self._bg, 0.55), theme.ERROR),
                     "hover": (theme.ERROR_SOFT, theme.ERROR, theme.ERROR),
                     "pressed": (theme.mix(theme.ERROR_SOFT, theme.BG, 0.4), theme.ERROR, theme.ERROR),
                     "disabled": (self._bg, theme.BORDER, theme.TEXT_3)}
            return table[st]
        if k == "ghost":
            table = {"normal": (self._bg, None, theme.TEXT_2),
                     "hover": (theme.SURFACE_2, None, theme.TEXT),
                     "pressed": (theme.SURFACE, None, theme.TEXT),
                     "disabled": (self._bg, None, theme.TEXT_3)}
            return table[st]
        table = {"normal": (theme.SURFACE_2, theme.BORDER_STRONG, theme.TEXT),
                 "hover": (theme.SURFACE_3, theme.mix(theme.BORDER_STRONG, theme.TEXT_3, 0.45), theme.TEXT),
                 "pressed": (theme.SURFACE, theme.BORDER, theme.TEXT),
                 "disabled": (theme.mix(theme.SURFACE_2, theme.BG, 0.5), theme.BORDER, theme.TEXT_3)}
        return table[st]

    def _image(self) -> ImageTk.PhotoImage:
        fill, border, _ = self._palette()
        ring = theme.FOCUS_RING if self._focus and self._enabled else None
        r = S(theme.RADIUS_CONTROL if self.kind != "primary" else 12)
        if self.kind == "primary":
            if not self._enabled:
                grad = (theme.mix(theme.ACCENT_LO, theme.BG, 0.72), theme.mix(theme.ACCENT_HI, theme.BG, 0.72))
                glow = None
            elif self._pressed:
                grad = (theme.ACCENT_PRESSED, theme.mix(theme.ACCENT_PRESSED, theme.ACCENT_HI, 0.5))
                glow = theme.ACCENT
            elif self._hover:
                grad = (theme.mix(theme.ACCENT_LO, "#FFFFFF", 0.10), theme.mix(theme.ACCENT_HI, "#FFFFFF", 0.12))
                glow = theme.mix(theme.ACCENT, theme.CYAN, 0.35)
            else:
                grad = (theme.ACCENT_LO, theme.ACCENT_HI)
                glow = theme.ACCENT
            pil = render.glow_button(self.w, self.h, r, grad, glow, self.margin, ring)
        else:
            pil = render.flat_button(self.w, self.h, r, fill or self._bg, border, ring)
        key = (id(pil),)
        photo = self._photos.get(key)
        if photo is None:
            photo = ImageTk.PhotoImage(pil)
            self._photos[key] = photo
        return photo

    def _render(self) -> None:
        if not self.winfo_exists():
            return
        total_w, total_h = self.w + 2 * self.margin, self.h + 2 * self.margin
        self.itemconfigure(self._bgitem, image=self._image())
        _, _, color = self._palette()
        font = theme.font(self._role)
        tw = font.measure(self._text) if self._text else 0
        iw = self._icon_px()
        gap = S(8) if (iw and tw) else 0
        start = (total_w - (tw + iw + gap)) / 2
        cy = total_h / 2 + (S(1) if self._pressed and self._enabled else 0)
        if self._icon_name:
            key = f"{self._icon_name}:{color}"
            ph = self._icon_cache.get(key)
            if ph is None:
                ph = ImageTk.PhotoImage(render.icon(self._icon_name, iw, color))
                self._icon_cache[key] = ph
            self.itemconfigure(self._iconitem, image=ph, state="normal")
            self.coords(self._iconitem, start, cy)
        else:
            self.itemconfigure(self._iconitem, state="hidden")
        self.itemconfigure(self._textitem, text=self._text, fill=color, state="normal" if self._text else "hidden")
        self.coords(self._textitem, start + iw + gap, cy)
        if not self._fill_x:
            self.configure(width=total_w)


# --------------------------------------------------------------------------
# Switch (iOS style)
# --------------------------------------------------------------------------


class Switch(tk.Canvas):
    """Animated toggle. ``command(new_value)`` fires on user action.

    With ``optimistic=False`` the knob does not move on click; the owner calls
    :meth:`set` once the action actually happened (used by the master switch).
    """

    def __init__(self, master: tk.Misc, value: bool = False, command: Optional[Callable[[bool], None]] = None,
                 *, bg: str = theme.SURFACE, size: str = "normal", optimistic: bool = True,
                 on_color: str = theme.ACCENT):
        dims = {"normal": (46, 26), "large": (62, 34)}[size]
        self.w, self.h = S(dims[0]), S(dims[1])
        self.command = command
        self.optimistic = optimistic
        self._on_color = on_color
        self._value = bool(value)
        self._t = 1.0 if value else 0.0
        self._enabled = True
        self._focus = False
        self._anim_id = 0
        self._photos: Dict[tuple, ImageTk.PhotoImage] = {}
        super().__init__(master, width=self.w, height=self.h, bg=bg, highlightthickness=0, bd=0,
                         takefocus=1, cursor="hand2")
        self._item = self.create_image(0, 0, anchor="nw")
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<ButtonPress-1>", lambda e: self.focus_set() if self._enabled else None)
        self.bind("<space>", self._key)
        self.bind("<Return>", self._key)
        self.bind("<FocusIn>", lambda e: self._set_focus(True))
        self.bind("<FocusOut>", lambda e: self._set_focus(False))
        self._draw()

    def get(self) -> bool:
        return self._value

    def set(self, value: bool, animate: bool = True) -> None:
        value = bool(value)
        if value == self._value and (self._t in (0.0, 1.0)):
            return
        self._value = value
        target = 1.0 if value else 0.0
        if not animate:
            self._t = target
            self._draw()
            return
        start = self._t
        self._anim_id += 1
        mine = self._anim_id

        def step(p: float) -> None:
            if mine != self._anim_id:
                return
            self._t = start + (target - start) * p
            self._draw()

        tween(self, 150, step)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow", takefocus=1 if enabled else 0)
        self._draw()

    def _set_focus(self, v: bool) -> None:
        self._focus = v
        self._draw()

    def _click(self, e: tk.Event) -> None:
        if self._enabled and 0 <= e.x <= self.w and 0 <= e.y <= self.h:
            self.toggle()

    def _key(self, _e=None) -> str:
        if self._enabled:
            self.toggle()
        return "break"

    def toggle(self) -> None:
        new = not self._value
        if self.optimistic:
            self.set(new)
        if self.command:
            self.command(new)

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        t = round(self._t * 10) / 10
        ring = theme.FOCUS_RING if self._focus and self._enabled else None
        pil = render.switch_image(self.w, self.h, t, self._on_color, theme.SURFACE_3, "#FFFFFF", 0, ring,
                                  not self._enabled)
        key = (id(pil),)
        ph = self._photos.get(key)
        if ph is None:
            ph = self._photos[key] = ImageTk.PhotoImage(pil)
        self.itemconfigure(self._item, image=ph)


# --------------------------------------------------------------------------
# Pill / badge
# --------------------------------------------------------------------------


class Pill(tk.Canvas):
    def __init__(self, master: tk.Misc, text: str = "", tone: str = "neutral", *, bg: str = theme.SURFACE,
                 role: str = "caption_bold", dot: bool = True, height: int = 24, fg: Optional[str] = None,
                 soft: Optional[str] = None):
        self._role = role
        self._dot = dot
        self.h = S(height)
        self._override = (fg, soft)
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._dotphoto: Optional[ImageTk.PhotoImage] = None
        super().__init__(master, width=S(40), height=self.h, bg=bg, highlightthickness=0, bd=0)
        self._bgitem = self.create_image(0, 0, anchor="nw")
        self._dotitem = self.create_image(0, 0, anchor="w")
        self._textitem = self.create_text(0, 0, anchor="w", font=theme.font(role))
        self.set(text, tone)

    def set(self, text: str, tone: Optional[str] = None) -> None:
        if tone is not None:
            self._tone = tone
        fg, soft = self._override
        tfg, tsoft = theme.TONES.get(self._tone, theme.TONES["neutral"])
        fg, soft = fg or tfg, soft or tsoft
        font = theme.font(self._role)
        tw = font.measure(text)
        d = S(7) if self._dot else 0
        padl, gap, padr = S(10), (S(6) if self._dot else 0), S(11)
        w = padl + d + gap + tw + padr
        self.configure(width=w)
        self._photo = ImageTk.PhotoImage(render.chip(w, self.h, soft, theme.mix(soft, fg, 0.28)))
        self.itemconfigure(self._bgitem, image=self._photo)
        if self._dot:
            self._dotphoto = ImageTk.PhotoImage(render.rounded_rect(d, d, d // 2, fg))
            self.itemconfigure(self._dotitem, image=self._dotphoto, state="normal")
            self.coords(self._dotitem, padl, self.h / 2)
        else:
            self.itemconfigure(self._dotitem, state="hidden")
        self.itemconfigure(self._textitem, text=text, fill=fg)
        self.coords(self._textitem, padl + d + gap, self.h / 2 - 1)
        self.text = text


# --------------------------------------------------------------------------
# Progress bar + step indicator
# --------------------------------------------------------------------------


class ProgressBar(tk.Canvas):
    def __init__(self, master: tk.Misc, *, bg: str = theme.BG, height: int = 8):
        self.h = S(height)
        self._frac = 0.0
        self._shown = 0.0
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._anim = 0
        super().__init__(master, height=self.h + 6, bg=bg, highlightthickness=0, bd=0)
        self._item = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, frac: float, animate: bool = True) -> None:
        target = max(0.0, min(1.0, frac))
        start = self._shown
        self._frac = target
        self._anim += 1
        mine = self._anim
        if not animate or abs(target - start) < 0.005:
            self._shown = target
            self._draw()
            return

        def step(p: float) -> None:
            if mine == self._anim:
                self._shown = start + (target - start) * p
                self._draw()

        tween(self, 260, step)

    def _draw(self) -> None:
        w = self.winfo_width()
        if w < 20:
            return
        q = round(self._shown * 200) / 200
        pil = render.bar_image(w, self.h, q, theme.ACCENT_LO, theme.CYAN, theme.SURFACE_2)
        self._photo = ImageTk.PhotoImage(pil)
        self.itemconfigure(self._item, image=self._photo)
        self.configure(height=pil.height)


class StepIndicator(tk.Frame):
    """Row of numbered steps: done (check) / active (accent) / pending (muted)."""

    def __init__(self, master: tk.Misc, *, bg: str = theme.BG):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._bg = bg
        self._cells: List[Tuple[tk.Label, tk.Label, str]] = []
        self._photos: Dict[str, ImageTk.PhotoImage] = {}

    def set_steps(self, keys: List[str], labels: Dict[str, str]) -> None:
        for child in self.winfo_children():
            child.destroy()
        self._cells.clear()
        for i, k in enumerate(keys):
            cell = tk.Frame(self, bg=self._bg)
            cell.pack(side="left", padx=(0, S(18)))
            dot = tk.Label(cell, bg=self._bg, bd=0)
            dot.pack(side="left")
            txt = label(cell, labels.get(k, k), "caption", theme.TEXT_3, self._bg)
            txt.pack(side="left", padx=(S(6), 0))
            self._cells.append((dot, txt, k))
        self.set_active(None)

    def _dot(self, state: str) -> ImageTk.PhotoImage:
        ph = self._photos.get(state)
        if ph is None:
            d = S(16)
            if state == "done":
                base = render.rounded_rect(d, d, d // 2, theme.OK_SOFT, theme.OK, 1).copy()
                ic = render.icon("check", S(11), theme.OK)
                base.alpha_composite(ic, ((d - ic.width) // 2, (d - ic.height) // 2))
            elif state == "active":
                base = render.rounded_rect(d, d, d // 2, theme.ACCENT_SOFT, theme.ACCENT_TEXT, 2).copy()
                dd = S(6)
                dot = render.rounded_rect(dd, dd, dd // 2, theme.ACCENT_TEXT)
                base.alpha_composite(dot, ((d - dd) // 2, (d - dd) // 2))
            else:
                base = render.rounded_rect(d, d, d // 2, None, theme.BORDER_STRONG, 1)
            ph = self._photos[state] = ImageTk.PhotoImage(base)
        return ph

    def set_active(self, key: Optional[str], finished: bool = False) -> None:
        keys = [c[2] for c in self._cells]
        idx = keys.index(key) if key in keys else (len(keys) if finished else -1)
        for i, (dot, txt, _k) in enumerate(self._cells):
            if i < idx:
                dot.configure(image=self._dot("done"))
                txt.configure(fg=theme.TEXT_2)
            elif i == idx:
                dot.configure(image=self._dot("active"))
                txt.configure(fg=theme.TEXT)
            else:
                dot.configure(image=self._dot("pending"))
                txt.configure(fg=theme.TEXT_3)


# --------------------------------------------------------------------------
# Nav button (sidebar)
# --------------------------------------------------------------------------


class NavButton(tk.Canvas):
    def __init__(self, master: tk.Misc, text: str, icon: str, command: Command = None, *, bg: str = theme.BG,
                 width: int = theme.SIDEBAR_W - 24, height: int = 42):
        self.w, self.h = S(width), S(height)
        self.command = command
        self._text, self._icon = text, icon
        self._bg = bg
        self.active = False
        self._hover = self._focus = False
        self._photos: Dict[tuple, ImageTk.PhotoImage] = {}
        super().__init__(master, width=self.w, height=self.h, bg=bg, highlightthickness=0, bd=0, takefocus=1,
                         cursor="hand2")
        self._bgi = self.create_image(0, 0, anchor="nw")
        self._ico = self.create_image(S(16), self.h / 2, anchor="w")
        self._txt = self.create_text(S(46), self.h / 2, anchor="w", text=text, font=theme.font("body_bold"))
        self._bar = self.create_image(0, self.h / 2, anchor="w")
        for seq, fn in (("<Enter>", lambda e: self._set(hover=True)), ("<Leave>", lambda e: self._set(hover=False)),
                        ("<ButtonRelease-1>", self._click), ("<FocusIn>", lambda e: self._set(focus=True)),
                        ("<FocusOut>", lambda e: self._set(focus=False)), ("<Return>", self._key),
                        ("<space>", self._key)):
            self.bind(seq, fn)
        self._draw()

    def _set(self, hover: Optional[bool] = None, focus: Optional[bool] = None) -> None:
        if hover is not None:
            self._hover = hover
        if focus is not None:
            self._focus = focus
        self._draw()

    def set_active(self, active: bool) -> None:
        self.active = active
        self._draw()

    def _click(self, e: tk.Event) -> None:
        self.focus_set()
        if 0 <= e.x <= self.w and 0 <= e.y <= self.h and self.command:
            self.command()

    def _key(self, _e=None) -> str:
        if self.command:
            self.command()
        return "break"

    def _ph(self, key: tuple, make) -> ImageTk.PhotoImage:
        ph = self._photos.get(key)
        if ph is None:
            ph = self._photos[key] = ImageTk.PhotoImage(make())
        return ph

    def _draw(self) -> None:
        fill = theme.SURFACE_2 if self.active else (theme.mix(theme.BG, theme.SURFACE_2, 0.55) if self._hover else self._bg)
        ring = theme.FOCUS_RING if self._focus else None
        border = theme.BORDER if self.active else None
        self.itemconfigure(self._bgi, image=self._ph(
            ("bg", fill, ring, border),
            lambda: render.flat_button(self.w, self.h, S(10), fill, border, ring)))
        color = theme.TEXT if self.active else (theme.TEXT if self._hover else theme.TEXT_2)
        icol = theme.ACCENT_TEXT if self.active else color
        self.itemconfigure(self._ico, image=self._ph(("ic", icol), lambda: render.icon(self._icon, S(20), icol)))
        self.itemconfigure(self._txt, fill=color)
        if self.active:
            bar = self._ph(("bar",), lambda: render.rounded_rect(S(3), S(18), S(2), None, None, 1,
                                                                   grad=(theme.CYAN, theme.ACCENT_TEXT)))
            self.itemconfigure(self._bar, image=bar, state="normal")
            self.coords(self._bar, S(1), self.h / 2)
        else:
            self.itemconfigure(self._bar, state="hidden")


# --------------------------------------------------------------------------
# Chips (install selector)
# --------------------------------------------------------------------------


class ChipGroup(tk.Frame):
    """Small segmented selector (keyboard: Left/Right when focused)."""

    def __init__(self, master: tk.Misc, on_select: Callable[[int], None], *, bg: str = theme.SURFACE):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._bg = bg
        self.on_select = on_select
        self._chips: List[Button] = []
        self.index = 0

    def set_items(self, labels: List[str], index: int = 0) -> None:
        for c in self._chips:
            c.destroy()
        self._chips = []
        self.index = index
        for i, text in enumerate(labels):
            b = Button(self, text, lambda i=i: self._pick(i), kind="ghost", height=30, padx=12, bg=self._bg,
                       role="label")
            b.pack(side="left", padx=(0, S(4)))
            b.bind("<Left>", lambda e, i=i: self._move(i - 1))
            b.bind("<Right>", lambda e, i=i: self._move(i + 1))
            self._chips.append(b)
        self._style()

    def _move(self, i: int) -> None:
        if 0 <= i < len(self._chips):
            self._chips[i].focus_set()
            self._pick(i)

    def _pick(self, i: int) -> None:
        self.index = i
        self._style()
        self.on_select(i)

    def _style(self) -> None:
        for i, c in enumerate(self._chips):
            c.kind = "secondary" if i == self.index else "ghost"
            c._render()


# --------------------------------------------------------------------------
# Tooltip
# --------------------------------------------------------------------------


class Tooltip:
    def __init__(self, widget: tk.Misc, text: str, delay: int = 450):
        self.widget, self.text, self.delay = widget, text, delay
        self._after: Optional[str] = None
        self._tip: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<FocusIn>", self._schedule, add="+")
        widget.bind("<FocusOut>", self._hide, add="+")

    def set_text(self, text: str) -> None:
        self.text = text

    def _schedule(self, _e=None) -> None:
        self._hide()
        self._after = self.widget.after(self.delay, self._show)

    def _show(self) -> None:
        if self._tip or not self.text:
            return
        try:
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + S(8)
        except tk.TclError:
            return
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        frame = tk.Frame(tip, bg=theme.BORDER_STRONG, bd=0)
        frame.pack()
        tk.Label(frame, text=self.text, font=theme.font("caption"), fg=theme.TEXT, bg=theme.SURFACE_3,
                 justify="left", wraplength=S(280), padx=S(10), pady=S(7)).pack(padx=1, pady=1)
        tip.update_idletasks()
        sw = tip.winfo_screenwidth()
        x = min(x, sw - tip.winfo_reqwidth() - S(8))
        tip.wm_geometry(f"+{max(0, x)}+{y}")
        self._tip = tip

    def _hide(self, _e=None) -> None:
        if self._after:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        if self._tip:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


# --------------------------------------------------------------------------
# Toasts
# --------------------------------------------------------------------------


class ToastManager:
    """Slide-in notifications at the bottom right of the window."""

    ICONS = {"ok": "check", "error": "error", "warn": "alert", "info": "info"}

    def __init__(self, root: tk.Misc):
        self.root = root
        self._toasts: List[dict] = []

    def show(self, text: str, tone: str = "info", title: Optional[str] = None, duration: int = 4200) -> None:
        fg, soft = theme.TONES.get(tone, theme.TONES["info"])
        card = Card(self.root, fill=theme.SURFACE_2, border=theme.mix(theme.BORDER_STRONG, fg, 0.35),
                    bg=theme.BG, radius=12, pad=14, pad_y=12)
        card.configure(width=S(340))
        body = card.body
        ic = tk.Label(body, bg=theme.SURFACE_2, bd=0)
        ic._photo = ImageTk.PhotoImage(render.icon(self.ICONS.get(tone, "info"), S(20), fg))  # type: ignore[attr-defined]
        ic.configure(image=ic._photo)  # type: ignore[attr-defined]
        ic.pack(side="left", anchor="n", padx=(0, S(12)))
        col = tk.Frame(body, bg=theme.SURFACE_2)
        col.pack(side="left", fill="x", expand=True)
        if title:
            label(col, title, "body_bold", theme.TEXT, theme.SURFACE_2).pack(fill="x")
        WrapLabel(col, text, "label", theme.TEXT_2 if title else theme.TEXT, theme.SURFACE_2).pack(fill="x")
        entry = {"card": card, "offset": S(46), "dead": False}
        self._toasts.append(entry)
        for w in (card, body, col, *col.winfo_children()):
            w.bind("<Button-1>", lambda e, en=entry: self.dismiss(en), add="+")
        self._layout()
        tween(card, 190, lambda p, en=entry: self._set_offset(en, int(S(46) * (1 - p))))
        card.after(duration, lambda en=entry: self.dismiss(en))

    def clear(self) -> None:
        for en in list(self._toasts):
            en["dead"] = True
            en["card"].destroy()
        self._toasts.clear()

    def _set_offset(self, entry: dict, off: int) -> None:
        entry["offset"] = off
        self._layout()

    def dismiss(self, entry: dict) -> None:
        if entry["dead"]:
            return
        entry["dead"] = True
        card = entry["card"]

        def step(p: float) -> None:
            entry["offset"] = int(S(60) * p)
            self._layout()

        def done() -> None:
            if entry in self._toasts:
                self._toasts.remove(entry)
            card.destroy()
            self._layout()

        tween(card, 150, step, done)

    def _layout(self) -> None:
        y = S(22)
        for en in reversed(self._toasts):
            c = en["card"]
            c.update_idletasks()
            h = max(c.winfo_reqheight(), int(c.cget("height")))
            c.place(relx=1.0, rely=1.0, x=-S(24) + en["offset"], y=-y, anchor="se", width=S(340))
            c.tk.call("raise", c._w)   # Canvas.lift() is the *item* raise
            y += h + S(10)


# --------------------------------------------------------------------------
# Confirm dialog
# --------------------------------------------------------------------------


def confirm_dialog(root: tk.Misc, title: str, message: str, confirm_text: str = "Continue",
                   cancel_text: str = "Cancel", danger: bool = False, detail: Optional[str] = None) -> bool:
    """Modal confirmation. Returns True on confirm; Esc / close / Cancel -> False."""
    dlg = tk.Toplevel(root)
    dlg.withdraw()
    dlg.title(title)
    dlg.configure(bg=theme.BG)
    dlg.resizable(False, False)
    dlg.transient(root.winfo_toplevel())
    result = {"ok": False}

    outer = tk.Frame(dlg, bg=theme.BG)
    outer.pack(fill="both", expand=True, padx=S(24), pady=S(22))
    head = tk.Frame(outer, bg=theme.BG)
    head.pack(fill="x")
    tone = "error" if danger else "accent"
    fg, soft = theme.TONES[tone]
    badge = tk.Label(head, bg=theme.BG, bd=0)
    badge._photo = ImageTk.PhotoImage(  # type: ignore[attr-defined]
        render.channel_tile(S(40), fg, soft) if not danger else _icon_tile("alert", S(40), fg, soft))
    badge.configure(image=badge._photo)  # type: ignore[attr-defined]
    badge.pack(side="left", padx=(0, S(14)), anchor="n")
    col = tk.Frame(head, bg=theme.BG)
    col.pack(side="left", fill="x", expand=True)
    label(col, title, "title", theme.TEXT, theme.BG).pack(fill="x")
    tk.Label(col, text=message, font=theme.font("body"), fg=theme.TEXT_2, bg=theme.BG, justify="left",
             wraplength=S(380), anchor="w").pack(fill="x", pady=(S(6), 0))
    if detail:
        tk.Label(col, text=detail, font=theme.font("caption"), fg=theme.TEXT_3, bg=theme.BG, justify="left",
                 wraplength=S(380), anchor="w").pack(fill="x", pady=(S(10), 0))
    row = tk.Frame(outer, bg=theme.BG)
    row.pack(fill="x", pady=(S(22), 0))

    def close(ok: bool) -> None:
        result["ok"] = ok
        dlg.grab_release()
        dlg.destroy()

    confirm = Button(row, confirm_text, lambda: close(True), kind="danger" if danger else "primary",
                     height=40, bg=theme.BG)
    confirm.pack(side="right", padx=(S(8), 0))
    cancel = Button(row, cancel_text, lambda: close(False), kind="secondary", height=40, bg=theme.BG)
    cancel.pack(side="right")
    dlg.bind("<Escape>", lambda e: close(False))
    dlg.protocol("WM_DELETE_WINDOW", lambda: close(False))

    dlg.update_idletasks()
    set_dark_titlebar(dlg)
    rt = root.winfo_toplevel()
    w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
    x = rt.winfo_rootx() + (rt.winfo_width() - w) // 2
    y = rt.winfo_rooty() + (rt.winfo_height() - h) // 3
    dlg.geometry(f"+{max(0, x)}+{max(0, y)}")
    dlg.deiconify()
    dlg.grab_set()
    (cancel if danger else confirm).focus_set()
    root.wait_window(dlg)
    return result["ok"]


def _icon_tile(name: str, size: int, fg: str, bg: str):
    tile = render.rounded_rect(size, size, int(size * 0.28), bg, theme.mix(bg, fg, 0.35), 1).copy()
    g = render.icon(name, int(size * 0.55), fg)
    off = (size - g.width) // 2
    tile.alpha_composite(g, (off, off))
    return tile


# --------------------------------------------------------------------------
# Scroll frame
# --------------------------------------------------------------------------


class ThinScrollbar(tk.Canvas):
    """Slim rounded scrollbar (own implementation: CTkScrollbar re-enters the event loop)."""

    def __init__(self, master: tk.Misc, command: Callable[..., None], *, bg: str = theme.BG):
        super().__init__(master, width=S(10), bg=bg, highlightthickness=0, bd=0, cursor="arrow")
        self.command = command
        self.lo, self.hi = 0.0, 1.0
        self._grab: Optional[float] = None
        self._hover = False
        self._thumb = self.create_line(0, 0, 0, 0, width=S(5), capstyle="round", fill=theme.BORDER_STRONG)
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", lambda e: setattr(self, "_grab", None))

    def _set_hover(self, v: bool) -> None:
        self._hover = v
        self._draw()

    def set(self, lo, hi) -> None:
        self.lo, self.hi = float(lo), float(hi)
        self._draw()

    def _draw(self) -> None:
        h, w = self.winfo_height(), self.winfo_width()
        if h < 4:
            return
        pad = S(3)
        if self.hi - self.lo >= 0.999:
            self.itemconfigure(self._thumb, state="hidden")
            return
        self.itemconfigure(self._thumb, state="normal")
        y1 = max(pad, self.lo * h + pad)
        y2 = max(y1 + S(16), min(h - pad, self.hi * h - pad))
        self.coords(self._thumb, w / 2, y1, w / 2, y2)
        self.itemconfigure(self._thumb, fill=theme.TEXT_3 if (self._hover or self._grab is not None)
                           else theme.BORDER_STRONG)

    def _press(self, e: tk.Event) -> None:
        h = max(1, self.winfo_height())
        frac = e.y / h
        if self.lo <= frac <= self.hi:
            self._grab = frac - self.lo
        else:  # click in the trough: centre the thumb there
            self._grab = (self.hi - self.lo) / 2
            self.command("moveto", max(0.0, frac - self._grab))
        self._draw()

    def _drag(self, e: tk.Event) -> None:
        if self._grab is not None:
            self.command("moveto", max(0.0, e.y / max(1, self.winfo_height()) - self._grab))


class ScrollFrame(tk.Frame):
    """Vertically scrollable container; content goes in ``.inner``."""

    def __init__(self, master: tk.Misc, *, bg: str = theme.BG, max_width: Optional[int] = None):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._bg = bg
        self._max_w = S(max_width) if max_width else None
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar = ThinScrollbar(self, self.canvas.yview, bg=bg)
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.bar.pack(side="right", fill="y", padx=(0, S(2)))
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg, bd=0, highlightthickness=0)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>"))
        self.bind_all("<FocusIn>", self._focus_in, add="+")

    def _on_scroll(self, lo: str, hi: str) -> None:
        # The bar always occupies its slot (thumb just hides): showing/hiding it would change the
        # content width, re-wrap text and can flap forever near the fit threshold.
        self.bar.set(lo, hi)

    def _on_inner(self, _e=None) -> None:
        self.canvas.configure(scrollregion=(0, 0, self.inner.winfo_reqwidth(), self.inner.winfo_reqheight()))

    def _on_canvas(self, e: tk.Event) -> None:
        self.canvas.itemconfigure(self._win, width=min(e.width, self._max_w) if self._max_w else e.width)
        self._on_inner()

    def _wheel(self, e: tk.Event) -> None:
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")

    def _focus_in(self, e: tk.Event) -> None:
        w = e.widget
        try:
            if not isinstance(w, tk.Misc) or not str(w).startswith(str(self.inner)):
                return
            self.canvas.update_idletasks()
            top = w.winfo_rooty() - self.inner.winfo_rooty()
            bottom = top + w.winfo_height()
            view_h = self.canvas.winfo_height()
            total = max(1, self.inner.winfo_reqheight())
            cur = self.canvas.canvasy(0)
            if top < cur + S(8):
                self.canvas.yview_moveto(max(0, (top - S(24)) / total))
            elif bottom > cur + view_h - S(8):
                self.canvas.yview_moveto(min(1, (bottom - view_h + S(24)) / total))
        except tk.TclError:
            pass

    def reveal(self, widget: tk.Misc) -> None:
        """Scroll so *widget* is fully visible (after layout settles)."""
        def go() -> None:
            try:
                self.canvas.update_idletasks()
                top = widget.winfo_rooty() - self.inner.winfo_rooty()
                bottom = top + widget.winfo_height()
                view_h, total = self.canvas.winfo_height(), max(1, self.inner.winfo_reqheight())
                if bottom > self.canvas.canvasy(0) + view_h:
                    self.canvas.yview_moveto(min(1.0, (bottom - view_h + S(28)) / total))
            except tk.TclError:
                pass
        self.after(60, go)

    def scroll_top(self) -> None:
        self.canvas.yview_moveto(0)


# --------------------------------------------------------------------------
# Inputs (customtkinter, restyled)
# --------------------------------------------------------------------------


def make_entry(parent: tk.Misc, placeholder: str = "", height: int = 44, mono: bool = True, **kw):
    import customtkinter as ctk

    fam = theme.mono_family() if mono else theme.family()
    entry = ctk.CTkEntry(parent, height=height, corner_radius=theme.RADIUS_CONTROL, border_width=1,
                         fg_color=theme.SURFACE_2, border_color=theme.BORDER_STRONG, text_color=theme.TEXT,
                         placeholder_text=placeholder, placeholder_text_color=theme.TEXT_3,
                         font=ctk.CTkFont(family=fam, size=12 if mono else 13), **kw)
    entry.bind("<FocusIn>", lambda e: entry.configure(border_color=theme.CYAN), add="+")
    entry.bind("<FocusOut>", lambda e: entry.configure(border_color=theme.BORDER_STRONG), add="+")
    return entry


def make_textbox(parent: tk.Misc, **kw):
    import customtkinter as ctk

    return ctk.CTkTextbox(parent, corner_radius=12, border_width=1, border_color=theme.BORDER,
                          fg_color=theme.SURFACE, text_color=theme.TEXT_2,
                          font=ctk.CTkFont(family=theme.mono_family(), size=12),
                          scrollbar_button_color=theme.BORDER_STRONG, scrollbar_button_hover_color=theme.TEXT_3,
                          wrap="word", **kw)
