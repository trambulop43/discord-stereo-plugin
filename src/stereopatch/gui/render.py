"""Anti-aliased vector-ish drawing with PIL (display-free, cached).

Tk's canvas shapes are jagged on Windows, so every rounded surface, switch
track, gradient button and icon is drawn here at 4x and downsampled. All sizes
are *device* pixels; callers scale with ``theme.S``.
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Optional, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import theme

SS = 4  # supersampling factor
RGBA = Tuple[int, int, int, int]


def _rgb(c: str) -> Tuple[int, int, int]:
    return theme.hex_to_rgb(c)


def _lerp(a: Tuple[int, int, int], b: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))  # type: ignore[return-value]


def _down(img: Image.Image, size: Tuple[int, int]) -> Image.Image:
    return img.resize(size, Image.LANCZOS)


def _hgrad(w: int, h: int, c1: str, c2: str) -> Image.Image:
    """Horizontal gradient w x h (RGB)."""
    a, b = _rgb(c1), _rgb(c2)
    strip = Image.new("RGB", (w, 1))
    px = strip.load()
    for x in range(w):
        px[x, 0] = _lerp(a, b, x / max(1, w - 1))
    return strip.resize((w, h), Image.NEAREST)


def _round_mask(w: int, h: int, r: int, inset: float = 0.0) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    x1, y1 = w - 1 - inset, h - 1 - inset
    if x1 < inset or y1 < inset:        # shape smaller than its own border: nothing inside
        return m
    ImageDraw.Draw(m).rounded_rectangle((inset, inset, x1, y1), radius=max(0, r - inset), fill=255)
    return m


@lru_cache(maxsize=512)
def rounded_rect(w: int, h: int, r: int, fill: Optional[str], outline: Optional[str] = None,
                 outline_w: int = 1, grad: Optional[Tuple[str, str]] = None,
                 gloss: float = 0.0) -> Image.Image:
    """RGBA rounded rectangle, transparent outside.

    ``fill=None`` and no gradient gives a hollow shape (used for focus rings).
    Optional horizontal gradient, top gloss and inner outline.
    """
    W, H, R = w * SS, h * SS, r * SS
    outer = _round_mask(W, H, R)
    if grad:
        layer = _hgrad(W, H, grad[0], grad[1]).convert("RGBA")
        layer.putalpha(outer)
    elif fill:
        layer = Image.new("RGBA", (W, H), _rgb(fill) + (255,))
        layer.putalpha(outer)
    else:
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if gloss and (grad or fill):
        g = ImageChops.invert(Image.linear_gradient("L").resize((W, H))).point(lambda v: int(v * gloss))
        white = Image.new("RGBA", (W, H), (255, 255, 255, 255))
        white.putalpha(ImageChops.multiply(g, outer))
        layer.alpha_composite(white)
    if outline:
        ow = outline_w * SS
        inner = _round_mask(W, H, max(0, R - ow), inset=ow)
        ring = Image.new("RGBA", (W, H), _rgb(outline) + (255,))
        ring.putalpha(ImageChops.subtract(outer, inner))
        layer.alpha_composite(ring)
    return _down(layer, (w, h))


@lru_cache(maxsize=64)
def card_corners(r: int, fill: str, border: str, bw: int) -> Tuple[Image.Image, ...]:
    """Four r x r corner tiles (tl, tr, bl, br) for a 9-slice card."""
    full = rounded_rect(2 * r, 2 * r, r, fill, border, bw)
    return (
        full.crop((0, 0, r, r)),
        full.crop((r, 0, 2 * r, r)),
        full.crop((0, r, r, 2 * r)),
        full.crop((r, r, 2 * r, 2 * r)),
    )


@lru_cache(maxsize=256)
def glow_button(w: int, h: int, r: int, grad: Tuple[str, str], glow: Optional[str], margin: int,
                ring: Optional[str] = None, ring_w: int = 2, gloss: float = 0.16) -> Image.Image:
    """Gradient button with a soft glow in *margin* px around it; focus ring drawn inside."""
    tw, th = w + 2 * margin, h + 2 * margin
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    if glow and margin:
        halo = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        shape = rounded_rect(w, h, r, glow)
        halo.paste(shape, (margin, margin + max(1, margin // 3)), shape)
        halo = halo.filter(ImageFilter.GaussianBlur(max(2, margin * 0.55)))
        halo.putalpha(halo.getchannel("A").point(lambda v: int(v * 0.5)))
        out.alpha_composite(halo)
    out.alpha_composite(rounded_rect(w, h, r, None, None, 1, grad=grad, gloss=gloss), (margin, margin))
    if ring:
        out.alpha_composite(rounded_rect(w, h, r, None, ring, ring_w), (margin, margin))
    return out


@lru_cache(maxsize=256)
def flat_button(w: int, h: int, r: int, fill: str, border: Optional[str],
                ring: Optional[str] = None, ring_w: int = 2) -> Image.Image:
    out = rounded_rect(w, h, r, fill, border, 1).copy()
    if ring:
        out.alpha_composite(rounded_rect(w, h, r, None, ring, ring_w))
    return out


@lru_cache(maxsize=512)
def switch_image(w: int, h: int, t: float, on: str, off: str, knob: str, margin: int,
                 ring: Optional[str] = None, disabled: bool = False) -> Image.Image:
    """iOS-style switch at animation progress *t* (0 = off, 1 = on)."""
    tw, th = w + 2 * margin, h + 2 * margin
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    track_c = theme.mix(off, on, t)
    if disabled:
        track_c = theme.mix(track_c, theme.BG, 0.45)
    track = rounded_rect(w, h, h // 2, track_c, theme.mix(track_c, "#FFFFFF", 0.10), 1)
    out.alpha_composite(track, (margin, margin))
    if ring:
        out.alpha_composite(rounded_rect(w, h, h // 2, None, ring, 2), (margin, margin))
    pad = max(3, h // 7)
    d = h - 2 * pad
    x = margin + pad + int(round((w - 2 * pad - d) * t))
    # soft knob shadow
    sh = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse((x, margin + pad + 1, x + d, margin + pad + d + 1), fill=(0, 0, 0, 120))
    out.alpha_composite(sh.filter(ImageFilter.GaussianBlur(1.2)))
    kn = rounded_rect(d, d, d // 2, theme.mix(knob, theme.BG, 0.35) if disabled else knob)
    out.alpha_composite(kn, (x, margin + pad))
    return out


@lru_cache(maxsize=256)
def bar_image(w: int, h: int, frac: float, c1: str, c2: str, trough: str, glow: bool = True) -> Image.Image:
    """Progress bar with gradient fill (frac 0..1)."""
    pad = 3 if glow else 0
    out = Image.new("RGBA", (w, h + 2 * pad), (0, 0, 0, 0))
    out.alpha_composite(rounded_rect(w, h, h // 2, trough), (0, pad))
    fw = max(0, int(round(w * max(0.0, min(1.0, frac)))))
    if fw >= h:
        fill = rounded_rect(fw, h, h // 2, None, None, 1, grad=(c1, c2), gloss=0.2)
        if glow:
            halo = Image.new("RGBA", out.size, (0, 0, 0, 0))
            halo.paste(rounded_rect(fw, h, h // 2, c2), (0, pad))
            halo = halo.filter(ImageFilter.GaussianBlur(3))
            halo.putalpha(halo.getchannel("A").point(lambda v: int(v * 0.5)))
            out.alpha_composite(halo)
        out.alpha_composite(fill, (0, pad))
    return out


@lru_cache(maxsize=128)
def chip(w: int, h: int, fill: str, border: Optional[str]) -> Image.Image:
    return rounded_rect(w, h, h // 2, fill, border, 1)


# --------------------------------------------------------------------------
# Icons (drawn on a 24-unit grid)
# --------------------------------------------------------------------------


def _icon_canvas(size: int):
    big = size * SS
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img), big / 24.0


@lru_cache(maxsize=128)
def icon(name: str, size: int, color: str) -> Image.Image:
    img, d, u = _icon_canvas(size)
    c = _rgb(color) + (255,)
    lw = max(1, int(round(1.9 * u)))

    def line(pts, w=lw):
        d.line([(x * u, y * u) for x, y in pts], fill=c, width=w, joint="curve")
        for x, y in (pts[0], pts[-1]):
            d.ellipse((x * u - w / 2, y * u - w / 2, x * u + w / 2, y * u + w / 2), fill=c)

    if name == "patch":      # waveform bars
        for i, (x, hh) in enumerate([(4, 4), (8, 9), (12, 14), (16, 9), (20, 5)]):
            line([(x, 12 - hh / 2), (x, 12 + hh / 2)], w=int(2.2 * u))
    elif name == "license":  # key
        d.ellipse((3 * u, 7 * u, 11 * u, 15 * u), outline=c, width=lw)
        line([(11, 11), (21, 11)])
        line([(18, 11), (18, 14.5)])
        line([(15, 11), (15, 13.5)])
    elif name == "log":      # terminal
        d.rounded_rectangle((3 * u, 4 * u, 21 * u, 20 * u), radius=3 * u, outline=c, width=lw)
        line([(7, 9.5), (10.5, 12), (7, 14.5)])
        line([(12.5, 15), (17, 15)])
    elif name == "about":    # info
        d.ellipse((3 * u, 3 * u, 21 * u, 21 * u), outline=c, width=lw)
        line([(12, 11), (12, 16.5)])
        d.ellipse((11 * u - 0.2 * u, 6.7 * u, 13 * u + 0.2 * u, 8.7 * u), fill=c)
    elif name == "copy":
        d.rounded_rectangle((8 * u, 8 * u, 20 * u, 20 * u), radius=2.5 * u, outline=c, width=lw)
        d.arc((4 * u, 4 * u, 16 * u, 16 * u), 90, 270, fill=c, width=lw)
        line([(4, 7), (4, 14)])
    elif name == "check":
        line([(5, 12.5), (10, 17.5), (19, 7)], w=int(2.4 * u))
    elif name == "alert":
        d.polygon([(12 * u, 3.5 * u), (21.5 * u, 20 * u), (2.5 * u, 20 * u)], outline=c, width=lw)
        line([(12, 9.5), (12, 14.5)])
        d.ellipse((11 * u, 16.4 * u, 13 * u, 18.4 * u), fill=c)
    elif name == "error":
        d.ellipse((3 * u, 3 * u, 21 * u, 21 * u), outline=c, width=lw)
        line([(9, 9), (15, 15)])
        line([(15, 9), (9, 15)])
    elif name == "info":
        d.ellipse((3 * u, 3 * u, 21 * u, 21 * u), outline=c, width=lw)
        line([(12, 11), (12, 16.5)])
        d.ellipse((10.9 * u, 6.7 * u, 13.1 * u, 8.9 * u), fill=c)
    elif name == "close":
        line([(6, 6), (18, 18)])
        line([(18, 6), (6, 18)])
    elif name == "restore":  # counter-clockwise arrow
        d.arc((4 * u, 4 * u, 20 * u, 20 * u), 40, 330, fill=c, width=lw)
        d.polygon([(4 * u, 4.5 * u), (4 * u, 11 * u), (10.5 * u, 9 * u)], fill=c)
    elif name == "power":
        d.arc((5 * u, 5.5 * u, 19 * u, 19.5 * u), -50, 230, fill=c, width=lw)
        line([(12, 3.5), (12, 11.5)])
    elif name == "play":
        d.polygon([(7 * u, 4.5 * u), (19 * u, 12 * u), (7 * u, 19.5 * u)], fill=c)
    elif name == "eye":      # dry run
        d.arc((2 * u, 6 * u, 22 * u, 22 * u), 200, 340, fill=c, width=lw)
        d.arc((2 * u, 2 * u, 22 * u, 18 * u), 20, 160, fill=c, width=lw)
        d.ellipse((9 * u, 9 * u, 15 * u, 15 * u), outline=c, width=lw)
    elif name == "paste":
        d.rounded_rectangle((5 * u, 5 * u, 19 * u, 21 * u), radius=2.5 * u, outline=c, width=lw)
        d.rounded_rectangle((8.5 * u, 2.5 * u, 15.5 * u, 7 * u), radius=1.5 * u, fill=c)
    elif name == "trash":
        line([(4.5, 7), (19.5, 7)])
        d.rounded_rectangle((6.5 * u, 7 * u, 17.5 * u, 20.5 * u), radius=2 * u, outline=c, width=lw)
        line([(9.5, 3.8), (14.5, 3.8)])
    elif name == "chevron":
        line([(9, 6), (15, 12), (9, 18)])
    return _down(img, (size, size))


@lru_cache(maxsize=16)
def logo_mark(size: int) -> Image.Image:
    """Brand tile: gradient rounded square with a stereo waveform."""
    r = int(size * 0.27)
    tile = rounded_rect(size, size, r, None, None, 1, grad=(theme.ACCENT_LO, "#8E4DFF"), gloss=0.22)
    # soft cyan highlight in the lower right
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((size * 0.45, size * 0.55, size * 1.25, size * 1.35), fill=_rgb(theme.CYAN) + (110,))
    glow = glow.filter(ImageFilter.GaussianBlur(size * 0.18))
    mask = _round_mask(size, size, r)
    glow.putalpha(ImageChops.multiply(glow.getchannel("A"), mask))
    tile.alpha_composite(glow)
    # waveform: 5 rounded bars
    big = size * SS
    wave = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(wave)
    hs = [0.22, 0.42, 0.62, 0.42, 0.22]
    bw = big * 0.075
    gap = big * 0.115
    total = 5 * bw + 4 * gap
    x0 = (big - total) / 2
    for i, hh in enumerate(hs):
        x = x0 + i * (bw + gap)
        d.rounded_rectangle((x, big / 2 - hh * big / 2, x + bw, big / 2 + hh * big / 2), radius=bw / 2,
                            fill=(255, 255, 255, 255))
    tile.alpha_composite(_down(wave, (size, size)))
    return tile


def app_icon(size: int = 64) -> Image.Image:
    return logo_mark(size)


def channel_tile(size: int, fg: str, bg: str) -> Image.Image:
    """Square tile with a waveform glyph in the channel colour."""
    r = int(size * 0.28)
    tile = rounded_rect(size, size, r, bg, theme.mix(bg, fg, 0.35), 1)
    glyph = icon("patch", int(size * 0.58), fg)
    off = (size - glyph.width) // 2
    tile.alpha_composite(glyph, (off, off))
    return tile
