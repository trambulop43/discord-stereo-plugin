"""Patch page: install card, master switch, feature toggles, actions, progress."""
from __future__ import annotations

from typing import Dict, List, Optional

from .. import render, theme
from ..theme import S
from ..viewmodel import (
    ADVANCED_KEYS,
    ADVANCED_NOTE,
    BASIC_KEYS,
    FEATURE_KEYS,
    STEP_LABELS,
    BackendError,
    FeatureInfo,
    InstallInfo,
    InstallStatus,
    build_features,
    install_state,
    patch_controls,
    report_headline,
    shorten_path,
    steps_for,
)
from ..widgets import (
    Box,
    Button,
    Card,
    GlassIcon,
    ChipGroup,
    Pill,
    ProgressBar,
    StepIndicator,
    Switch,
    Tooltip,
    WrapLabel,
    divider,
    label,
)
from .base import Page

SIG_TAGS = {
    "unverified": ("unverified", "warn"),
    "verified": ("verified", "ok"),
    "missing": ("no signature", "muted"),
}


class PatchPage(Page):
    key = "patch"
    title = "Patch"
    subtitle = "Stereo, higher bitrate and unfiltered audio for Discord voice."
    bleed = 10  # logical px: room the glowing primary button needs around itself

    def __init__(self, app, parent):
        super().__init__(app, parent)
        self.installs: List[InstallInfo] = []
        self.index = 0
        self.status = InstallStatus()
        self.features: List[FeatureInfo] = build_features({})
        self.selected: Dict[str, bool] = {f.key: f.default_on for f in self.features}
        self.adv_open = False
        self.busy = False
        self.loaded = False
        self.mode = "loading"
        self._chip_labels: List[str] = []
        self._rows: Dict[str, dict] = {}
        self._steps: List[str] = []
        self._build_loading()
        self._build_empty()
        self._build_main()
        self._show_mode("loading")

    # ------------------------------------------------------------------ build
    def _build_loading(self) -> None:
        self.loading = label(self.col, "Looking for Discord\u2026", "body", theme.TEXT_3, theme.BG)

    def _build_empty(self) -> None:
        self.empty = Card(self.col, pad=32)
        b = self.empty.body
        GlassIcon(b, render.channel_tile(S(64), theme.TEXT_3)).pack(pady=(S(6), S(14)))
        label(b, "No Discord installation found", "title", theme.TEXT, theme.SURFACE, anchor="center").pack(fill="x")
        WrapLabel(b, "Install Discord (Stable, PTB or Canary) and open it once, then scan again. "
                     "Scanning only looks; it never changes anything.", "body", theme.TEXT_2, theme.SURFACE,
                  justify="center", anchor="center").pack(fill="x", pady=(S(8), S(18)), padx=S(40))
        self.scan_btn = Button(b, "Scan again", self.reload, kind="primary", icon="restore", height=44, bg=theme.SURFACE)
        self.scan_btn.pack(pady=(0, S(6)))

    def _build_main(self) -> None:
        self.main = Box(self.col, bg=theme.BG, slack=(S(320), S(500)))
        self._build_banner()
        self._build_install_card()
        self._build_master_card()
        self._build_features_card()
        self._build_advanced_card()
        self._build_actions()
        self._build_progress()

    def _build_install_card(self) -> None:
        card = self.install_card = Card(self.main)
        b = card.body
        top = Box(b, bg=theme.SURFACE)
        top.pack(fill="x")
        self.tile = GlassIcon(top, None, bg=theme.SURFACE)
        self.tile.pack(side="left", padx=(0, S(14)))
        self.state_pill = Pill(top, "Not patched", "neutral", bg=theme.SURFACE, height=28, role="label")
        self.state_pill.pack(side="right")
        mid = Box(top, bg=theme.SURFACE)
        mid.pack(side="left", fill="x", expand=True)
        row = Box(mid, bg=theme.SURFACE)
        row.pack(fill="x")
        self.install_title = label(row, "Discord", "title", theme.TEXT, theme.SURFACE)
        self.install_title.pack(side="left")
        self.channel_pill = Pill(row, "Stable", "accent", bg=theme.SURFACE, dot=False, height=22, role="caption_bold")
        self.channel_pill.pack(side="left", padx=(S(10), 0))
        self.version_label = label(mid, "", "label", theme.TEXT_3, theme.SURFACE)
        self.version_label.pack(fill="x", pady=(S(2), 0))
        divider(b, theme.BORDER).pack(fill="x", pady=S(14))
        prow = Box(b, bg=theme.SURFACE)
        prow.pack(fill="x")
        label(prow, "MODULE", "caption_bold", theme.TEXT_3, theme.SURFACE).pack(side="left", padx=(0, S(12)))
        self.path_label = label(prow, "", "mono_small", theme.TEXT_2, theme.SURFACE)
        self.path_label.pack(side="left", fill="x", expand=True)
        self.path_tip = Tooltip(self.path_label, "")
        self.chips = ChipGroup(prow, self._pick_install, bg=theme.SURFACE)
        self.add(card)

    def _build_master_card(self) -> None:
        card = self.master_card = Card(self.main, pad=20, pad_y=18, accent=None)
        b = card.body
        right = Box(b, bg=theme.SURFACE)
        right.pack(side="right")
        left = Box(b, bg=theme.SURFACE)
        left.pack(side="left", fill="x", expand=True)
        label(left, "Patch active", "heading", theme.TEXT, theme.SURFACE).pack(fill="x")
        WrapLabel(left, "Off puts Discord's original voice module back. Discord must be restarted for it to "
                        "take effect.", "label", theme.TEXT_3, theme.SURFACE).pack(fill="x", pady=(S(3), 0), padx=(0, S(20)))
        self.master_text = label(right, "OFF", "caption_bold", theme.TEXT_3, theme.SURFACE, width=4, anchor="e")
        self.master_text.pack(side="left", padx=(0, S(12)))
        self.master_switch = Switch(right, False, self._on_master, bg=theme.SURFACE, size="large", optimistic=False)
        self.master_switch.pack(side="left")
        Tooltip(self.master_switch, "Turn the patch on or off. Off restores the original voice module and works "
                             "without a license.")
        self.add(card)

    def _build_features_card(self) -> None:
        card = self.features_card = Card(self.main, pad=20, pad_y=16)
        b = card.body
        head = Box(b, bg=theme.SURFACE)
        head.pack(fill="x", pady=(0, S(4)))
        label(head, "Features", "heading", theme.TEXT, theme.SURFACE).pack(side="left")
        label(head, "choose what to apply", "caption", theme.TEXT_3, theme.SURFACE).pack(side="left", padx=(S(10), 0), pady=(S(2), 0))
        self.rows_frame = Box(b, bg=theme.SURFACE)
        self.rows_frame.pack(fill="x")
        for i, f in enumerate(f for f in self.features if f.key in BASIC_KEYS):
            self._make_row(f, self.rows_frame, first=(i == 0))
        self.add(card)

    def _build_advanced_card(self) -> None:
        """Opt-in features (forced 384 kbps bitrate, no noise suppression): collapsed and off by default."""
        card = self.adv_card = Card(self.main, pad=20, pad_y=16)
        b = card.body
        head = Box(b, bg=theme.SURFACE)
        head.pack(fill="x")
        self.adv_btn = Button(head, "Show", self._toggle_advanced, kind="ghost", icon="chevron_down", height=34,
                              bg=theme.SURFACE, padx=12)
        self.adv_btn.pack(side="right")
        self.adv_pill = Pill(head, "off", "muted", bg=theme.SURFACE, dot=False, height=22, role="caption_bold")
        self.adv_pill.pack(side="right", padx=(S(12), S(8)))
        title = label(head, "Advanced", "heading", theme.TEXT, theme.SURFACE)
        title.pack(side="left")
        label(head, "optional \u00b7 off by default", "caption", theme.TEXT_3, theme.SURFACE).pack(
            side="left", padx=(S(10), 0), pady=(S(2), 0))
        Tooltip(self.adv_btn, "Show or hide the optional features. They are never applied unless you turn them on.")
        self.adv_body = Box(b, bg=theme.SURFACE)
        note = Card(self.adv_body, kind="inset", radius=10, pad=14, pad_y=11)
        note.pack(fill="x", pady=(S(12), S(4)))
        GlassIcon(note.body, render.icon("alert", S(18), theme.WARN), bg=theme.SURFACE).pack(
            side="left", anchor="n", padx=(0, S(10)), pady=(S(1), 0))
        WrapLabel(note.body, ADVANCED_NOTE, "label", theme.TEXT_2, theme.SURFACE).pack(side="left", fill="x", expand=True)
        self.adv_rows = Box(self.adv_body, bg=theme.SURFACE)
        self.adv_rows.pack(fill="x")
        for i, f in enumerate(f for f in self.features if f.key in ADVANCED_KEYS):
            self._make_row(f, self.adv_rows, first=(i == 0))
        self.add(card)

    def _toggle_advanced(self) -> None:
        self.adv_open = not self.adv_open
        self._sync_advanced()

    def _sync_advanced(self) -> None:
        if self.adv_open:
            self.adv_body.pack(fill="x")
        else:
            self.adv_body.pack_forget()
        self.adv_btn.set_text("Hide" if self.adv_open else "Show")
        self.adv_btn.set_icon("chevron_up" if self.adv_open else "chevron_down")

    def _make_row(self, f: FeatureInfo, parent: Box, first: bool) -> None:
        if not first:
            divider(parent, theme.BORDER).pack(fill="x")
        row = Box(parent, bg=theme.SURFACE)
        row.pack(fill="x", pady=S(9))
        sw = Switch(row, self.selected[f.key], lambda v, k=f.key: self._toggle_feature(k, v), bg=theme.SURFACE)
        sw.pack(side="left", padx=(0, S(16)))
        tag = Pill(row, "unverified", "warn", bg=theme.SURFACE, dot=False, height=22, role="caption_bold")
        tag.pack(side="right", padx=(S(12), 0))
        txt = Box(row, bg=theme.SURFACE)
        txt.pack(side="left", fill="x", expand=True)
        title = label(txt, f.label, "body_bold", theme.TEXT, theme.SURFACE)
        title.pack(fill="x")
        desc = WrapLabel(txt, f.description, "label", theme.TEXT_3, theme.SURFACE)
        desc.pack(fill="x", pady=(S(1), 0))
        tip_sw = Tooltip(sw, f.tooltip)
        Tooltip(title, f.tooltip)
        self._rows[f.key] = {"switch": sw, "tag": tag, "title": title, "tip": tip_sw, "feature": f}

    def _build_actions(self) -> None:
        row = self.actions = Box(self.main, bg=theme.BG)
        # the primary button's glow margin is absorbed by Page.bleed so its visible edge lines up with the cards
        self.patch_btn = Button(row, "Patch Discord", lambda: self.start_patch(False), kind="primary", icon="power",
                                width=216, height=50, bg=theme.BG, role="button")
        self.patch_btn.pack(side="left")
        self.dry_btn = Button(row, "Dry run", lambda: self.start_patch(True), kind="secondary", icon="eye", height=44,
                              bg=theme.BG)
        self.dry_btn.pack(side="left", padx=(S(4), 0))
        Tooltip(self.dry_btn, "Check which changes would be made without writing anything.")
        self.restore_btn = Button(row, "Restore original", self.start_restore, kind="secondary", icon="restore",
                                  height=44, bg=theme.BG)
        self.restore_btn.pack(side="right", padx=(0, S(self.bleed)))
        Tooltip(self.restore_btn, "Put the original voice module back from the backup. Always available.")
        self.main_actions_row = row
        row.pack(fill="x", pady=(S(4), 0))

    def _build_banner(self) -> None:
        """'License required' call-to-action, shown above everything while unlicensed."""
        card = self.banner = Card(self.main, pad=18, pad_y=14, accent=theme.ACCENT_TEXT)
        b = card.body
        GlassIcon(b, render.channel_tile(S(40), theme.ACCENT_TEXT)).pack(side="left", padx=(0, S(14)))
        self.activate_btn = Button(b, "Activate license", lambda: self.app.navigate("license"), kind="secondary",
                                   icon="license", height=40, bg=theme.SURFACE)
        self.activate_btn.pack(side="right")          # fixed-size items first, then the expanding text
        mid = Box(b, bg=theme.SURFACE)
        mid.pack(side="left", fill="x", expand=True)
        label(mid, "Patching is locked", "heading", theme.TEXT, theme.SURFACE).pack(fill="x")
        WrapLabel(mid, "Activate a developer-issued license to patch. Turning the patch off and restoring "
                       "the original always work.", "label", theme.TEXT_2, theme.SURFACE).pack(fill="x", pady=(S(2), 0),
                                                                                              padx=(0, S(12)))

    def _build_progress(self) -> None:
        self.progress = Box(self.main, bg=theme.BG)
        top = Box(self.progress, bg=theme.BG)
        top.pack(fill="x")
        self.step_text = label(top, "", "body_bold", theme.TEXT, theme.BG)
        self.step_text.pack(side="left")
        self.step_pct = label(top, "", "caption", theme.TEXT_3, theme.BG)
        self.step_pct.pack(side="right")
        self.bar = ProgressBar(self.progress, bg=theme.BG)
        self.bar.pack(fill="x", pady=(S(8), S(10)))
        self.steps_ui = StepIndicator(self.progress, bg=theme.BG)
        self.steps_ui.pack(fill="x")

    # ----------------------------------------------------------------- layout
    def _show_mode(self, mode: str) -> None:
        for w in (self.loading, self.empty, self.main):
            w.pack_forget()
        if mode == "loading":
            self.loading.pack(fill="x", pady=S(8), padx=S(self.bleed))
        elif mode == "empty":
            self.empty.pack(fill="x")
        else:
            self.main.pack(fill="x")
        self.mode = mode

    # ------------------------------------------------------------------- data
    @property
    def current(self) -> Optional[InstallInfo]:
        return self.installs[self.index] if self.installs else None

    def on_show(self) -> None:
        if not self.loaded:
            self.reload()

    def reload(self) -> None:
        if self.busy:
            return
        self.app.log.add("info", "Scanning for Discord installations\u2026")
        backend = self.app.backend

        def work():
            installs = backend.list_installs()
            if not installs:
                return installs, InstallStatus(), backend.feature_signatures(None)
            idx = min(self.index, len(installs) - 1)
            return installs, backend.get_status(installs[idx]), backend.feature_signatures(installs[idx])

        self.app.runner.submit(work, self._loaded, self._load_failed)

    def _loaded(self, data) -> None:
        installs, status, sigs = data
        self.loaded = True
        self.installs = installs
        self.index = min(self.index, max(0, len(installs) - 1))
        self.status = status
        self._set_signatures(sigs)
        if installs:
            self.app.log.add("ok", f"Found {len(installs)} installation(s): "
                                   + ", ".join(f"{i.channel} {i.app_version}" for i in installs))
        else:
            self.app.log.add("warn", "No Discord installation found.")
        self.apply_state(rebuild=True)

    def _load_failed(self, exc: BaseException) -> None:
        self.loaded = True
        self.installs = []
        self.app.log.add("error", f"Scan failed: {exc}")
        self.app.toasts.show(str(exc), "error", "Could not scan for Discord")
        self.apply_state(rebuild=True)

    def _set_signatures(self, sigs: Dict[str, str]) -> None:
        self.features = build_features(sigs)
        for f in self.features:
            row = self._rows[f.key]
            row["feature"] = f
            text, tone = SIG_TAGS[f.signature]
            row["tag"].set(text, tone)
            tip = f.tooltip
            if f.signature == "unverified":
                tip += "\n\nUnverified: this signature has not been confirmed by ear yet."
            elif f.signature == "missing":
                tip += "\n\nNo signature exists for this Discord build, so this cannot be applied."
            row["tip"].set_text(tip)

    def _pick_install(self, i: int) -> None:
        if i == self.index or self.busy:
            return
        self.index = i
        self.status = InstallStatus()
        self.app.runner.submit(lambda: (self.app.backend.get_status(self.installs[i]),
                                        self.app.backend.feature_signatures(self.installs[i])),
                               self._picked, self._load_failed)

    def _picked(self, data) -> None:
        self.status, sigs = data
        self._set_signatures(sigs)
        self.apply_state()

    def refresh_status(self) -> None:
        inst = self.current
        if inst is None:
            return
        self.app.runner.submit(lambda: self.app.backend.get_status(inst),
                               lambda st: (setattr(self, "status", st), self.apply_state()),
                               self._load_failed)

    # ------------------------------------------------------------------ state
    def on_license_changed(self) -> None:
        if self.loaded:
            self.apply_state()

    def _selected_features(self) -> List[str]:
        return [k for k in FEATURE_KEYS
                if self.selected.get(k) and self._rows[k]["feature"].signature != "missing"]

    def apply_state(self, rebuild: bool = False) -> None:
        if not self.installs:
            if self.mode != "empty":
                self._show_mode("empty")
            return
        if self.mode != "main":
            self._show_mode("main")
        inst = self.current
        assert inst is not None
        lic = self.app.license
        st = install_state(self.status, lic.valid)

        # install card
        self.install_title.configure(text=inst.title)
        fg, soft = theme.CHANNEL_COLORS.get(inst.channel, theme.CHANNEL_COLORS["Stable"])
        self.channel_pill._override = (fg, soft)
        self.channel_pill.set(inst.channel, "accent")
        self.version_label.configure(text=f"Version {inst.app_version}" if inst.app_version else "")
        self.path_label.configure(text=shorten_path(inst.module_dir, 40 if len(self.installs) > 1 else 58))
        self.path_tip.set_text(inst.module_dir)
        self.tile.set_image(render.channel_tile(S(46), fg))
        self.state_pill.set(st.pill.text, st.pill.tone)
        if rebuild or len(self.installs) != len(getattr(self, "_chip_labels", [])):
            self._chip_labels = [i.channel for i in self.installs]
            self.chips.set_items(self._chip_labels, self.index)
            if len(self.installs) > 1:
                self.chips.pack(side="right", padx=(S(8), 0))
            else:
                self.chips.pack_forget()

        # master switch
        self.master_switch.set(st.active)
        self.master_text.configure(text="ON" if st.active else "OFF",
                                   fg=theme.OK if st.active else theme.TEXT_3)
        self.master_card.set_accent(theme.OK if st.active else None)

        # feature rows
        for k, row in self._rows.items():
            f = row["feature"]
            sw: Switch = row["switch"]
            missing = f.signature == "missing"
            sw.set_enabled(not self.busy and not missing)
            sw.set(self.selected[k] and not missing, animate=False)
            row["title"].configure(fg=theme.TEXT_3 if missing else theme.TEXT)

        n_adv = sum(1 for k in ADVANCED_KEYS if self.selected[k] and self._rows[k]["feature"].signature != "missing")
        self.adv_pill.set(f"{n_adv} on" if n_adv else "off", "warn" if n_adv else "muted")

        # actions
        ctl = patch_controls(st, lic.valid, self.busy, True)
        can_run = ctl.patch_enabled and bool(self._selected_features())
        self.patch_btn.set_text(ctl.patch_label)
        self.patch_btn.set_enabled(can_run)
        self.dry_btn.set_enabled(ctl.dry_run_enabled and bool(self._selected_features()))
        self.restore_btn.set_enabled(ctl.restore_enabled)
        self.master_switch.set_enabled(ctl.master_enabled)
        if ctl.show_activate:
            self.banner.pack(fill="x", pady=(0, max(0, S(theme.GAP) - self.banner.m[1] - self.banner.m[3])), before=self.install_card)
        else:
            self.banner.pack_forget()

    # ---------------------------------------------------------------- actions
    def _toggle_feature(self, key: str, value: bool) -> None:
        self.selected[key] = value
        self.apply_state()

    def _on_master(self, want_on: bool) -> None:
        if self.busy or self.current is None:
            return
        if want_on:
            if not self.app.license.valid:
                self.app.toasts.show("Activate a license to turn the patch on. Turning it off always works.",
                                     "warn", "License required")
                self.app.navigate("license")
                return
            self.start_patch(False, from_master=True)
        else:
            self.start_disable()

    def start_patch(self, dry_run: bool, from_master: bool = False) -> None:
        inst = self.current
        if inst is None or self.busy:
            return
        feats = self._selected_features()
        if not feats:
            self.app.toasts.show("Turn on at least one feature first.", "warn")
            return
        if not dry_run:
            detail = "The original module is backed up first. You can restore it at any time."
            if "bitrate" in feats:
                detail += " Forced bitrate sets a 384 kbps upload floor."
            ok = self.app.confirm(
                "Close Discord and patch?",
                f"Discord {inst.channel} has to be closed to patch its voice module. If it is running it will be "
                "closed now, and any call in progress will end.",
                "Close Discord & patch",
                detail=detail)
            if not ok:
                return
        backend = self.app.backend
        action = "dry run" if dry_run else "patch"

        def work():
            fn = backend.run_enable if (from_master and not dry_run) else backend.run_patch
            kwargs = {"progress": self._progress_cb, "log": self.app.log.add}
            if fn == backend.run_patch:
                kwargs["dry_run"] = dry_run
            return fn(inst, feats, **kwargs)

        def done(report) -> None:
            self.app.log.add("ok" if report.ok else "warn", report.summary)
            for line in report.results:
                lvl = "ok" if line.status in ("applied", "already") else ("warn" if line.status == "skipped" else "error")
                self.app.log.add(lvl, f"  {line.sig_id}: {line.status}" + (f" ({line.detail})" if line.detail else ""))
            title, tone = report_headline(report, f"Patched {inst.title}")
            if report.ok:
                self._finish("Dry run complete" if dry_run else "Patched", ok=True)
                self.app.toasts.show(report.summary + ("" if dry_run else ". Restart Discord to use it."), tone, title)
            else:
                self._finish("Needs attention", ok=False)
                self.app.toasts.show(report.summary, tone, title)

        self._begin(f"{action} on {inst.title}", steps_for("patch", dry_run))
        self.app.runner.submit(work, done, lambda e: self._failed(action, e))

    def start_disable(self) -> None:
        inst = self.current
        if inst is None or self.busy:
            return
        if not self.app.confirm(
                "Turn the patch off?",
                "This puts Discord's original voice module back. Discord will be closed if it is running; "
                "restart it afterwards for the change to take effect.",
                "Turn off", detail="No license is needed to turn the patch off."):
            return
        backend = self.app.backend
        self._begin(f"turning off on {inst.title}", steps_for("disable"))

        def done(ok) -> None:
            if ok:
                self.app.log.add("ok", "Patch turned off; original module restored.")
                self._finish("Original restored", ok=True)
                self.app.toasts.show("Original voice module restored. Restart Discord to apply.", "ok", "Patch is off")
            else:
                self.app.log.add("error", "Could not restore the original module.")
                self._finish("Needs attention", ok=False)
                self.app.toasts.show("Could not restore the original module.", "error", "Turn off failed")

        self.app.runner.submit(lambda: backend.run_disable(inst, progress=self._progress_cb, log=self.app.log.add),
                               done, lambda e: self._failed("turn off", e))

    def start_restore(self) -> None:
        inst = self.current
        if inst is None or self.busy:
            return
        if not self.app.confirm(
                "Restore the original module?",
                "This puts the backed-up original voice module back. Discord will be closed if it is running; "
                "restart it afterwards.",
                "Restore original",
                detail="This also switches the patch off, so it stays off after Discord updates until you turn "
                       "Patch active back on."):
            return
        backend = self.app.backend
        self._begin(f"restoring {inst.title}", ["restore", "verify"])

        def done(ok) -> None:
            if ok:
                self.app.log.add("ok", "Original module restored.")
                self._finish("Original restored", ok=True)
                self.app.toasts.show("Original voice module restored. Restart Discord to apply.", "ok", "Restored")
            else:
                self._finish("Needs attention", ok=False)
                self.app.log.add("error", "Restore reported failure (is there a backup?).")
                self.app.toasts.show("Restore reported failure. Is there a backup for this install?", "error",
                                     "Restore failed")

        self.app.runner.submit(lambda: backend.run_restore(inst, progress=self._progress_cb, log=self.app.log.add),
                               done, lambda e: self._failed("restore", e))

    # --------------------------------------------------------------- progress
    def _progress_cb(self, step: str) -> None:        # called from worker threads
        self.app.log.add("step", STEP_LABELS.get(step, step) + "\u2026")
        self.app.runner.post(lambda: self._on_step(step))

    def _begin(self, what: str, steps: List[str]) -> None:
        self.busy = True
        self._steps = steps
        self.app.log.add("info", f"Starting: {what}")
        self.steps_ui.set_steps(steps, STEP_LABELS)
        self.bar.set(0, animate=False)
        self.step_text.configure(text="Starting\u2026", fg=theme.TEXT)
        self.step_pct.configure(text="")
        self.progress.pack(fill="x", pady=(S(18), 0), padx=S(self.bleed))
        self.apply_state()
        self.scroll.reveal(self.progress)

    def _on_step(self, step: str) -> None:
        if not self.busy or step not in self._steps:
            return
        i = self._steps.index(step)
        self.step_text.configure(text=STEP_LABELS.get(step, step) + "\u2026", fg=theme.TEXT)
        self.steps_ui.set_active(step)
        frac = (i + 0.55) / len(self._steps)
        self.bar.set(frac)
        self.step_pct.configure(text=f"step {i + 1} of {len(self._steps)}")

    def _finish(self, text: str, ok: bool) -> None:
        self.busy = False
        self.step_text.configure(text=text, fg=theme.OK if ok else theme.WARN)
        self.step_pct.configure(text="")
        self.bar.set(1.0 if ok else self.bar._frac)
        self.steps_ui.set_active(None, finished=ok)
        self.refresh_status()
        self.apply_state()
        self.after(4500, self._maybe_hide_progress)

    def _maybe_hide_progress(self) -> None:
        if not self.busy:
            self.progress.pack_forget()

    def _failed(self, what: str, exc: BaseException) -> None:
        err = exc if isinstance(exc, BackendError) else BackendError(str(exc) or type(exc).__name__)
        self.app.log.add("error", f"{what} failed: {err}")
        self.busy = False
        self.step_text.configure(text=f"{what.capitalize()} failed", fg=theme.ERROR)
        self.step_pct.configure(text="")
        self.steps_ui.set_active(None)
        title = {"license": "License required", "running": "Discord is still running",
                 "signature": "Signature mismatch", "io": "File access problem"}.get(err.kind, "Something went wrong")
        self.app.toasts.show(str(err), "warn" if err.kind in ("license", "running") else "error", title)
        if err.kind == "license":
            self.app.reload_license()
            self.app.navigate("license")
        self.refresh_status()
        self.apply_state()
