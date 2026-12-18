"""Glass-aware GUI components.

Every widget that can show "through" to what is behind it derives from :class:`GlassCanvas`: its
background is the crop of the backdrop / frosted pane underneath (see :mod:`glass`) with its own
translucent shape composited on top, so there are no seams and no per-widget alpha is needed.
Everything is DPI aware (sizes go through ``theme.S``), keyboard operable (Tab, Space/Enter) and
shows a cyan focus ring.
"""
from __future__ import annotations

import sys
import tkinter as tk
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageTk

from . import glass, render, theme
from .theme import S

Command = Optional[Callable[[], None]]
DARK = "#0D0E16"   # flat colour behind translucent popups and hosts before their image exists


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def tween(widget: tk.Misc, ms: int, step: Callable[[float], None],
          done: Optional[Callable[[], None]] = None, fps: int = 60) -> None:
    """Run *step(eased progress 0..1)* for *ms* via after() (never blocks)."""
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


def set_dark_titlebar(window: tk.Misc) -> None:
    """Dark title bar on Windows 10 20H1+/11 (best effort, silent on failure).

    Must run while the window is withdrawn, otherwise the caption does not repaint.
    """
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
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0010 | 0x0020)
    except Exception:  # pragma: no cover
        pass


def _photo(img: Image.Image) -> ImageTk.PhotoImage:
    return ImageTk.PhotoImage(img)


def _padded(shape: Image.Image, off: Tuple[int, int], size: Tuple[int, int]) -> Image.Image:
    """*shape* placed at *off* on a transparent canvas of *size* (clips safely)."""
    if off == (0, 0) and shape.size == size:
        return shape
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.paste(shape, off)
    return layer


# --------------------------------------------------------------------------
# GlassCanvas: a canvas whose background is the pixels behind it
# --------------------------------------------------------------------------


class GlassCanvas(tk.Canvas):
    """Canvas that paints ``crop(behind) + shape`` as its bottom layer.

    Subclasses call :meth:`set_shape` with a widget-sized RGBA overlay (or a callable
    ``crop -> image`` for opaque inputs); the compose step is cached by a stamp and re-run
    (debounced, parents first) whenever the widget moves/resizes or the glass behind it changes.
    """

    def __init__(self, master: tk.Misc, *, bg: str = theme.BG, **kw):
        kw.setdefault("highlightthickness", 0)
        kw.setdefault("bd", 0)
        kw.setdefault("takefocus", 0)
        # big transparent containers render their backdrop image with extra room (slack) so growing
        # content never exposes the bare canvas colour before the next refresh pass
        self.slack: Tuple[int, int] = kw.pop("slack", (0, 0))
        super().__init__(master, bg=bg, **kw)
        self._flat = bg
        self._slack_key = None
        self._slack_size = (0, 0)
        self._shape = None
        self._shape_off = (0, 0)
        self._stamp = None
        self._bgphoto: Optional[ImageTk.PhotoImage] = None
        self._bgitem = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", self._on_geom, add="+")

    def _on_geom(self, _e=None) -> None:
        glass.request(self)

    def set_shape(self, shape, off: Tuple[int, int] = (0, 0)) -> None:
        self._shape, self._shape_off, self._stamp = shape, off, None
        try:
            ready = self.winfo_width() > 1
        except tk.TclError:
            return
        if ready:
            self.refresh_bg()

    def refresh_bg(self) -> bool:
        try:
            w, h = self.winfo_width(), self.winfo_height()
        except tk.TclError:
            return False
        if w < 2 or h < 2:
            return False
        loc = glass.locate(self)
        shape = self._shape
        if loc is None and shape is None:
            return False
        sw_, sh_ = self.slack
        if sw_ or sh_:
            key = (loc[3] if loc else None, id(shape))
            if key == self._slack_key and w <= self._slack_size[0] and h <= self._slack_size[1]:
                return False
            self._slack_key = key
            w, h = w + sw_, h + sh_
            self._slack_size = (w, h)
        else:
            stamp = (w, h, loc[3] if loc else None, id(shape))
            if stamp == self._stamp:
                return False
            self._stamp = stamp
        if loc:
            g, x, y, _ = loc
            base = g.crop(x, y, w, h).convert("RGBA")
        else:
            base = Image.new("RGBA", (w, h), theme.hex_to_rgb(self._flat) + (255,))
        if callable(shape):
            base = shape(base.convert("RGB")).convert("RGBA")
        elif shape is not None:
            base.alpha_composite(_padded(shape, self._shape_off, base.size))
        self._bgphoto = _photo(base.convert("RGB"))
        self.itemconfigure(self._bgitem, image=self._bgphoto)
        return True


class Box(GlassCanvas):
    """Transparent layout container (replacement for tk.Frame on glass)."""

    def __init__(self, master: tk.Misc, bg: str = theme.SURFACE, **kw):
        kw.setdefault("width", 1)
        kw.setdefault("height", 1)
        super().__init__(master, bg=bg, **kw)


class Divider(GlassCanvas):
    """1px hairline: white at low alpha over whatever glass is behind."""

    def __init__(self, master: tk.Misc, alpha: int = 26):
        self._line_h = max(1, S(1))
        super().__init__(master, bg=theme.SURFACE, height=self._line_h, width=1)
        self._alpha = alpha
        self._line_w = 0

    def refresh_bg(self) -> bool:
        w = self.winfo_width()
        if w > 1 and w != self._line_w:
            self._line_w = w
            self._shape = Image.new("RGBA", (w, self._line_h), (255, 255, 255, self._alpha))
            self._stamp = None
        return super().refresh_bg()


