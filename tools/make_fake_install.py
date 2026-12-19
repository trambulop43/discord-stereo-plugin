"""Build a fake ``%LocalAppData%\\Discord`` tree with a synthetic ``discord_voice.node``.

The "module" is seeded random bytes with known byte patterns planted at known offsets, so
tests can check exactly what the patcher finds and changes. Nothing here reads or touches
the real Discord install; it refuses to write into the real %LocalAppData%.

Library use (tests)::

    fake = build_fake_install(tmp_path)           # -> FakeInstall
    fake.voice_node, fake.offsets["test-stereo"], fake.signature_dicts

CLI use::

    python tools/make_fake_install.py OUT_DIR [--channel PTB] [--size 4000000]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CHANNEL_DIR = {"Stable": "Discord", "PTB": "DiscordPTB", "Canary": "DiscordCanary"}

# id -> (feature, concrete planted bytes, pattern with wildcards, patch with ?? = keep)
PLANTS: dict[str, tuple[str, str, str, str]] = {
    "test-stereo": (
        "stereo",
        "48 8B 4F E8 11 22 33 44 83 F8 01 74",
        "48 8B ?? E8 ?? ?? ?? ?? 83 F8 01 74",
        "?? ?? ?? ?? ?? ?? ?? ?? ?? ?? 02 EB",
    ),
    "test-highpass": (
        "highpass",
        "C6 80 5A 01 00 00 01 F3 0F 10 45",
        "C6 80 ?? ?? 00 00 01 F3 0F 10 ??",
        "?? ?? ?? ?? ?? ?? 00 ?? ?? ?? ??",
    ),
    "test-bitrate": (
        "bitrate",
        "B8 00 7D 00 00 EB 0C 90 41",
        "B8 00 7D 00 00 EB ?? 90 ??",
        "?? 00 DC 05 00 ?? ?? ?? ??",
    ),
    "test-gain": (
        "gain",
        "F3 0F 59 05 DE AD BE EF 0F 28 C8",
        "F3 0F 59 05 ?? ?? ?? ?? 0F 28 C8",
        "?? ?? ?? ?? ?? ?? ?? ?? 90 90 90",
    ),
}


def _hex(text: str) -> bytes:
    return bytes(int(t, 16) for t in text.split())


def default_signature_dicts() -> list[dict[str, Any]]:
    """Signature JSON objects matching the planted regions (status 'unverified')."""
    out = []
    for sid, (feature, _planted, pattern, patch) in PLANTS.items():
        out.append({
            "id": sid, "description": f"synthetic {feature} signature for tests",
            "feature": feature, "builds": ["1.0.9274"], "module_sha256": [],
            "status": "unverified", "pattern": pattern, "patch": patch,
            "expect_matches": 1, "notes": "planted by tools/make_fake_install.py",
        })
    return out


def write_signature_files(directory: Path, sigs: list[dict[str, Any]] | None = None) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for sig in sigs if sigs is not None else default_signature_dicts():
        path = directory / f"{sig['id']}.json"
        path.write_text(json.dumps(sig, indent=2), encoding="utf-8")
        paths.append(path)
    return paths


# A few lines shaped like Discord's voice-module index.js: only the parts the JS hook touches
# (the wrapper around setTransportOptions) and the globals the hook relies on (fs, path).
FAKE_INDEX_JS = """\
"use strict";
const fs = require('fs');
const path = require('path');
function bindConnectionInstance(instance) {
    return {
        destroy: () => instance.destroy(),
        setTransportOptions: (options) => instance.setTransportOptions(options),
        setSelfMute: (mute) => instance.setSelfMute(mute),
    };
}
module.exports = { bindConnectionInstance };
"""


@dataclass
class FakeInstall:
    local_app_data: Path
    root: Path
    app_dir: Path
    module_dir: Path
    voice_node: Path
    channel: str
    app_version: str
    offsets: dict[str, list[int]] = field(default_factory=dict)
    signature_dicts: list[dict[str, Any]] = field(default_factory=list)

    def read(self) -> bytes:
        return self.voice_node.read_bytes()

    @property
    def index_js(self) -> Path:
        return self.module_dir / "index.js"


def make_module_bytes(size: int = 1_000_000, seed: int = 1234,
                      copies: dict[str, int] | None = None) -> tuple[bytes, dict[str, list[int]]]:
    """Random bytes with each PLANTS entry planted once (or ``copies[id]`` times; 0 = absent)."""
    rng = random.Random(seed)
    buf = bytearray(rng.randbytes(size))
    copies = copies or {}
    total = sum(copies.get(sid, 1) for sid in PLANTS)
    slot = size // (total + 1)
    if slot < 64:
        raise ValueError("size too small for the planted patterns")
    offsets: dict[str, list[int]] = {}
    k = 0
    for sid, (_feature, planted, _pattern, _patch) in PLANTS.items():
        raw = _hex(planted)
        offsets[sid] = []
        for _ in range(copies.get(sid, 1)):
            k += 1
            off = slot * k + rng.randrange(0, slot // 2)
            buf[off:off + len(raw)] = raw
            offsets[sid].append(off)
    return bytes(buf), offsets


def _protected_dirs() -> list[Path]:
    """The real %LocalAppData% (never write a fake tree there)."""
    import tempfile
    dirs = [(Path.home() / "AppData" / "Local").resolve()]
    env = os.environ.get("LOCALAPPDATA")
    if env:
        env_path = Path(env).resolve()
        tmp = Path(tempfile.gettempdir()).resolve()
        if tmp != env_path and tmp not in env_path.parents:   # tests point it at a temp dir
            dirs.append(env_path)
    return dirs


def build_fake_install(local_app_data: Path, *, channel: str = "Stable",
                       app_version: str = "1.0.9274", module_n: int = 1,
                       size: int = 1_000_000, seed: int = 1234,
                       copies: dict[str, int] | None = None) -> FakeInstall:
    """Create ``<local_app_data>/<Discord|DiscordPTB|DiscordCanary>/app-<ver>/modules/...``."""
    local_app_data = Path(local_app_data)
    if local_app_data.resolve() in _protected_dirs():
        raise RuntimeError("refusing to build a fake install in the real %LocalAppData%")
    root = local_app_data / CHANNEL_DIR[channel]
    app_dir = root / f"app-{app_version}"
    module_dir = app_dir / "modules" / f"discord_voice-{module_n}" / "discord_voice"
    module_dir.mkdir(parents=True, exist_ok=True)
    data, offsets = make_module_bytes(size, seed, copies)
    node = module_dir / "discord_voice.node"
    node.write_bytes(data)
    (module_dir / "index.js").write_text(FAKE_INDEX_JS, encoding="utf-8", newline="\n")
    (root / "Update.exe").write_bytes(b"MZ")  # decoration only
    return FakeInstall(local_app_data, root, app_dir, module_dir, node, channel, app_version,
                       offsets, default_signature_dicts())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out", type=Path, help="directory to use as a fake %%LocalAppData%%")
    ap.add_argument("--channel", default="Stable", choices=list(CHANNEL_DIR))
    ap.add_argument("--version", default="1.0.9274")
    ap.add_argument("--size", type=int, default=2_000_000)
    ap.add_argument("--seed", type=int, default=1234)
    args = ap.parse_args(argv)
    fake = build_fake_install(args.out, channel=args.channel, app_version=args.version,
                              size=args.size, seed=args.seed)
    sig_dir = args.out / "signatures"
    write_signature_files(sig_dir)
    print(json.dumps({"local_app_data": str(fake.local_app_data), "voice_node": str(fake.voice_node),
                      "offsets": fake.offsets, "signatures_dir": str(sig_dir)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
