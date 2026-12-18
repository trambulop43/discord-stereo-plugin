"""Glass plumbing: window backdrop, "what is behind this widget" lookup, refresh scheduling.

Tk widgets cannot be translucent, so the look is faked: the window owns ONE pre-rendered
backdrop (gradient mesh + film grain, plus a blurred twin). Hosts (page canvases, the sidebar,
dialogs) display a crop of it; frosted cards render a pane from the blurred crop; every other
widget takes its own background from the crop of whatever sits behind it. That is why no widget
ever has a seam: its "transparent" background is literally the same pixels.

All of the pixel work lives in :mod:`render`; this module only decides *which* pixels.
"""
from __future__ import annotations

import time
import tkinter as tk
from typing import Dict, List, Optional, Set, Tuple

from PIL import Image

from . import render, theme


# --------------------------------------------------------------------------
# backdrop
# --------------------------------------------------------------------------
class WindowBackdrop:
    """Sharp + blurred mesh sized to the whole screen so resizing never needs a re-render."""

    def __init__(self, w: int, h: int, scale: Optional[float] = None):
        self.scale = theme.scale() if scale is None else scale
        self.w = self.h = 0
        self.sharp: Optional[Image.Image] = None
        self.soft: Optional[Image.Image] = None
        self.version = 0
        self.ensure(w, h)

    def ensure(self, w: int, h: int) -> bool:
        """Grow to cover (w, h). Returns True if re-rendered (callers must refresh)."""
        if self.sharp is not None and w <= self.w and h <= self.h:
            return False
        self.w = max(((w + 255) // 256) * 256, self.w)     # grow in steps: rare rebuilds
        self.h = max(((h + 255) // 256) * 256, self.h)
        self.sharp, self.soft = render.build_backdrop(self.w, self.h, self.scale)
        self.version += 1
        return True

    def crop(self, x: int, y: int, w: int, h: int, soft: bool = False) -> Image.Image:
        src = self.soft if soft else self.sharp
        assert src is not None
        x = max(0, min(x, max(0, src.width - 1)))
        y = max(0, min(y, max(0, src.height - 1)))
        return src.crop((x, y, x + w, y + h))


# --------------------------------------------------------------------------
# glass objects: anything that can be "behind" a child widget
# --------------------------------------------------------------------------
class Behind:
    """Result of :func:`behind`: the pixels under a widget plus a cache stamp."""

    __slots__ = ("image", "stamp")

    def __init__(self, image: Image.Image, stamp: tuple):
        self.image = image
        self.stamp = stamp


class HostGlass:
    """Glass of a canvas that shows the window backdrop (page, sidebar, dialog)."""

    kind = "host"

    def __init__(self, base: tk.Misc, origin: tk.Misc, backdrop: WindowBackdrop):
        self.base = base          # widget whose top-left is the unscrolled content origin in the window
        self.origin = origin      # widget defining content-space (0, 0); moves with scrolling
        self.backdrop = backdrop
        self.image = True         # truthy marker: this glass is ready

    @property
    def version(self) -> int:
        return self.backdrop.version

    def window_offset(self) -> Tuple[int, int]:
        top = self.base.winfo_toplevel()
        return self.base.winfo_rootx() - top.winfo_rootx(), self.base.winfo_rooty() - top.winfo_rooty()

    def crop(self, x: int, y: int, w: int, h: int, soft: bool = False) -> Image.Image:
        ox, oy = self.window_offset()
        return self.backdrop.crop(ox + x, oy + y, w, h, soft)


class PaneGlass:
    """Glass of a card: the composed pane image, so children can sample it."""

    kind = "pane"

    def __init__(self, owner: tk.Misc):
        self.base = self.origin = owner
        self.image: Optional[Image.Image] = None
        self.version = 0

    def set_image(self, img: Image.Image) -> None:
        self.image = img
        self.version += 1

    def crop(self, x: int, y: int, w: int, h: int, soft: bool = False) -> Image.Image:
        img = self.image
        assert img is not None
        x = max(0, min(x, max(0, img.width - 1)))
        y = max(0, min(y, max(0, img.height - 1)))
        return img.crop((x, y, x + w, y + h))


def find(widget: tk.Misc):
    """Nearest ancestor glass (skipping the widget itself)."""
    p = widget.master
    while p is not None:
        g = getattr(p, "glass", None)
        if g is not None and g.image is not None:
            return g
        p = p.master
    return None


def offset(widget: tk.Misc, g) -> Tuple[int, int]:
    return widget.winfo_rootx() - g.origin.winfo_rootx(), widget.winfo_rooty() - g.origin.winfo_rooty()


def locate(widget: tk.Misc):
    """(glass, x, y, key) for the pixels behind *widget*, without cropping yet (cheap cache check)."""
    g = find(widget)
    if g is None:
        return None
    x, y = offset(widget, g)
    return g, x, y, (id(g), g.version, x, y)


def behind(widget: tk.Misc, w: int, h: int) -> Optional[Behind]:
    loc = locate(widget)
    if loc is None:
        return None
    g, x, y, key = loc
    return Behind(g.crop(x, y, w, h), key)


# --------------------------------------------------------------------------
# refresh scheduling
# --------------------------------------------------------------------------
def _depth(w: tk.Misc) -> int:
    d, p = 0, w.master
    while p is not None:
        d, p = d + 1, p.master
    return d


class Manager:
    """Coalesces geometry changes into one refresh pass, parents before children.

    While the window is being resized the pass is postponed until the drag goes quiet; widgets keep
    their last image meanwhile (cards show their flat fallback colour in newly exposed areas).
    """

    QUIET = 0.12        # seconds without Configure events before refreshing
    MAX_WAIT = 3.0      # never starve a refresh longer than this (a very long drag)
    SLICE = 0.030       # seconds of rendering per tick; the rest continues on the next tick (UI stays live)

    def __init__(self, root: tk.Misc):
        self.root = root
        self.pending: Dict[int, tk.Misc] = {}
        self._after: Optional[str] = None
        self._first_request = 0.0
        self.last_resize = 0.0
        self.refreshes = 0

    def note_resize(self) -> None:
        self.last_resize = time.monotonic()

    def request(self, widget: tk.Misc) -> None:
        if not self.pending:
            self._first_request = time.monotonic()
        self.pending[id(widget)] = widget
        if self._after is None:
            self._after = self.root.after(35, self._flush)

    def _flush(self) -> None:
        self._after = None
        now = time.monotonic()
        if (now - self.last_resize < self.QUIET) and (now - self._first_request < self.MAX_WAIT):
            self._after = self.root.after(45, self._flush)
            return
        items = sorted(self.pending.values(), key=_depth)
        self.pending.clear()
        done: Set[int] = set()
        deadline = time.monotonic() + self.SLICE
        for i, w in enumerate(items):
            if i and time.monotonic() > deadline:       # out of budget: carry the rest over
                for rest in items[i:]:
                    self.pending[id(rest)] = rest
                self._after = self.root.after(1, self._flush)
                return
            self.refresh(w, done, deadline=deadline)

    def flush_now(self) -> None:
        """Run the pending pass immediately (tests, screenshots, first paint)."""
        if self._after is not None:
            try:
                self.root.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        items = sorted(self.pending.values(), key=_depth)
        self.pending.clear()
        done: Set[int] = set()
        for w in items:
            self.refresh(w, done)

    def refresh(self, widget: tk.Misc, done: Optional[Set[int]] = None, deep: bool = False,
                deadline: Optional[float] = None) -> None:
        """Refresh *widget* and descend into children only if it changed (or *deep*).

        With a *deadline*, unprocessed nodes are handed back to the pending set when time is up
        (they re-check their own stamps next tick, so nothing is lost)."""
        done = set() if done is None else done
        stack: List[tk.Misc] = [widget]
        while stack:
            if deadline is not None and time.monotonic() > deadline and id(stack[0]) not in done:
                for rest in stack:
                    self.pending[id(rest)] = rest
                if self._after is None and self.pending:
                    self._after = self.root.after(1, self._flush)
                return
            w = stack.pop(0)
            if id(w) in done:
                continue
            done.add(id(w))
            try:
                if not w.winfo_exists():
                    continue
                fn = getattr(w, "refresh_bg", None)
                changed = fn() if fn else True
                if changed and fn:
                    self.refreshes += 1
                if deep or changed:
                    stack.extend(w.winfo_children())
            except tk.TclError:
                continue

    def refresh_now(self, widget: tk.Misc) -> None:
        """Synchronous refresh of a whole subtree (used right before a page is shown)."""
        widget.update_idletasks()
        self.refresh(widget, deep=True)


_manager: Optional[Manager] = None


def install(root: tk.Misc) -> Manager:
    global _manager
    _manager = Manager(root)
    return _manager


def manager() -> Optional[Manager]:
    return _manager


def request(widget: tk.Misc) -> None:
    if _manager is not None:
        _manager.request(widget)