def divider(parent: tk.Misc, bg: str = theme.BORDER) -> Divider:
    return Divider(parent)


def spacer(parent: tk.Misc, h: int, bg: str = theme.BG) -> Box:
    return Box(parent, height=S(h), width=1)


# --------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------


class GlassLabel(GlassCanvas):
    """Transparent text. ``wrap=True`` re-wraps to its own width (use with ``fill='x'``);
    ``wraplength`` pins the wrap width in device px instead (dialogs)."""

    def __init__(self, master: tk.Misc, text: str = "", role: str = "body", fg: str = theme.TEXT,
                 bg: str = theme.SURFACE, *, anchor: str = "w", justify: str = "left", wrap: bool = False,
                 width: Optional[int] = None, wraplength: Optional[int] = None, **_ignored):
        self._role, self._fg, self._text = role, fg, text
        self._anchor, self._justify = anchor, justify
        self._wrap = wrap or bool(wraplength)
        self._fixed_wrap = wraplength
        self._chars = width
        self._wrapw = S(480)
        self._laid_w = -1
        super().__init__(master, bg=bg, width=1, height=1)
        self._t = self.create_text(0, 0, anchor="nw", text=text, fill=fg, font=theme.font(role), justify=justify)
        self._layout()

    # tk.Label-compatible bits used by the pages ------------------------------------------
    def configure(self, cnf=None, **kw):  # type: ignore[override]
        relayout = False
        if "text" in kw:
            self._text, relayout = str(kw.pop("text")), True
        if "fg" in kw:
            self._fg = kw.pop("fg")
            self.itemconfigure(self._t, fill=self._fg)
        if "role" in kw:
            self._role, relayout = kw.pop("role"), True
        kw.pop("wraplength", None)
        kw.pop("justify", None)
        if kw or cnf:
            super().configure(cnf, **kw)
        if relayout:
            self.itemconfigure(self._t, text=self._text, font=theme.font(self._role))
            self._layout()

    config = configure

    def cget(self, key):  # type: ignore[override]
        if key == "text":
            return self._text
        if key == "fg":
            return self._fg
        return super().cget(key)

    # layout -------------------------------------------------------------------------------
    def _x_for(self, w: int) -> float:
        return {"w": 0, "center": w / 2, "e": w}.get(self._anchor, 0)

    def _layout(self) -> None:
        f = theme.font(self._role)
        lh = f.metrics("linespace")
        if self._wrap:
            if self._fixed_wrap:
                w = self._fixed_wrap
            else:
                w = self.winfo_width()
                w = w if w > 20 else self._wrapw
            self.itemconfigure(self._t, width=w)
            bb = self.bbox(self._t)
            h = (bb[3] - bb[1]) if bb else lh
            if self._fixed_wrap:
                super().configure(width=w, height=max(lh, h))
            else:
                super().configure(width=1, height=max(lh, h))
            x = self._x_for(w)
        else:
            lines = self._text.split("\n") or [""]
            tw = max((f.measure(line) for line in lines), default=0)
            if self._chars:
                tw = max(tw, self._chars * f.measure("0"))
            super().configure(width=tw + 1, height=lh * len(lines))
            x = self._x_for(max(self.winfo_width(), tw))
        self.itemconfigure(self._t, anchor={"w": "nw", "center": "n", "e": "ne"}.get(self._anchor, "nw"))
        self.coords(self._t, x, 0)

    def _on_geom(self, _e=None) -> None:
        w = self.winfo_width()
        if w > 1 and w != self._laid_w and (self._wrap or self._anchor != "w"):
            self._laid_w = w
            self._layout()
        super()._on_geom()


def label(parent: tk.Misc, text: str = "", role: str = "body", fg: str = theme.TEXT,
          bg: str = theme.SURFACE, **kw) -> GlassLabel:
    return GlassLabel(parent, text, role, fg, bg, **kw)


class WrapLabel(GlassLabel):
    def __init__(self, parent: tk.Misc, text: str = "", role: str = "body", fg: str = theme.TEXT_2,
                 bg: str = theme.SURFACE, **kw):
        justify = kw.pop("justify", "left")
        anchor = kw.pop("anchor", "center" if justify == "center" else "w")
        super().__init__(parent, text, role, fg, bg, wrap=True, anchor=anchor, justify=justify, **kw)


class GlassIcon(GlassCanvas):
    """A PIL image (RGBA) drawn over the glass behind it."""

    def __init__(self, master: tk.Misc, image: Optional[Image.Image] = None, bg: str = theme.SURFACE):
        super().__init__(master, bg=bg, width=1, height=1)
        self._item = self.create_image(0, 0, anchor="nw")
        self._ph: Optional[ImageTk.PhotoImage] = None
        if image is not None:
            self.set_image(image)

    def set_image(self, image: Image.Image) -> None:
        self._ph = _photo(image)
        self.itemconfigure(self._item, image=self._ph)
        self.configure(width=image.width, height=image.height)


# --------------------------------------------------------------------------
# Card: frosted pane that sizes to its content
# --------------------------------------------------------------------------


