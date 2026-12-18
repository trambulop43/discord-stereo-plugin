"""Locate Discord installs and their voice module on disk (read-only)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

VOICE_NODE_NAME = "discord_voice.node"

# folder name under %LocalAppData% -> channel label (compared case-insensitively)
CHANNEL_DIRS: dict[str, str] = {
    "discord": "Stable",
    "discordptb": "PTB",
    "discordcanary": "Canary",
}
CHANNEL_ORDER: tuple[str, ...] = ("Stable", "PTB", "Canary")


@dataclass(frozen=True)
class Install:
    channel: str          # "Stable" | "PTB" | "Canary"
    root: Path            # %LocalAppData%\Discord
    app_version: str      # "1.0.9274"
    module_dir: Path      # ...\modules\discord_voice-N\discord_voice
    voice_node: Path      # module_dir / "discord_voice.node"

    def to_dict(self) -> dict[str, str]:
        return {
            "channel": self.channel,
            "root": str(self.root),
            "app_version": self.app_version,
            "module_dir": str(self.module_dir),
            "voice_node": str(self.voice_node),
        }


def default_local_app_data() -> Path:
    env = os.environ.get("LOCALAPPDATA")
    return Path(env) if env else Path.home() / "AppData" / "Local"


def _numeric_key(text: str) -> tuple[int, ...] | None:
    """'1.0.9274' -> (1, 0, 9274); None when any part is not a number."""
    parts = text.split(".")
    if not parts or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def _app_dirs_newest_first(root: Path) -> list[tuple[str, Path]]:
    found: list[tuple[tuple[int, ...], str, Path]] = []
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for child in children:
        if not child.name.lower().startswith("app-") or not child.is_dir():
            continue
        version = child.name[4:]
        key = _numeric_key(version)
        if key is not None:
            found.append((key, version, child))
    found.sort(key=lambda item: item[0], reverse=True)
    return [(version, path) for _, version, path in found]


def _voice_module_dir(app_dir: Path) -> Path | None:
    """Newest ``modules/discord_voice-N/discord_voice`` containing the node, if any."""
    modules = app_dir / "modules"
    if not modules.is_dir():
        return None
    candidates: list[tuple[int, Path]] = []
    for entry in modules.iterdir():
        m = re.fullmatch(r"discord_voice-(\d+)", entry.name, flags=re.IGNORECASE)
        if m and entry.is_dir():
            module_dir = entry / "discord_voice"
            if (module_dir / VOICE_NODE_NAME).is_file():
                candidates.append((int(m.group(1)), module_dir))
    if not candidates:
        return None
    return max(candidates, key=lambda c: c[0])[1]


def find_installs(local_app_data: Path | None = None) -> list[Install]:
    """Find Stable / PTB / Canary installs under ``local_app_data`` (default %LocalAppData%).

    For each channel the highest ``app-*`` version that actually has a voice module wins.
    Result order: Stable, PTB, Canary.
    """
    base = Path(local_app_data) if local_app_data is not None else default_local_app_data()
    if not base.is_dir():
        return []
    roots: dict[str, Path] = {}
    for child in base.iterdir():
        channel = CHANNEL_DIRS.get(child.name.lower())
        if channel and child.is_dir():
            roots[channel] = child
    installs: list[Install] = []
    for channel in CHANNEL_ORDER:
        root = roots.get(channel)
        if root is None:
            continue
        for version, app_dir in _app_dirs_newest_first(root):
            module_dir = _voice_module_dir(app_dir)
            if module_dir is not None:
                installs.append(Install(
                    channel=channel,
                    root=root,
                    app_version=version,
                    module_dir=module_dir,
                    voice_node=module_dir / VOICE_NODE_NAME,
                ))
                break
    return installs
