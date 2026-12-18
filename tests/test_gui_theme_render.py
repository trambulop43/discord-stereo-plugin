"""Palette accessibility and PIL drawing helpers (no display needed)."""
from __future__ import annotations

import pytest

from stereopatch.gui import render, theme


SURFACES = [theme.BG, theme.SURFACE, theme.SURFACE_2, "#0B0D12"]


@pytest.mark.parametrize("fg", [theme.TEXT, theme.TEXT_2, theme.TEXT_3, theme.ACCENT_TEXT, theme.CYAN,
                                theme.OK, theme.WARN, theme.ERROR])
@pytest.mark.parametrize("bg", SURFACES)
def test_text_colours_meet_wcag_aa(fg, bg):
    assert theme.contrast(fg, bg) >= 4.5, (fg, bg, theme.contrast(fg, bg))


@pytest.mark.parametrize("tone", ["ok", "warn", "error", "accent", "info", "neutral", "muted"])
def test_pill_tones_meet_aa_on_their_soft_background(tone):
    fg, soft = theme.TONES[tone]
    assert theme.contrast(fg, soft) >= 4.5


def test_primary_button_text_contrast_on_both_gradient_ends():
    for end in (theme.ACCENT_LO, theme.ACCENT_HI, theme.ACCENT_PRESSED):
        assert theme.contrast(theme.TEXT_ON_ACCENT, end) >= 4.5


def test_secondary_text_on_hover_surface():
    assert theme.contrast(theme.TEXT_2, theme.SURFACE_3) >= 4.5
    assert theme.contrast(theme.TEXT_3, theme.SURFACE_3) >= 4.0


def test_colour_helpers():
    assert theme.hex_to_rgb("#0E1015") == (14, 16, 21)
    assert theme.rgb_to_hex((14, 16, 21)) == "#0E1015"
    assert theme.mix("#000000", "#FFFFFF", 0.5) == "#808080"
    assert theme.contrast("#FFFFFF", "#000000") == pytest.approx(21.0)
    assert theme.ease_out(0) == 0 and theme.ease_out(1) == 1 and 0 < theme.ease_out(0.5) < 1


def test_type_scale_matches_brief():
    sizes = {k: v[0] for k, v in theme.TYPE.items()}
    assert sizes["display"] == 26 and sizes["title"] == 18 and sizes["body"] == 13 and sizes["caption"] == 11


def test_scale_function_rounds_and_floors_at_one():
    theme.set_scale(1.5)
    try:
        assert theme.S(10) == 15 and theme.S(1) == 2
        theme.set_scale(0.5)           # never shrink below 100%
        assert theme.S(10) == 10
    finally:
        theme.set_scale(1.0)


def test_rounded_rect_has_transparent_corners_and_opaque_centre():
    im = render.rounded_rect(60, 30, 12, "#336699")
    assert im.size == (60, 30)
    assert im.getpixel((0, 0))[3] == 0
    assert im.getpixel((30, 15)) == (0x33, 0x66, 0x99, 255)


def test_hollow_ring_is_transparent_inside():
    ring = render.rounded_rect(40, 40, 10, None, "#37D5F2", 2)
    assert ring.getpixel((20, 20))[3] == 0
    assert ring.getpixel((20, 0))[3] > 0 or ring.getpixel((20, 1))[3] > 0


def test_gradient_button_and_switch_sizes():
    m = 8
    b = render.glow_button(120, 40, 10, (theme.ACCENT_LO, theme.ACCENT_HI), theme.ACCENT, m, theme.CYAN)
    assert b.size == (120 + 2 * m, 40 + 2 * m)
    left, right = b.getpixel((m + 3, m + 20)), b.getpixel((m + 116, m + 20))
    assert left != right                                     # it really is a gradient
    sw = render.switch_image(46, 26, 1.0, theme.ACCENT, theme.SURFACE_3, "#FFFFFF", 0)
    assert sw.size == (46, 26)
    off = render.switch_image(46, 26, 0.0, theme.ACCENT, theme.SURFACE_3, "#FFFFFF", 0)
    assert sw.getpixel((6, 13)) != off.getpixel((6, 13))     # track colour differs between states


def test_card_corners_and_bar():
    tiles = render.card_corners(14, theme.SURFACE, theme.BORDER, 1)
    assert len(tiles) == 4 and all(t.size == (14, 14) for t in tiles)
    bar = render.bar_image(200, 8, 0.5, theme.ACCENT_LO, theme.CYAN, theme.SURFACE_2)
    assert bar.width == 200 and bar.height >= 8


@pytest.mark.parametrize("name", ["patch", "license", "log", "about", "copy", "check", "alert", "error", "info",
                                  "close", "restore", "power", "play", "eye", "paste", "trash", "chevron",
                                  "chevron_down", "chevron_up"])
def test_every_icon_draws_something(name):
    im = render.icon(name, 24, "#FFFFFF")
    assert im.size == (24, 24)
    assert im.getchannel("A").getbbox() is not None


def test_logo_and_app_icon():
    assert render.logo_mark(64).size == (64, 64)
    assert render.app_icon(32).size == (32, 32)
    assert render.channel_tile(40, theme.CYAN, theme.CYAN_SOFT).size == (40, 40)


# ---- glass (display-free) ---------------------------------------------------------------------------
def _hex(rgb):
    return "#%02X%02X%02X" % tuple(rgb)


@pytest.mark.parametrize("fg,min_ratio", [
    (theme.TEXT, 4.5), (theme.TEXT_2, 4.5), (theme.TEXT_3, 4.5), (theme.ACCENT_TEXT, 4.5),
    (theme.OK, 4.5), (theme.WARN, 4.5), (theme.ERROR, 4.5), (theme.CYAN, 4.5),
])
def test_text_is_aa_on_the_brightest_glass_possible(fg, min_ratio):
    """Panes are capped per channel at GLASS_CEILING, so this is the worst background text can ever sit on."""
    assert theme.contrast(fg, _hex(render.GLASS_CEILING)) >= min_ratio


def test_glass_panes_never_exceed_the_ceiling():
    sharp, soft = render.build_backdrop(420, 300)
    assert sharp.size == soft.size == (420, 300) and sharp.mode == soft.mode == "RGB"
    pane = render.glass_panel(sharp.crop((0, 0, 360, 200)), soft.crop((0, 0, 360, 200)), (10, 4, 10, 14), 16)
    assert pane.size == (360, 200)
    inner = pane.crop((40, 24, 320, 170))                         # inside border/gloss/shadow
    assert all(inner.getextrema()[c][1] <= render.GLASS_CEILING[c] + 6 for c in range(3))


def test_inset_and_sidebar_panes_keep_their_size():
    sharp, soft = render.build_backdrop(300, 240)
    assert render.inset_panel(soft.crop((0, 0, 200, 40)), 10).size == (200, 40)
    assert render.sidebar_pane(soft.crop((0, 0, 120, 240))).size == (120, 240)