class Card(tk.Canvas):
    """Frosted glass pane (kind='glass'), sunken field (kind='inset'), floating glass popup ('popup':
    samples the window backdrop directly, used by toasts) or opaque pane ('solid').

    Children go in ``card.body`` (a transparent Box). Glass cards carry a soft shadow in a margin
    around the visible pane (``card.m``), so the *visible* edge sits that far inside the widget.
    """

    def __init__(self, master: tk.Misc, *, kind: str = "glass", radius: Optional[int] = None,
                 pad: int = theme.PAD_CARD, pad_y: Optional[int] = None, accent: Optional[str] = None,
                 backdrop: Optional[glass.WindowBackdrop] = None, **_ignored):
        if kind == "popup" and backdrop is None:
            kind = "solid"
        self.kind = kind
        self.backdrop = backdrop
        self.r = S(radius if radius is not None else (theme.RADIUS_CARD if kind in ("glass", "popup") else 12))
        self.m = (S(10), S(4), S(10), S(14)) if kind in ("glass", "popup") else (0, 0, 0, 0)
        self.px = S(pad)
        self.py = S(pad if pad_y is None else pad_y)
        self.accent = accent
        super().__init__(master, bg=DARK if kind == "solid" else theme.SURFACE, highlightthickness=0, bd=0,
                         height=S(40), takefocus=0)
        self.glass = glass.PaneGlass(self)
        self._img = self.create_image(0, 0, anchor="nw")
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._stamp = None
        self.body = Box(self, bg=theme.SURFACE)
        self._win = self.create_window(self.m[0] + self.px, self.m[1] + self.py, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body)
        self.bind("<Configure>", self._on_self)

    @property
    def chrome_y(self) -> int:
        return self.m[1] + self.m[3] + 2 * self.py

    def _on_body(self, e: tk.Event) -> None:
        want = e.height + self.chrome_y
        if int(self.cget("height")) != want:
            self.configure(height=want)

    def _on_self(self, e: tk.Event) -> None:
        self.itemconfigure(self._win, width=max(1, e.width - self.m[0] - self.m[2] - 2 * self.px))
        glass.request(self)

    def set_accent(self, color: Optional[str]) -> None:
        if color != self.accent:
            self.accent = color
            m = glass.manager()
            if m is not None:
                m.refresh(self)

    def refresh_bg(self) -> bool:
        try:
            W, H = self.winfo_width(), self.winfo_height()
        except tk.TclError:
            return False
        if W < 24 or H < 24:
            return False
        loc = glass.locate(self) if self.kind in ("glass", "inset") else None
        pos = None
        if self.kind == "popup":
            top = self.winfo_toplevel()
            pos = (self.winfo_rootx() - top.winfo_rootx(), self.winfo_rooty() - top.winfo_rooty())
            self.backdrop.ensure(pos[0] + W, pos[1] + H)
            loc_key = (self.backdrop.version, pos)
        else:
            loc_key = loc[3] if loc else None
        stamp = (W, H, loc_key, self.accent)
        if stamp == self._stamp:
            return False
        if self.kind in ("glass", "inset") and loc is None:
            return False                        # parent glass not ready yet: try again later
        self._stamp = stamp
        if self.kind == "popup":
            bd, (x, y) = self.backdrop, pos
            img = render.glass_panel(bd.crop(x, y, W, H), bd.crop(x, y, W, H, soft=True), self.m, self.r, self.accent)
        elif self.kind == "solid":
            pane = render.solid_panel(W, H, self.r, fill=(24, 25, 42), tint=self.accent)
            flat = Image.new("RGBA", (W, H), theme.hex_to_rgb(DARK) + (255,))
            flat.alpha_composite(pane)
            img = flat.convert("RGB")
        else:
            g, x, y, _ = loc
            sharp = g.crop(x, y, W, H)
            if self.kind == "glass":
                img = render.glass_panel(sharp, g.crop(x, y, W, H, soft=True), self.m, self.r, self.accent)
            else:
                img = render.inset_panel(sharp, self.r)
        self._photo = _photo(img)
        self.glass.set_image(img)
        self.itemconfigure(self._img, image=self._photo)
        return True


# --------------------------------------------------------------------------
# Button
# --------------------------------------------------------------------------


