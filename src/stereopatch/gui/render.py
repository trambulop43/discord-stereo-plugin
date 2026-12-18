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


@lru_cache(maxsize=1024)
def rounded_rect(w: int, h: int, r: int, fill: Optional[str], outline: Optional[str] = None,
                 outline_w: int = 1, grad: Optional[Tuple[str, str]] = None,
                 gloss: float = 0.0, alpha: float = 1.0, outline_alpha: float = 1.0) -> Image.Image:
    """RGBA rounded rectangle, transparent outside.

    ``fill=None`` and no gradient gives a hollow shape (used for focus rings).
    ``alpha`` / ``outline_alpha`` make fill and outline translucent (glass surfaces).
    """
    W, H, R = w * SS, h * SS, r * SS
    outer = _round_mask(W, H, R)
    if grad:
        layer = _hgrad(W, H, grad[0], grad[1]).convert("RGBA")
        layer.putalpha(outer if alpha >= 1 else outer.point(lambda v: int(v * alpha)))
    elif fill:
        layer = Image.new("RGBA", (W, H), _rgb(fill) + (255,))
        layer.putalpha(outer if alpha >= 1 else outer.point(lambda v: int(v * alpha)))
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
        ring_a = ImageChops.subtract(outer, inner)
        ring.putalpha(ring_a if outline_alpha >= 1 else ring_a.point(lambda v: int(v * outline_alpha)))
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
    """iOS-style switch at animation progress *t* (0 = off, 1 = on); translucent glass track, glow when on."""
    tw, th = w + 2 * margin, h + 2 * margin
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    k = 0.45 if disabled else 1.0
    if t > 0.02 and margin:
        halo = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        halo.paste(rounded_rect(w, h, h // 2, on), (margin, margin + max(1, margin // 4)))
        halo = halo.filter(ImageFilter.GaussianBlur(max(2, margin * 0.7)))
        halo.putalpha(halo.getchannel("A").point(lambda v: int(v * 0.55 * t * k)))
        out.alpha_composite(halo)
    track_c = theme.mix("#FFFFFF", on, t)
    track_a = (0.17 + (1.0 - 0.17) * t) * k
    border_a = (0.26 * (1 - t) + 0.18 * t) * k
    if t > 0.02:
        grad = (theme.mix(track_c, theme.ACCENT_LO, t), theme.mix(track_c, theme.ACCENT_HI, t))
        track = rounded_rect(w, h, h // 2, None, "#FFFFFF", 1, grad=grad, alpha=track_a, outline_alpha=border_a)
    else:
        track = rounded_rect(w, h, h // 2, track_c, "#FFFFFF", 1, alpha=track_a, outline_alpha=border_a)
    out.alpha_composite(track, (margin, margin))
    if ring:
        out.alpha_composite(rounded_rect(w, h, h // 2, None, ring, 2), (margin, margin))
    pad = max(3, h // 7)
    d = h - 2 * pad
    x = margin + pad + int(round((w - 2 * pad - d) * t))
    sh = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse((x, margin + pad + 1, x + d, margin + pad + d + 1), fill=(0, 0, 0, 110))
    out.alpha_composite(sh.filter(ImageFilter.GaussianBlur(1.4)))
    kn = rounded_rect(d, d, d // 2, theme.mix(knob, theme.BG, 0.35) if disabled else knob)
    out.alpha_composite(kn, (x, margin + pad))
    return out


@lru_cache(maxsize=256)
def bar_image(w: int, h: int, frac: float, c1: str, c2: str, trough: str, glow: bool = True) -> Image.Image:
    """Progress bar with gradient fill (frac 0..1)."""
    pad = 3 if glow else 0
    out = Image.new("RGBA", (w, h + 2 * pad), (0, 0, 0, 0))
    out.alpha_composite(rounded_rect(w, h, h // 2, "#FFFFFF", None, 1, alpha=0.09), (0, pad))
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
    elif name == "chevron_down":
        line([(6, 9.5), (12, 15.5), (18, 9.5)])
    elif name == "chevron_up":
        line([(6, 14.5), (12, 8.5), (18, 14.5)])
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


def channel_tile(size: int, fg: str, bg: str = "") -> Image.Image:
    """Translucent tile with a waveform glyph in the channel colour (``bg`` kept for compatibility)."""
    r = int(size * 0.28)
    tile = rounded_rect(size, size, r, fg, fg, 1, alpha=0.15, outline_alpha=0.42).copy()   # translucent: glass shows through
    glyph = icon("patch", int(size * 0.58), fg)
    off = (size - glyph.width) // 2
    tile.alpha_composite(glyph, (off, off))
    return tile


# --------------------------------------------------------------------------
# Glassmorphism: gradient-mesh backdrop, frosted panels, insets
# --------------------------------------------------------------------------
BASE_RGB = (9, 10, 16)
DARK_RGB = (7, 8, 14)
GLASS_BRIGHTNESS = 0.56     # blurred backdrop is dimmed to this before tinting (keeps text AA)
GLASS_TINT = 0.06          # white veil over the blurred backdrop
GLASS_CEILING = (50, 46, 104)  # hard cap per channel inside panels: guarantees text contrast
BLUR_RADIUS = 34            # logical px: ONE blur radius for every panel

# (cx, cy, radius, colour, alpha, blur) in logical px on a 1100 x 900 tile.
_BLOBS = (
    (880, 130, 330, (104, 72, 255), 0.50, 100),
    (150, 520, 390, (58, 76, 222), 0.42, 120),
    (930, 770, 300, (22, 168, 204), 0.34, 105),
    (430, 860, 230, (150, 64, 190), 0.28, 85),
    (610, 330, 170, (24, 120, 156), 0.20, 70),
    # crisp orbs: obvious on the bare backdrop, melted into soft glows behind glass
    (1010, 340, 62, (150, 120, 255), 0.55, 10),
    (70, 760, 48, (70, 200, 235), 0.45, 9),
    (700, 640, 40, (200, 110, 235), 0.38, 8),
)
_TILE = (1100, 900)


def _blob_layer(w: int, h: int, scale: float, q: int = 4) -> Image.Image:
    """Smooth colour field (no grain) at full size."""
    sw, sh = w // q + 2, h // q + 2
    img = Image.new("RGB", (sw, sh), BASE_RGB)
    tx, ty = _TILE[0] * scale, _TILE[1] * scale
    nx, ny = int(math.ceil(w / tx)), int(math.ceil(h / ty))
    for ix in range(nx):
        for iy in range(ny):
            for cx, cy, r, col, alpha, blur in _BLOBS:
                if ix % 2:                       # mirror alternate tiles so big windows do not look tiled
                    cx = _TILE[0] - cx
                x, y = (ix * tx + cx * scale) / q, (iy * ty + cy * scale) / q
                rr = r * scale / q
                mask = Image.new("L", (sw, sh), 0)
                ImageDraw.Draw(mask).ellipse((x - rr, y - rr, x + rr, y + rr), fill=int(255 * alpha))
                mask = mask.filter(ImageFilter.GaussianBlur(max(1.0, blur * scale / q)))
                img.paste(col, mask=mask)
    return img.resize((sw * q, sh * q), Image.BICUBIC).crop((0, 0, w, h))


def _add_grain(img: Image.Image, sigma: float) -> Image.Image:
    noise = Image.effect_noise(img.size, sigma).convert("RGB")
    return ImageChops.add(img, noise, 1.0, -128)


def soften(img: Image.Image, radius: float, q: int = 4) -> Image.Image:
    """Gaussian blur through a down/up-sample: ~O(1) cost, identical look for every panel."""
    w, h = img.size
    small = img.resize((max(1, w // q), max(1, h // q)), Image.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(max(0.5, radius / q)))
    return small.resize((w, h), Image.BICUBIC)


def build_backdrop(w: int, h: int, scale: float = 1.0) -> Tuple[Image.Image, Image.Image]:
    """(sharp, soft) window backdrops: the bare mesh with film grain, and the same
    mesh blurred (what frosted glass shows)."""
    field = _blob_layer(w, h, scale)
    sharp = _add_grain(field, 4.6)
    soft = _add_grain(soften(field, BLUR_RADIUS * scale), 2.5)
    return sharp, soft


@lru_cache(maxsize=48)
def _pane_masks(W: int, H: int, ml: int, mt: int, mr: int, mb: int, r: int):
    """Cached geometry for a glass pane: AA panel mask, lit border, top highlight, soft shadow, gloss."""
    ss = 3
    x0, y0, x1, y1 = ml, mt, W - mr, H - mb

    def rr(inset: int) -> Image.Image:
        big = Image.new("L", (W * ss, H * ss), 0)
        ImageDraw.Draw(big).rounded_rectangle(
            (x0 * ss + inset, y0 * ss + inset, x1 * ss - 1 - inset, y1 * ss - 1 - inset),
            radius=max(0, r * ss - inset), fill=255)
        return big.resize((W, H), Image.LANCZOS)

    panel, inner, inner2 = rr(0), rr(ss), rr(2 * ss)
    ring = ImageChops.subtract(panel, inner)
    gx = Image.linear_gradient("L").rotate(90).resize((W, H))      # dark left -> light right
    gy = Image.linear_gradient("L").resize((W, H))                  # dark top -> light bottom
    diag = ImageChops.add(gx, gy, 2.0)                              # 0 top-left .. 255 bottom-right
    border_a = ImageChops.multiply(ring, diag.point(lambda v: int(255 * (0.40 - 0.34 * v / 255))))
    top_fade = ImageChops.invert(gy).point(lambda v: int(max(0, v - 150) * 255 / 105 * 0.20))
    hilite = ImageChops.multiply(ImageChops.subtract(inner, inner2), top_fade)
    gloss = ImageChops.multiply(panel, ImageChops.invert(gy).point(lambda v: int(max(0, v - 140) * 0.20)))
    sh = Image.new("L", (W, H), 0)
    dy = max(2, mb // 2)
    ImageDraw.Draw(sh).rounded_rectangle((x0, y0 + dy, x1 - 1, y1 - 1 + dy), radius=r, fill=255)
    shadow = sh.filter(ImageFilter.GaussianBlur(max(2, mb * 0.62))).point(lambda v: int(v * 0.62))
    return panel, border_a, hilite, gloss, shadow


def glass_panel(sharp: Image.Image, soft: Image.Image, margins: Tuple[int, int, int, int], r: int,
                tint: Optional[str] = None) -> Image.Image:
    """Frosted pane over *sharp* (bare backdrop crop); interior shows *soft* (blurred crop), dimmed and
    veiled white, with a lit 1px border, top highlight and soft drop shadow. Returns RGB, same size."""
    W, H = sharp.size
    ml, mt, mr, mb = margins
    panel, border_a, hilite, gloss, shadow = _pane_masks(W, H, ml, mt, mr, mb, r)
    out = sharp.convert("RGBA")
    black = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    black.putalpha(shadow)
    out.alpha_composite(black)
    inter = Image.blend(soft, Image.new("RGB", (W, H), DARK_RGB), 1.0 - GLASS_BRIGHTNESS)
    inter = Image.blend(inter, Image.new("RGB", (W, H), (255, 255, 255)), GLASS_TINT)
    if tint:
        inter = Image.blend(inter, Image.new("RGB", (W, H), _rgb(tint)), 0.10)
    inter = ImageChops.darker(inter, Image.new("RGB", (W, H), GLASS_CEILING))
    out.paste(inter, (0, 0), panel)
    white = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    for alpha_mask in (gloss, hilite):
        layer = white.copy()
        layer.putalpha(alpha_mask)
        out.alpha_composite(layer)
    ring = Image.new("RGBA", (W, H), (_rgb(tint) if tint else (255, 255, 255)) + (255,))
    ring.putalpha(border_a)
    out.alpha_composite(ring)
    return out.convert("RGB")


@lru_cache(maxsize=48)
def _inset_masks(W: int, H: int, r: int):
    ss = 3

    def rr(inset: int) -> Image.Image:
        big = Image.new("L", (W * ss, H * ss), 0)
        ImageDraw.Draw(big).rounded_rectangle((inset, inset, W * ss - 1 - inset, H * ss - 1 - inset),
                                              radius=max(0, r * ss - inset), fill=255)
        return big.resize((W, H), Image.LANCZOS)

    panel, inner = rr(0), rr(ss)
    ring = ImageChops.subtract(panel, inner).point(lambda v: int(v * 0.16))
    top = ImageChops.invert(Image.linear_gradient("L").resize((W, 8))).point(lambda v: int(v * 0.34))
    shade = Image.new("L", (W, H), 0)
    shade.paste(top, (0, 0))
    shade = ImageChops.multiply(shade, inner)
    return panel, ring, shade


def inset_panel(parent: Image.Image, r: int, opaque: Optional[Tuple[int, int, int]] = None,
                darken: float = 0.34) -> Image.Image:
    """Sunken field: translucent dark (or solid *opaque*) fill, faint border, soft inner top shadow."""
    W, H = parent.size
    panel, ring, shade = _inset_masks(W, H, r)
    out = parent.convert("RGBA")
    if opaque:
        body = Image.new("RGB", (W, H), opaque)
    else:
        body = Image.blend(parent, Image.new("RGB", (W, H), (4, 5, 10)), darken)
    out.paste(body, (0, 0), panel)
    for color, mask in (((0, 0, 0), shade), ((255, 255, 255), ring)):
        layer = Image.new("RGBA", (W, H), color + (255,))
        layer.putalpha(mask)
        out.alpha_composite(layer)
    return out.convert("RGB")


def sidebar_pane(soft: Image.Image) -> Image.Image:
    """Stronger frosted pane for the sidebar (more dimming, lit right edge)."""
    W, H = soft.size
    out = Image.blend(soft, Image.new("RGB", (W, H), DARK_RGB), 0.52)
    out = Image.blend(out, Image.new("RGB", (W, H), (255, 255, 255)), 0.045)
    edge = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    d = ImageDraw.Draw(edge)
    d.line([(W - 1, 0), (W - 1, H)], fill=(255, 255, 255, 34))
    d.line([(W - 2, 0), (W - 2, H)], fill=(255, 255, 255, 10))
    out = out.convert("RGBA")
    out.alpha_composite(edge)
    return out.convert("RGB")


def solid_panel(W: int, H: int, r: int, fill=(22, 24, 36), tint: Optional[str] = None) -> Image.Image:
    """Opaque 'glass-look' pane for popups (toasts/tooltips) that have no backdrop to sample."""
    m = (0, 0, 0, 0)
    panel, border_a, hilite, gloss, _shadow = _pane_masks(W, H, *m, r)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.paste(Image.new("RGB", (W, H), fill), (0, 0), panel)
    for color, mask in (((255, 255, 255), gloss), ((255, 255, 255), hilite),
                        (_rgb(tint) if tint else (255, 255, 255), border_a)):
        layer = Image.new("RGBA", (W, H), color + (255,))
        layer.putalpha(mask)
        out.alpha_composite(layer)
    return out


@lru_cache(maxsize=512)
def glass_button(kind: str, state: str, w: int, h: int, r: int, ring: bool = False) -> Optional[Image.Image]:
    """Translucent button face overlay (RGBA, widget-sized) for secondary / ghost / danger kinds."""
    W = "#FFFFFF"
    if kind == "danger":
        fill_a = {"normal": 0.0, "hover": 0.15, "pressed": 0.24, "disabled": 0.0}[state]
        out_a = {"normal": 0.55, "hover": 0.85, "pressed": 0.85, "disabled": 0.18}[state]
        base = theme.ERROR
    elif kind == "ghost":
        fill_a = {"normal": 0.0, "hover": 0.085, "pressed": 0.045, "disabled": 0.0}[state]
        out_a, base = 0.0, W
    else:
        fill_a = {"normal": 0.08, "hover": 0.135, "pressed": 0.045, "disabled": 0.03}[state]
        out_a = {"normal": 0.20, "hover": 0.34, "pressed": 0.12, "disabled": 0.08}[state]
        base = W
    if not (fill_a or out_a or ring):
        return None
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if fill_a or out_a:
        out.alpha_composite(rounded_rect(w, h, r, base, base if out_a else None, 1,
                                         alpha=fill_a if fill_a else 0.0, outline_alpha=out_a,
                                         gloss=0.0 if kind != "secondary" else 0.0))
    if ring:
        out.alpha_composite(rounded_rect(w, h, r, None, theme.FOCUS_RING, 2))
    return out


@lru_cache(maxsize=256)
def tone_chip(w: int, h: int, color: str) -> Image.Image:
    """Translucent tinted pill: tone colour at 15% with a 38% border."""
    return rounded_rect(w, h, h // 2, color, color, 1, alpha=0.15, outline_alpha=0.40)


@lru_cache(maxsize=128)
def nav_face(w: int, h: int, r: int, state: str, ring: bool) -> Optional[Image.Image]:
    fill_a, out_a = {"active": (0.10, 0.17), "hover": (0.055, 0.0), "normal": (0.0, 0.0)}[state]
    if not (fill_a or ring):
        return None
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if fill_a:
        out.alpha_composite(rounded_rect(w, h, r, "#FFFFFF", "#FFFFFF" if out_a else None, 1,
                                         alpha=fill_a, outline_alpha=out_a))
    if ring:
        out.alpha_composite(rounded_rect(w, h, r, None, theme.FOCUS_RING, 2))
    return out
