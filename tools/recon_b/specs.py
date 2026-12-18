"""RECON-B signature specs for discord_voice.node 1.0.9274 (sha256 2051E349...).

All RVAs refer to the ORIGINAL module.  See docs/RECON_bitrate_gain.md for the evidence.
Bitrate floor value: 384000 bps = 0x5DC00 (Discord's own highest boost-tier ceiling).
"""
from recon_b.sigspec import Edit, Spec

FLOOR = 384000
FLOOR_LE = FLOOR.to_bytes(4, "little").hex()          # 00 dc 05 00
FLOOR1_LE = (FLOOR + 1).to_bytes(4, "little").hex()   # 01 dc 05 00

SPECS: list[Spec] = [
    # ------------------------------------------------------------------ bitrate
    Spec(
        id="bitrate-opus-target-floor",
        feature="bitrate",
        description=(
            "AudioEncoderOpusImpl::SetTargetBitrate clamp: raise the lower bound from 6000 to 384000 bps "
            "so the Opus encoder never runs below 384 kbps (the 64 kbps request from the client is lifted)."
        ),
        start=0x65B646, end=0x65B681,
        edits=[
            Edit(0x65B655, "71170000", FLOOR1_LE, "cmp edx, 0x1771 -> 0x5DC01 (value >= floor+1 keeps the value)"),
            Edit(0x65B65A, "70170000", FLOOR_LE, "mov ecx, 0x1770 -> 0x5DC00 (floor)"),
        ],
        notes=(
            "CONFIDENCE: high that this is webrtc AudioEncoderOpusImpl::SetTargetBitrate (clamp [6000, 510000] "
            "then WebRtcOpus_SetBitRate; RVA 0x65b640; callers: allocator update path 0x65b840). Original: "
            "edi = min(max(edx, 6000), 510000). Patched: edi = min(max(edx, 384000), 510000). "
            "Because 510000 is already the native ceiling there is no lower cap to raise; Discord's 64 kbps limit "
            "comes from the per-connection bitrate constraint (max = JS encodingVoiceBitRate, default 64000 in "
            "func 0x156790), so the only native-only way to 'raise' it is to force the encoder floor. "
            "config_.bitrate_bps is updated to the clamped value, so the encode output buffer scales with it. "
            "To use another value N: replace the two imm32 with N+1 and N (little endian), keep N <= 510000. "
            "Mono streams are additionally limited to 300000 by libopus unless bitrate-libopus-ceiling is applied. "
            "UNVERIFIED on a live call: check WebRTC outbound audio bitrate."
        ),
    ),
    Spec(
        id="bitrate-libopus-ceiling",
        feature="bitrate",
        description=(
            "libopus opus_encoder_ctl(OPUS_SET_BITRATE): raise the per-channel ceiling 300000 -> 510000 bps "
            "(only matters for mono streams: 300 kbps cap becomes 510 kbps; stereo already allows 600 kbps)."
        ),
        start=0xA79A4B, end=0xA79A70,
        edits=[Edit(0xA79A62, "e0930400", "30c80700", "imul ecx,[rsi+0x74],0x493e0 -> 0x7c830 (510000)")],
        notes=(
            "CONFIDENCE: high on identity, medium on usefulness. Site is the standard libopus clamp "
            "'else if (value > (opus_int32)300000*st->channels) value = 300000*st->channels' inside "
            "opus_encoder_ctl (RVA 0xa78ff0, reached via WebRtcOpus_SetBitRate wrapper 0x8387d0 with request "
            "4002). [rsi+0x74] is st->channels. Not needed when the encoder is stereo and bitrate <= 600000. "
            "Safe to skip."
        ),
    ),
    # ------------------------------------------------------------------ gain: AGC off
    Spec(
        id="gain-agc-off-setter",
        feature="gain",
        description=(
            "Discord::SetAutomaticGainControl(bool) handler: force WebRTC gain_controller1.enabled and "
            "gain_controller2.enabled to false when the config is applied."
        ),
        start=0xF4129, end=0xF417E,
        edits=[Edit(0xF4177, "807e5400", "38c09090",
                    "cmp byte [rsi+0x54],0 -> cmp al,al; nop; nop  (ZF=1: cmove zeroes gc1.enabled, cmovne skipped so gc2.enabled stays 0)")],
        notes=(
            "CONFIDENCE: high. Chain proven statically: Discord::SetAutomaticGainControl(bool) (0x99290, string "
            "'void __cdecl Discord::SetAutomaticGainControl(bool)') posts a lambda whose Run (0xc0250 / 0xc0150) "
            "calls 0xf4120. 0xf4120 stores the flag at this+0x54, reads AudioProcessing::Config via vtable+0x100, "
            "writes gain_controller1.enabled (cfg+0x44) = agc && !use_agc2 and gain_controller2.enabled (cfg+0x94) "
            "= agc && use_agc2, then ApplyConfig (vtable+0x28). Offsets cross-checked against the config dump "
            "function 0x6641e0 ('gain_controller1: { enabled: ' reads cfg+0x44, 'gain_controller2: { enabled: ' "
            "reads cfg+0x94). Patched: both stay 0 regardless of the UI toggle. Companions: gain-agc-off-config "
            "and gain-agc-off-init must also be applied or AGC can still be switched on by those paths."
        ),
    ),
    Spec(
        id="gain-agc-off-config",
        feature="gain",
        description=(
            "Discord::SetAutomaticGainControlConfig(GainControllerConfig) handler: force gain_controller1/2 "
            "enabled to false when the config is applied."
        ),
        start=0xF4229, end=0xF428A,
        edits=[Edit(0xF4283, "807e5400", "38c09090", "same trick as gain-agc-off-setter")],
        notes=(
            "CONFIDENCE: high. Discord::SetAutomaticGainControlConfig (0x98ef0, string 'void __cdecl "
            "Discord::SetAutomaticGainControlConfig(discord::media::GainControllerConfig)') -> lambda Run "
            "0xbffe0/0xbfe90 -> 0xf4220. 0xf4220 copies the 28-byte GainControllerConfig into this+0x54..0x6f and "
            "then runs the identical config-building sequence as 0xf4120 (gc1/gc2 enabled flags at cfg+0x44/0x94)."
        ),
    ),
    Spec(
        id="gain-agc-off-init",
        feature="gain",
        description=(
            "Audio engine initialisation (function 0xf1120): force gain_controller1/2 enabled to false in the "
            "first AudioProcessing config that is applied after the engine starts."
        ),
        start=0xF1B56, end=0xF1B96,
        edits=[Edit(0xF1B8F, "807f5400", "38c09090", "same trick; register is rdi here")],
        notes=(
            "CONFIDENCE: high on structure (same code as 0xf4120 but with rdi = this), medium on necessity: the "
            "JS side normally calls SetAutomaticGainControl right after init, but this closes the window between "
            "engine init and the first call. Function 0xf1120 is the engine/APM setup routine (callers 0xeff20, "
            "0x132240) that applies the stored echo/AGC/NS settings with GetConfig (vtable+0x100) / ApplyConfig "
            "(vtable+0x28)."
        ),
    ),
    # ------------------------------------------------------------------ gain: optional noise suppression off
    Spec(
        id="gain-ns-off-setter",
        feature="gain",
        description=(
            "OPTIONAL. Discord::SetNoiseSuppression(bool) handler: force WebRTC noise_suppression.enabled to false."
        ),
        start=0xF49B9, end=0xF4A05,
        edits=[Edit(0xF49F5, "0fb64672", "31c09090", "movzx eax, byte [rsi+0x72] -> xor eax,eax; nop; nop")],
        notes=(
            "CONFIDENCE: high on identity, OPTIONAL feature (turns the built-in WebRTC noise suppressor off even "
            "if the UI toggle is on; Krisp noise cancellation is a different path and is NOT touched). Chain: "
            "Discord::SetNoiseSuppression(bool) 0x98be0 -> lambda Run 0xbfd50/0xbfc50 -> 0xf49b0. 0xf49b0 stores "
            "this+0x72, then cfg.noise_suppression.enabled (cfg+0x34, rsp+0x60) = this+0x72 and level (cfg+0x38) = 2."
        ),
    ),
    Spec(
        id="gain-ns-off-init",
        feature="gain",
        description=(
            "OPTIONAL. Audio engine initialisation (function 0xf1120): force noise_suppression.enabled to false."
        ),
        start=0xF1C33, end=0xF1C70,
        edits=[Edit(0xF1C5A, "0fb64772", "31c09090", "movzx eax, byte [rdi+0x72] -> xor eax,eax; nop; nop")],
        notes=(
            "CONFIDENCE: high on structure, OPTIONAL. Companion of gain-ns-off-setter (apply both). Same init "
            "routine as gain-agc-off-init."
        ),
    ),
]
