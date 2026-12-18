"""Design tokens for the GUI: colours, type scale, spacing, DPI scaling.

Pure data + tiny helpers. Everything that needs a Tk root (font lookup, DPI
scale) is initialised lazily via :func:`init`; the colour maths works with no
display so tests can assert WCAG contrast on the palette.
"""
from __future__ import annotations

import os
import sys
from typing import Dict, Tuple

# --------------------------------------------------------------------------
# Palette. Near-black base, layered surfaces, one confident violet accent with
# a cyan counter-tone used sparingly (glow, progress, focus ring).
# --------------------------------------------------------------------------
BG = "#0E1015"          # window / page background
SURFACE = "#151821"     # cards
SURFACE_2 = "#1C202B"   # raised: inputs, active nav, inner chips
SURFACE_3 = "#252A39"   # hover on surface-2
BORDER = "#262B38"      # 1px subtle border
BORDER_STRONG = "#353B4E"

TEXT = "#ECEEF5"        # primary text
TEXT_2 = "#A6ACC0"      # secondary text
TEXT_3 = "#8B93AA"      # muted / captions (AA on every surface)
TEXT_ON_ACCENT = "#FFFFFF"

ACCENT = "#6D4AFF"          # violet (button mid-tone)
ACCENT_LO = "#5A45F0"       # gradient start (indigo)
ACCENT_HI = "#7C4DFF"       # gradient end (violet)
ACCENT_PRESSED = "#4B38D6"
ACCENT_TEXT = "#9C8FFF"     # accent used as text on dark surfaces
ACCENT_SOFT = "#241F4D"     # tinted background for accent chips
CYAN = "#37D5F2"            # counter-tone: focus ring, progress glow
CYAN_SOFT = "#10303A"

OK = "#3DD68C"
OK_SOFT = "#112B22"
WARN = "#F5B84B"
WARN_SOFT = "#33280F"
ERROR = "#FF6B7A"
ERROR_SOFT = "#38171C"

FOCUS_RING = CYAN

TONES: Dict[str, Tuple[str, str]] = {
    # tone -> (foreground, soft background)
    "ok": (OK, OK_SOFT),
    "warn": (WARN, WARN_SOFT),
    "error": (ERROR, ERROR_SOFT),
    "accent": (ACCENT_TEXT, ACCENT_SOFT),
    "info": (CYAN, CYAN_SOFT),
    "neutral": (TEXT_2, SURFACE_2),
    "muted": (TEXT_3, SURFACE_2),
}

CHANNEL_COLORS = {
    "Stable": ("#9C8FFF", "#241F4D"),
    "PTB": ("#37D5F2", "#10303A"),
    "Canary": ("#F5B84B", "#33280F"),
}

# --------------------------------------------------------------------------
# Geometry (logical px; multiply with S()).
# --------------------------------------------------------------------------
RADIUS_CARD = 14
RADIUS_CONTROL = 10
RADIUS_PILL = 99
PAD_PAGE = 28
PAD_CARD = 20
GAP = 16
GAP_SM = 8
SIDEBAR_W = 208
WIN_W, WIN_H = 1040, 820
MIN_W, MIN_H = 900, 620

# --------------------------------------------------------------------------
# Type scale (CSS-like px sizes: display 26, title 18, body 13, caption 11).
# --------------------------------------------------------------------------
TYPE = {
    "display": (26, "bold"),
    "title": (18, "bold"),
    "heading": (15, "bold"),
    "body": (13, "normal"),
    "body_bold": (13, "bold"),
    "label": (12, "normal"),
    "caption": (11, "normal"),
    "caption_bold": (11, "bold"),
    "button": (13, "bold"),
    "mono": (12, "normal"),
    "mono_small": (11, "normal"),
}

_state = {"scale": 1.0, "family": "Segoe UI", "mono": "Consolas"}
_fonts: Dict[str, object] = {}


def scale() -> float:
    return float(_state["scale"])


def S(px: float) -> int:
    """Scale logical pixels to device pixels (high-DPI)."""
    return int(round(px * _state["scale"]))


def set_scale(value: float) -> None:
    _state["scale"] = max(1.0, float(value))
    _fonts.clear()


def enable_dpi_awareness() -> None:
    """Make the process per-monitor DPI aware (no-op off Windows)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # pragma: no cover - best effort
        pass


def init(root) -> None:
    """Resolve DPI scale and the best available font families for *root*."""
    from tkinter import font as tkfont

    override = os.environ.get("STEREOPATCH_GUI_SCALE")   # for testing high-DPI layouts
    set_scale(float(override) if override else root.winfo_fpixels("1i") / 96.0)
    families = set(tkfont.families(root))
    for cand in ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", "Inter", "Arial"):
        if cand in families:
            _state["family"] = cand
            break
    for cand in ("Cascadia Mono", "Cascadia Code", "Consolas", "Courier New"):
        if cand in families:
            _state["mono"] = cand
            break


def family() -> str:
    return str(_state["family"])


def mono_family() -> str:
    return str(_state["mono"])


def font_spec(role: str) -> tuple:
    """Tk font tuple for a type role (negative size = device pixels)."""
    size, weight = TYPE[role]
    fam = mono_family() if role.startswith("mono") else family()
    return (fam, -S(size), weight)


def font(role: str):
    """Cached ``tkinter.font.Font`` for *role* (needs a Tk root)."""
    f = _fonts.get(role)
    if f is None:
        from tkinter import font as tkfont

        size, weight = TYPE[role]
        fam = mono_family() if role.startswith("mono") else family()
        f = tkfont.Font(family=fam, size=-S(size), weight=weight)
        _fonts[role] = f
    return f


# --------------------------------------------------------------------------
# Colour maths (display-free so tests can use it).
# --------------------------------------------------------------------------
def hex_to_rgb(h: str) -> Tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def mix(a: str, b: str, t: float) -> str:
    """Linear blend of two hex colours (t=0 -> a, t=1 -> b)."""
    ar, ag, ab = hex_to_rgb(a)
    br, bg, bb = hex_to_rgb(b)
    return rgb_to_hex((ar + (br - ar) * t, ag + (bg - ag) * t, ab + (bb - ab) * t))


def _lin(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(h: str) -> float:
    r, g, b = hex_to_rgb(h)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(fg: str, bg: str) -> float:
    """WCAG 2.x contrast ratio between two hex colours."""
    a, b = luminance(fg), luminance(bg)
    if a < b:
        a, b = b, a
    return (a + 0.05) / (b + 0.05)


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3
