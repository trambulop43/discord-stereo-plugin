"""Generate src/stereopatch/signatures/{stereo,highpass}-*.json from the known-good sites in the
target build (1.0.9274 / discord_voice.node SHA-256 2051E349...).

usage: python -I tools/recon_a/build_sigs.py <discord_voice.node.orig> [--write] [--out DIR]
Without --write it only reports token counts, uniqueness and the byte diff.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sigbuild import Region, find_matches, make_patch, tokenize  # noqa: E402
from pelib import PE  # noqa: E402

SHA = "2051E34987BD16A1C937A0F100EB4E4FD81BC13721B94894C3B5714EFCDD95B7"
BUILD = "1.0.9274"

SPECS = [
    {
        "id": "stereo-opus-encoder-channels",
        "feature": "stereo",
        "description": "Opus send-side: force AudioEncoderOpusImpl num_channels=2 regardless of the "
                       "SDP 'stereo' fmtp (also makes the encoder application kAudio instead of kVoip).",
        "region": Region(0x659136, 0x65916F + 2 - 0x659136, frame=True, struct=False),
        # (rva, new byte) edits
        "edits": {0x659137: "02", 0x65916C: "B5", 0x65916D: "01", 0x65916E: "90"},
        "notes": "@STEREO_SDP@",
    },
    {
        "id": "stereo-apm-multichannel-capture",
        "feature": "stereo",
        "description": "AudioEngine constructor: default AudioProcessing::Config.pipeline."
                       "multi_channel_capture false -> true so the APM keeps both capture channels "
                       "when the (custom) echo controller is active.",
        "region": Region(0xF12FC, 0xF1442 - 0xF12FC, frame=True, struct=False),
        "edits": {0xF130E: "01"},
        "notes": "@STEREO_APM@",
    },
    {
        "id": "stereo-voice-channel-cap",
        "feature": "stereo",
        "description": "EngineAudioTransport capture-format negotiation: ignore the JS-settable "
                       "setVoiceChannelCountCap() clamp so capture channels = max sender channels "
                       "(encoder) bounded only by the input device.",
        "region": Region(0x147E98, 0x147EC8 - 0x147E98, frame=True, struct=False),
        "edits": {0x147EA2: "31", 0x147EA3: "C9", 0x147EA4: "90", 0x147EA5: "90",
                  0x147EA6: "90", 0x147EA7: "90"},
        "notes": "@STEREO_CAP@",
    },
    {
        "id": "highpass-opus-voip-hp-cutoff",
        "feature": "highpass",
        "description": "opus_encode_native: skip the VOIP-only 60-100 Hz hp_cutoff() biquad; "
                       "always take the 3 Hz dc_reject() branch (what OPUS_APPLICATION_AUDIO uses).",
        "region": Region(0xA7651F, 0xA76550 - 0xA7651F, frame=True, struct=False),
        "edits": {0xA76522: "FF", 0xA76523: "07"},
        "notes": "@HP_OPUS@",
    },
    {
        "id": "highpass-apm-initialize-hpf",
        "feature": "highpass",
        "description": "AudioProcessingImpl::InitializeHighPassFilter: return immediately so the "
                       "APM capture high-pass filter submodule is never created (covers "
                       "high_pass_filter.enabled, echo_canceller.enforce_high_pass_filtering and "
                       "the 'noise suppressor requires HPF' rule).",
        "region": Region(0x463BC0, 0x463C05 - 0x463BC0, frame=True, struct=True),
        "edits": {0x463BC0: "C3"},
        "notes": "@HP_APM@",
    },
]


def main(argv: list[str]) -> int:
    node = Path(argv[1])
    write = "--write" in argv
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else \
        Path(__file__).resolve().parents[2] / "src" / "stereopatch" / "signatures"
    notes_dir = Path(__file__).resolve().parent / "notes"
    pe = PE(node)
    got = hashlib.sha256(pe.data).hexdigest().upper()
    if got != SHA:
        print(f"WARNING: sha256 {got} != expected {SHA}")
    rc = 0
    for s in SPECS:
        reg: Region = s["region"]
        toks = tokenize(pe, reg)
        edits = {rva - reg.rva: v for rva, v in s["edits"].items()}
        for k in edits:
            assert 0 <= k < len(toks), (s["id"], k)
            assert toks[k] != "??", f"{s['id']}: patch byte {k} is wildcarded"
        patch = make_patch(toks, edits)
        hits = find_matches(pe.data, toks)
        want_off = pe.rva2off(reg.rva)
        ok = hits == [want_off]
        print(f"{s['id']}: {len(toks)} bytes, {sum(t == '??' for t in toks)} wild, matches={len(hits)} "
              f"{'OK' if ok else 'FAIL'} @ file {want_off:#x} (rva {reg.rva:#x})")
        print("  pattern:", " ".join(toks))
        print("  patch  :", " ".join(patch))
        if not ok:
            rc = 1
        note_file = notes_dir / (s["id"] + ".txt")
        notes = note_file.read_text(encoding="utf-8").strip() if note_file.exists() else s["notes"]
        sig = {
            "id": s["id"],
            "description": s["description"],
            "feature": s["feature"],
            "builds": [BUILD],
            "module_sha256": [SHA],
            "status": "unverified",
            "pattern": " ".join(toks),
            "patch": " ".join(patch),
            "expect_matches": 1,
            "notes": notes,
        }
        if write and ok:
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{s['id']}.json").write_text(json.dumps(sig, indent=2) + "\n", encoding="utf-8")
            print("  wrote", out / f"{s['id']}.json")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