class Button(GlassCanvas):
    """kinds: primary (gradient + glow), secondary (frosted), ghost, danger."""

    def __init__(self, master: tk.Misc, text: str = "", command: Command = None, *,
                 kind: str = "secondary", icon: Optional[str] = None, width: Optional[int] = None,
                 height: int = 40, bg: str = theme.BG, role: str = "button", padx: int = 18,
                 fill_x: bool = False):
        self.kind = kind
        self.command = command
        self._text = text
        self._icon_name = icon
        self._role = role
        self.h = S(height)
        self._padx = S(padx)
        self.margin = S(10) if kind == "primary" else 0
        self._fixed_w = S(width) if width else None
        self._fill_x = fill_x
        self._enabled = True
        self._hover = self._pressed = self._focus = False
        self._icon_cache: Dict[str, ImageTk.PhotoImage] = {}
        self.w = self._natural_w()
        super().__init__(master, bg=bg, width=self.w + 2 * self.margin, height=self.h + 2 * self.margin,
                         takefocus=1, cursor="hand2")
        self._iconitem = self.create_image(0, 0, anchor="w")
        self._textitem = self.create_text(0, 0, anchor="w", text=text, font=theme.font(role))
        if fill_x:
            self.bind("<Configure>", self._on_resize, add="+")
        for seq, fn in (("<Enter>", self._enter), ("<Leave>", self._leave),
                        ("<ButtonPress-1>", self._press), ("<ButtonRelease-1>", self._release),
                        ("<FocusIn>", self._focus_in), ("<FocusOut>", self._focus_out),
                        ("<Return>", self._key), ("<KP_Enter>", self._key),
                        ("<space>", self._key_down), ("<KeyRelease-space>", self._key_up)):
            self.bind(seq, fn)
        self._render()

    # geometry -----------------------------------------------------------------------------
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

    # state ----------------------------------------------------------------------------------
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

    # events ---------------------------------------------------------------------------------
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

    # drawing --------------------------------------------------------------------------------
    def _state(self) -> str:
        if not self._enabled:
            return "disabled"
        return "pressed" if self._pressed else "hover" if self._hover else "normal"

    def _text_color(self) -> str:
        st = self._state()
        if self.kind == "primary":
            return theme.TEXT_ON_ACCENT if st != "disabled" else theme.TEXT_3
        if st == "disabled":
            return theme.mix(theme.TEXT_3, theme.BG, 0.35)
        if self.kind == "danger":
            return theme.ERROR
        if self.kind == "ghost":
            return theme.TEXT if st in ("hover", "pressed") else theme.TEXT_2
        return theme.TEXT

    def _shape_img(self) -> Optional[Image.Image]:
        st = self._state()
        ring = self._focus and self._enabled
        r = S(theme.RADIUS_CONTROL if self.kind != "primary" else 12)
        if self.kind == "primary":
            if st == "disabled":
                grad = (theme.mix(theme.ACCENT_LO, theme.BG, 0.62), theme.mix(theme.ACCENT_HI, theme.BG, 0.62))
                glow = None
            elif st == "pressed":
                grad = (theme.ACCENT_PRESSED, theme.mix(theme.ACCENT_PRESSED, theme.ACCENT_HI, 0.5))
                glow = theme.ACCENT
            elif st == "hover":
                grad = (theme.mix(theme.ACCENT_LO, "#FFFFFF", 0.10), theme.mix(theme.ACCENT_HI, "#FFFFFF", 0.12))
                glow = theme.mix(theme.ACCENT, theme.CYAN, 0.35)
            else:
                grad = (theme.ACCENT_LO, theme.ACCENT_HI)
                glow = theme.ACCENT
            return render.glow_button(self.w, self.h, r, grad, glow, self.margin,
                                      theme.FOCUS_RING if ring else None)
        return render.glass_button(self.kind, st, self.w, self.h, r, ring)

    def _render(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        total_w, total_h = self.w + 2 * self.margin, self.h + 2 * self.margin
        self.set_shape(self._shape_img())
        color = self._text_color()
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
                ph = self._icon_cache[key] = _photo(render.icon(self._icon_name, iw, color))
            self.itemconfigure(self._iconitem, image=ph, state="normal")
            self.coords(self._iconitem, start, cy)
        else:
            self.itemconfigure(self._iconitem, state="hidden")
        self.itemconfigure(self._textitem, text=self._text, fill=color, state="normal" if self._text else "hidden")
        self.coords(self._textitem, start + iw + gap, cy)
        if not self._fill_x:
            self.configure(width=total_w)


# --------------------------------------------------------------------------
# Switch (iOS style, translucent track, accent glow when on)
# --------------------------------------------------------------------------


class Switch(GlassCanvas):
    """Animated toggle. ``command(new_value)`` fires on user action.

    With ``optimistic=False`` the knob does not move on click; the owner calls :meth:`set` once the
    action really happened (used by the master switch).
    """

    def __init__(self, master: tk.Misc, value: bool = False, command: Optional[Callable[[bool], None]] = None,
                 *, bg: str = theme.SURFACE, size: str = "normal", optimistic: bool = True,
                 on_color: str = theme.ACCENT):
        dims = {"normal": (46, 26), "large": (62, 34)}[size]
        self.w, self.h = S(dims[0]), S(dims[1])
        self.margin = S(6 if size == "normal" else 9)
        self.command = command
        self.optimistic = optimistic
        self._on_color = on_color
        self._value = bool(value)
        self._t = 1.0 if value else 0.0
        self._enabled = True
        self._focus = False
        self._anim_id = 0
        super().__init__(master, bg=bg, width=self.w + 2 * self.margin, height=self.h + 2 * self.margin,
                         takefocus=1, cursor="hand2")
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
            self._anim_id += 1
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
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow", takefocus=1 if enabled else 0)
        self._draw()

    def _set_focus(self, v: bool) -> None:
        self._focus = v
        self._draw()

    def _click(self, e: tk.Event) -> None:
        if self._enabled and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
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
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        t = round(self._t * 10) / 10
        ring = theme.FOCUS_RING if self._focus and self._enabled else None
        self.set_shape(render.switch_image(self.w, self.h, t, self._on_color, theme.SURFACE_3, "#FFFFFF",
                                           self.margin, ring, not self._enabled))


# --------------------------------------------------------------------------
# Pill / badge
# --------------------------------------------------------------------------


class Pill(GlassCanvas):
    def __init__(self, master: tk.Misc, text: str = "", tone: str = "neutral", *, bg: str = theme.SURFACE,
                 role: str = "caption_bold", dot: bool = True, height: int = 24, fg: Optional[str] = None,
                 soft: Optional[str] = None):
        self._role = role
        self._dot = dot
        self.h = S(height)
        self._override = (fg, soft)
        self._tone = tone
        self._dotphoto: Optional[ImageTk.PhotoImage] = None
        super().__init__(master, bg=bg, width=S(40), height=self.h)
        self._dotitem = self.create_image(0, 0, anchor="w")
        self._textitem = self.create_text(0, 0, anchor="w", font=theme.font(role))
        self.set(text, tone)

    def set(self, text: str, tone: Optional[str] = None) -> None:
        if tone is not None:
            self._tone = tone
        fg = self._override[0] or theme.TONES.get(self._tone, theme.TONES["neutral"])[0]
        font = theme.font(self._role)
        tw = font.measure(text)
        d = S(7) if self._dot else 0
        padl, gap, padr = S(10), (S(6) if self._dot else 0), S(11)
        w = padl + d + gap + tw + padr
        self.configure(width=w)
        self.set_shape(render.tone_chip(w, self.h, fg))
        if self._dot:
            self._dotphoto = _photo(render.rounded_rect(d, d, d // 2, fg))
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


class ProgressBar(GlassCanvas):
    def __init__(self, master: tk.Misc, *, bg: str = theme.BG, height: int = 8):
        self.h = S(height)
        self._frac = 0.0
        self._shown = 0.0
        self._anim = 0
        super().__init__(master, bg=bg, height=self.h + 6, width=1)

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

    def _on_geom(self, _e=None) -> None:
        self._draw()
        super()._on_geom()

    def _draw(self) -> None:
        w = self.winfo_width()
        if w < 20:
            return
        q = round(self._shown * 200) / 200
        self.set_shape(render.bar_image(w, self.h, q, theme.ACCENT_LO, theme.CYAN, theme.SURFACE_2))


class StepIndicator(Box):
    """Row of steps: done (check) / active (accent) / pending (muted)."""

    def __init__(self, master: tk.Misc, *, bg: str = theme.BG):
        super().__init__(master, bg=bg)
        self._cells: List[Tuple[GlassIcon, GlassLabel, str]] = []
        self._imgs: Dict[str, Image.Image] = {}
        self._bgc = bg

    def set_steps(self, keys: List[str], labels: Dict[str, str]) -> None:
        for child in self.winfo_children():
            child.destroy()
        self._cells.clear()
        for k in keys:
            cell = Box(self, bg=self._bgc)
            cell.pack(side="left", padx=(0, S(18)))
            dot = GlassIcon(cell, None, bg=self._bgc)
            dot.pack(side="left")
            txt = label(cell, labels.get(k, k), "caption", theme.TEXT_3, self._bgc)
            txt.pack(side="left", padx=(S(6), 0))
            self._cells.append((dot, txt, k))
        self.set_active(None)

    def _dot(self, state: str) -> Image.Image:
        img = self._imgs.get(state)
        if img is None:
            d = S(16)
            if state == "done":
                img = render.rounded_rect(d, d, d // 2, theme.OK, theme.OK, 1, alpha=0.18, outline_alpha=0.85).copy()
                ic = render.icon("check", S(11), theme.OK)
                img.alpha_composite(ic, ((d - ic.width) // 2, (d - ic.height) // 2))
            elif state == "active":
                img = render.rounded_rect(d, d, d // 2, theme.ACCENT_TEXT, theme.ACCENT_TEXT, 2,
                                          alpha=0.22, outline_alpha=1.0).copy()
                dd = S(6)
                img.alpha_composite(render.rounded_rect(dd, dd, dd // 2, theme.ACCENT_TEXT),
                                    ((d - dd) // 2, (d - dd) // 2))
            else:
                img = render.rounded_rect(d, d, d // 2, None, "#FFFFFF", 1, outline_alpha=0.30)
            self._imgs[state] = img
        return img

    def set_active(self, key: Optional[str], finished: bool = False) -> None:
        keys = [c[2] for c in self._cells]
        idx = keys.index(key) if key in keys else (len(keys) if finished else -1)
        for i, (dot, txt, _k) in enumerate(self._cells):
            if i < idx:
                dot.set_image(self._dot("done"))
                txt.configure(fg=theme.TEXT_2)
            elif i == idx:
                dot.set_image(self._dot("active"))
                txt.configure(fg=theme.TEXT)
            else:
                dot.set_image(self._dot("pending"))
                txt.configure(fg=theme.TEXT_3)


# --------------------------------------------------------------------------
# Nav button (sidebar)
# --------------------------------------------------------------------------


class NavButton(GlassCanvas):
    def __init__(self, master: tk.Misc, text: str, icon: str, command: Command = None, *, bg: str = theme.BG,
                 width: int = theme.SIDEBAR_W - 24, height: int = 42):
        self.w, self.h = S(width), S(height)
        self.command = command
        self._text, self._icon = text, icon
        self.active = False
        self._hover = self._focus = False
        self._photos: Dict[tuple, ImageTk.PhotoImage] = {}
        super().__init__(master, bg=bg, width=self.w, height=self.h, takefocus=1, cursor="hand2")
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
            ph = self._photos[key] = _photo(make())
        return ph

    def _draw(self) -> None:
        state = "active" if self.active else ("hover" if self._hover else "normal")
        self.set_shape(render.nav_face(self.w, self.h, S(11), state, self._focus))
        color = theme.TEXT if (self.active or self._hover) else theme.TEXT_2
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
# Chips (segmented selector)
# --------------------------------------------------------------------------


class ChipGroup(Box):
    """Small segmented selector (keyboard: Left/Right when focused)."""

    def __init__(self, master: tk.Misc, on_select: Callable[[int], None], *, bg: str = theme.SURFACE):
        super().__init__(master, bg=bg)
        self._bgc = bg
        self.on_select = on_select
        self._chips: List[Button] = []
        self.index = 0

    def set_items(self, labels: List[str], index: int = 0) -> None:
        for c in self._chips:
            c.destroy()
        self._chips = []
        self.index = index
        for i, text in enumerate(labels):
            b = Button(self, text, lambda i=i: self._pick(i), kind="ghost", height=30, padx=12, bg=self._bgc,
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
        tk.Label(frame, text=self.text, font=theme.font("caption"), fg=theme.TEXT, bg="#1B1F30",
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
# Hosts: canvases that display the window backdrop
# --------------------------------------------------------------------------


class Host(tk.Canvas):
    """Canvas that displays the window backdrop (pages, dialogs). Children sample ``host.glass``.

    The backdrop image is created larger than the viewport (up to a typical screen), so shrinking /
    growing the window never needs a new image; hidden by the canvas edge instead.
    """

    def __init__(self, master: tk.Misc, backdrop: glass.WindowBackdrop, origin: Optional[tk.Misc] = None):
        super().__init__(master, bg=DARK, highlightthickness=0, bd=0, takefocus=0)
        self.glass = glass.HostGlass(self, origin or self, backdrop)
        self.content_h = 0
        self._ph: Optional[ImageTk.PhotoImage] = None
        self._stamp = None
        self._img = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", lambda e: glass.request(self), add="+")

    def refresh_bg(self) -> bool:
        try:
            w, h = self.winfo_width(), self.winfo_height()
            if w < 8 or h < 8:
                return False
            ox, oy = self.glass.window_offset()
        except tk.TclError:
            return False
        bd = self.glass.backdrop
        need_h = max(h, self.content_h)
        bd.ensure(ox + w, oy + need_h)
        W = max(w, min(bd.w - ox, S(1400)))
        H = max(need_h, min(bd.h - oy, S(1000)))
        stamp = (W, H, bd.version, ox, oy)
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        self._ph = _photo(bd.crop(ox, oy, W, H))
        self.itemconfigure(self._img, image=self._ph)
        return True


class SidebarHost(tk.Canvas):
    """The sidebar: a stronger frosted pane (more dimming, lit right edge)."""

    def __init__(self, master: tk.Misc, backdrop: glass.WindowBackdrop, width: int):
        super().__init__(master, width=width, bg="#0C0D15", highlightthickness=0, bd=0, takefocus=0)
        self.glass = glass.PaneGlass(self)
        self.backdrop = backdrop
        self._ph: Optional[ImageTk.PhotoImage] = None
        self._stamp = None
        self._img = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", lambda e: glass.request(self), add="+")

    def refresh_bg(self) -> bool:
        try:
            w, h = self.winfo_width(), self.winfo_height()
            top = self.winfo_toplevel()
            ox, oy = self.winfo_rootx() - top.winfo_rootx(), self.winfo_rooty() - top.winfo_rooty()
        except tk.TclError:
            return False
        if w < 8 or h < 8:
            return False
        self.backdrop.ensure(ox + w, oy + h)
        H = max(h, min(self.backdrop.h - oy, S(1100)))
        stamp = (w, H, self.backdrop.version)
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        pane = render.sidebar_pane(self.backdrop.crop(ox, oy, w, H, soft=True))
        self.glass.set_image(pane)
        self._ph = _photo(pane)
        self.itemconfigure(self._img, image=self._ph)
        return True


# --------------------------------------------------------------------------
# Toasts
# --------------------------------------------------------------------------


class ToastManager:
    """Slide-in notifications at the bottom right of the window."""

    ICONS = {"ok": "check", "error": "error", "warn": "alert", "info": "info"}

    def __init__(self, root: tk.Misc, backdrop: Optional[glass.WindowBackdrop] = None):
        self.root = root
        self.backdrop = backdrop
        self._toasts: List[dict] = []

    def show(self, text: str, tone: str = "info", title: Optional[str] = None, duration: int = 4200) -> None:
        fg, _soft = theme.TONES.get(tone, theme.TONES["info"])
        card = Card(self.root, kind="popup", backdrop=self.backdrop, radius=14, pad=14, pad_y=12, accent=fg)
        card.configure(width=S(360))
        body = card.body
        GlassIcon(body, render.icon(self.ICONS.get(tone, "info"), S(20), fg)).pack(side="left", anchor="n",
                                                                                   padx=(0, S(12)))
        col = Box(body)
        col.pack(side="left", fill="x", expand=True)
        if title:
            label(col, title, "body_bold", theme.TEXT).pack(fill="x")
        WrapLabel(col, text, "label", theme.TEXT_2 if title else theme.TEXT).pack(fill="x")
        entry = {"card": card, "offset": S(46), "dead": False}
        self._toasts.append(entry)

        def bind_all(w: tk.Misc) -> None:
            w.bind("<Button-1>", lambda e, en=entry: self.dismiss(en), add="+")
            for c in w.winfo_children():
                bind_all(c)

        bind_all(card)
        self._layout()
        m = glass.manager()
        if m is not None:
            m.refresh_now(card)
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
        y = S(10)
        for en in reversed(self._toasts):
            c = en["card"]
            c.update_idletasks()
            h = max(c.winfo_reqheight(), int(c.cget("height")))
            c.place(relx=1.0, rely=1.0, x=-S(14) + en["offset"], y=-y, anchor="se", width=S(360))
            c.tk.call("raise", c._w)   # Canvas.lift() is the *item* raise
            y += h - S(6)


# --------------------------------------------------------------------------
# Confirm dialog (its own small glass window)
# --------------------------------------------------------------------------


def _icon_tile(name: str, size: int, fg: str) -> Image.Image:
    tile = render.rounded_rect(size, size, int(size * 0.3), fg, fg, 1, alpha=0.16, outline_alpha=0.45).copy()
    g = render.icon(name, int(size * 0.55), fg)
    off = (size - g.width) // 2
    tile.alpha_composite(g, (off, off))
    return tile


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

    backdrop = glass.WindowBackdrop(S(620), S(420))
    host = Host(dlg, backdrop)
    host.pack(fill="both", expand=True)
    card = Card(host)
    card.configure(width=S(540))
    card.pack(padx=S(12), pady=S(8))
    outer = card.body
    head = Box(outer)
    head.pack(fill="x")
    fg, _soft = theme.TONES["error" if danger else "accent"]
    GlassIcon(head, _icon_tile("alert" if danger else "patch", S(42), fg)).pack(side="left", padx=(0, S(14)),
                                                                              anchor="n")
    col = Box(head)
    col.pack(side="left", fill="x", expand=True)
    label(col, title, "title", theme.TEXT).pack(fill="x")
    wrap = S(540) - card.m[0] - card.m[2] - 2 * card.px - S(42 + 14)
    GlassLabel(col, message, "body", theme.TEXT_2, wraplength=wrap).pack(fill="x", pady=(S(6), 0))
    if detail:
        GlassLabel(col, detail, "caption", theme.TEXT_3, wraplength=wrap).pack(fill="x", pady=(S(10), 0))
    row = Box(outer)
    row.pack(fill="x", pady=(S(20), 0))

    def close(ok: bool) -> None:
        result["ok"] = ok
        try:
            dlg.grab_release()
        except tk.TclError:
            pass
        dlg.destroy()

    confirm = Button(row, confirm_text, lambda: close(True), kind="danger" if danger else "primary", height=40)
    confirm.pack(side="right", padx=(S(8), 0))
    cancel = Button(row, cancel_text, lambda: close(False), kind="secondary", height=40)
    cancel.pack(side="right")
    dlg.bind("<Escape>", lambda e: close(False))
    dlg.protocol("WM_DELETE_WINDOW", lambda: close(False))

    dlg.update_idletasks()
    set_dark_titlebar(dlg)
    rt = root.winfo_toplevel()
    # card height follows its body once layout settled
    card.configure(height=outer.winfo_reqheight() + card.chrome_y)
    dlg.update_idletasks()
    w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
    dlg.geometry(f"{w}x{h}+{max(0, rt.winfo_rootx() + (rt.winfo_width() - w) // 2)}"
                 f"+{max(0, rt.winfo_rooty() + (rt.winfo_height() - h) // 3)}")
    dlg.update_idletasks()
    mgr = glass.manager()
    if mgr is not None:
        mgr.refresh_now(dlg)
    dlg.deiconify()
    dlg.grab_set()
    (cancel if danger else confirm).focus_set()
    root.wait_window(dlg)
    return result["ok"]


# --------------------------------------------------------------------------
# Scroll frame (page host)
# --------------------------------------------------------------------------


class ThumbBar(GlassCanvas):
    """Scrollbar thumb: a translucent capsule over the host's backdrop (a child widget of the host,
    so it stays above the content; its pixels come from the *content* position it covers)."""

    def __init__(self, master: tk.Misc):
        super().__init__(master, bg=DARK, width=1, height=1)
        self._pos: Optional[Tuple[int, int, int, int]] = None
        self._ph: Optional[ImageTk.PhotoImage] = None

    def put(self, vx: int, vy: int, w: int, h: int, cx: int, cy: int) -> None:
        self._pos = (cx, cy, w, h)
        self.place(x=vx, y=vy, width=w, height=h)
        self.refresh_bg()

    def refresh_bg(self) -> bool:
        g = glass.find(self)
        if g is None or self._pos is None:
            return False
        cx, cy, w, h = self._pos
        stamp = (id(g), g.version, cx, cy, w, h)
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        base = g.crop(cx, cy, w, h).convert("RGBA")
        base.alpha_composite(render.rounded_rect(w, h, w // 2, "#FFFFFF", None, 1, alpha=0.30))
        self._ph = _photo(base.convert("RGB"))
        self.itemconfigure(self._bgitem, image=self._ph)
        return True


class ScrollFrame(tk.Frame):
    """Vertically scrollable page host. Content goes in ``.inner`` (a transparent Box).

    The window backdrop is an image item *inside* the canvas, so it scrolls with the content and the
    cards keep sampling the same pixels (no re-render while scrolling).
    """

    def __init__(self, master: tk.Misc, backdrop: glass.WindowBackdrop):
        super().__init__(master, bg=DARK, bd=0, highlightthickness=0)
        self.canvas = Host(self, backdrop)
        self.canvas.pack(fill="both", expand=True)
        self.inner = Box(self.canvas, bg=theme.BG, slack=(S(320), S(700)))
        self.canvas.glass.origin = self.inner
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.thumb = ThumbBar(self.canvas)
        self._lo, self._hi = 0.0, 1.0
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas, add="+")
        self.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>"))
        self.bind_all("<FocusIn>", self._focus_in, add="+")

    # scrollbar ----------------------------------------------------------------------------
    def _on_scroll(self, lo: str, hi: str) -> None:
        self._lo, self._hi = float(lo), float(hi)
        self._place_bar()

    def _place_bar(self) -> None:
        c = self.canvas
        if self._hi - self._lo >= 0.999:
            self.thumb.place_forget()
            return
        h, w = c.winfo_height(), c.winfo_width()
        if h < 40:
            return
        pad = S(5)
        y1 = max(pad, int(self._lo * h) + pad)
        y2 = max(y1 + S(26), min(h - pad, int(self._hi * h) - pad))
        tw = S(5)
        vx = w - S(10)
        self.thumb.put(vx, y1, tw, y2 - y1, int(c.canvasx(vx)), int(c.canvasy(y1)))
        c.tk.call("raise", self.thumb._w)

    # geometry -----------------------------------------------------------------------------
    def _on_inner(self, _e=None) -> None:
        rh = self.inner.winfo_reqheight()
        self.canvas.configure(scrollregion=(0, 0, self.inner.winfo_reqwidth(), rh))
        if rh != self.canvas.content_h:
            self.canvas.content_h = rh
            glass.request(self.canvas)

    def _on_canvas(self, e: tk.Event) -> None:
        # the content window always starts at x=0 so card/backdrop pixels stay aligned; pages centre
        # their column with padding instead (see Page._gutter)
        self.canvas.itemconfigure(self._win, width=e.width)
        self._on_inner()
        self._place_bar()
        m = glass.manager()
        if m is not None:
            m.note_resize()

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

    def slide_in(self, dx: int) -> None:
        """Light entrance motion: the content slides over the (fixed) backdrop."""
        tween(self, 190, lambda p: self.canvas.coords(self._win, int(dx * (1 - p)), 0))


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------


class GlassEntry(GlassCanvas):
    """Sunken single-line input on a glass inset (opaque field so caret and selection render natively)."""

    def __init__(self, master: tk.Misc, placeholder: str = "", height: int = 44, mono: bool = True):
        self.h = S(height)
        self._placeholder = placeholder
        self._ph_on = False
        self._focus = False
        super().__init__(master, bg=theme.SURFACE, height=self.h, width=1)
        font = theme.font("mono") if mono else theme.font("body")
        self.entry = tk.Entry(self, bd=0, highlightthickness=0, relief="flat", bg=theme.FIELD, fg=theme.TEXT,
                              insertbackground=theme.TEXT, selectbackground=theme.ACCENT,
                              selectforeground="#FFFFFF", font=font)
        self._ewin = self.create_window(S(16), self.h // 2, window=self.entry, anchor="w")
        self.entry.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self._show_placeholder()
        self._paint()

    # placeholder handling (an Entry window sits above canvas items, so it lives in the Entry) --------
    def _show_placeholder(self) -> None:
        if not self.entry.get() and self._placeholder and not self._focus:
            self._ph_on = True
            self.entry.insert(0, self._placeholder)
            self.entry.configure(fg=theme.TEXT_3)

    def _hide_placeholder(self) -> None:
        if self._ph_on:
            self._ph_on = False
            self.entry.delete(0, "end")
            self.entry.configure(fg=theme.TEXT)

    def _paint(self) -> None:
        r, focus = S(theme.RADIUS_CONTROL), self._focus

        def painter(crop: Image.Image) -> Image.Image:
            out = render.inset_panel(crop, r, opaque=theme.hex_to_rgb(theme.FIELD)).convert("RGBA")
            if focus:
                out.alpha_composite(render.rounded_rect(crop.width, crop.height, r, None, theme.CYAN, 2))
            return out

        self.set_shape(painter)

    def _on_geom(self, _e=None) -> None:
        w = self.winfo_width()
        if w > S(40):
            self.itemconfigure(self._ewin, width=w - S(32))
        super()._on_geom()

    def _set_focus(self, v: bool) -> None:
        self._focus = v
        if v:
            self._hide_placeholder()
        else:
            self._show_placeholder()
        self._paint()

    # text API used by the License page ---------------------------------------------------------
    def get_text(self) -> str:
        return "" if self._ph_on else self.entry.get()

    def set_text(self, text: str) -> None:
        self._hide_placeholder()
        self.entry.delete(0, "end")
        self.entry.insert(0, text)

    def clear(self) -> None:
        self.set_text("")
        if not self._focus:
            self._show_placeholder()

    def focus_entry(self) -> None:
        self.entry.focus_set()

    def on_return(self, callback: Callable[[], None]) -> None:
        self.entry.bind("<Return>", lambda e: callback())


def make_entry(parent: tk.Misc, placeholder: str = "", height: int = 44, mono: bool = True, **_kw) -> GlassEntry:
    return GlassEntry(parent, placeholder, height, mono)


class LogView(GlassCanvas):
    """Read-only monospace console on a sunken glass field with a slim scrollbar."""

    def __init__(self, master: tk.Misc, height: int = 360):
        super().__init__(master, bg=theme.SURFACE, height=S(height), width=1)
        self.text = tk.Text(self, bd=0, highlightthickness=0, relief="flat", bg=theme.FIELD, fg=theme.TEXT_2,
                            insertbackground=theme.TEXT, selectbackground=theme.ACCENT, wrap="word",
                            font=theme.font("mono"), padx=0, pady=0, cursor="arrow", spacing1=S(2), spacing3=S(2))
        self._twin = self.create_window(S(16), S(12), window=self.text, anchor="nw")
        self._thumb = self.create_line(0, 0, 0, 0, width=S(5), capstyle="round", fill="#7C84A6", state="hidden")
        self.text.configure(yscrollcommand=self._on_scroll)
        self._lo, self._hi = 0.0, 1.0
        r = S(12)

        def painter(crop: Image.Image) -> Image.Image:
            return render.inset_panel(crop, r, opaque=theme.hex_to_rgb(theme.FIELD))

        self.set_shape(painter)

    def _on_geom(self, _e=None) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        if w > S(60):
            self.itemconfigure(self._twin, width=w - S(44), height=max(10, h - S(24)))
            self._place_bar()
        super()._on_geom()

    def _on_scroll(self, lo: str, hi: str) -> None:
        self._lo, self._hi = float(lo), float(hi)
        self._place_bar()

    def _place_bar(self) -> None:
        h, w = self.winfo_height(), self.winfo_width()
        if self._hi - self._lo >= 0.999 or h < 40:
            self.itemconfigure(self._thumb, state="hidden")
            return
        y1 = S(12) + self._lo * (h - S(24))
        y2 = max(y1 + S(20), S(12) + self._hi * (h - S(24)))
        self.coords(self._thumb, w - S(15), y1, w - S(15), y2)
        self.itemconfigure(self._thumb, state="normal")
        self.tag_raise(self._thumb)

    def set_height(self, px: int) -> None:
        """Device-pixel height (the log fills the window)."""
        px = max(S(160), int(px))
        if px != int(self.cget("height")):
            self.configure(height=px)


def make_textbox(parent: tk.Misc, **kw) -> LogView:
    return LogView(parent, kw.get("height", 360))
