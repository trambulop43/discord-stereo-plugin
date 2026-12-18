# Recon A: stereo + high-pass filter (Discord 1.0.9274, `discord_voice.node`)

Static analysis only. Nothing in this document was executed against a running Discord. Every
signature is `status: "unverified"` until a human confirms it by ear / measurement (plan phase 5).

* Target: `discord_voice.node`, x64 PE, 22,170,040 bytes, SHA-256
  `2051E34987BD16A1C937A0F100EB4E4FD81BC13721B94894C3B5714EFCDD95B7`, ImageBase `0x180000000`.
* Address conventions: **RVA** = virtual address minus ImageBase; in `.text`
  `file offset = RVA - 0xC00`; in `.rdata` `file offset = RVA - 0x1400`.
* Signatures: `src/stereopatch/signatures/{stereo,highpass}-*.json` (5 files).
* All five patterns match **exactly once** in the target (`tools/recon_a/build_sigs.py` and
  `tests/test_signatures_recon_a.py` with `STEREOPATCH_TEST_NODE` set: 19 passed). Patched regions
  of the five signatures are mutually disjoint (checked in the test). They do not touch the
  bitrate/clamp code inside `SdpToConfig` (RVA 0x65954f-0x659672); the only integration risk with
  recon B is if one of their *patterns* spans my edited bytes (0x659137, 0x65916c-0x65916e).

## 1. Result table

| id | feature | what it changes | match RVA / file | edit (file offset: before -> after) | confidence |
|---|---|---|---|---|---|
| `stereo-opus-encoder-channels` | stereo | Opus send encoder always has `num_channels = 2` (application kAudio) | 0x659136 / 0x658536 | 0x658537: `01`->`02`; 0x65856c: `0f 94 c5`->`b5 01 90` | HIGH (site) / MED (effect) |
| `stereo-voice-channel-cap` | stereo | ignore `setVoiceChannelCountCap()` clamp in capture-format negotiation | 0x147e98 / 0x147298 | 0x1472a2: `8b 8f d0 fc 00 00`->`31 c9 90 90 90 90` | HIGH (logic) / UNKNOWN (client value) |
| `stereo-apm-multichannel-capture` | stereo | `AudioProcessing::Config.pipeline.multi_channel_capture` default false -> true | 0xf12fc / 0xf06fc | 0xf070e: `00`->`01` | HIGH (field) / MED (effect) |
| `highpass-opus-voip-hp-cutoff` | highpass | Opus: never take the VOIP 60-100 Hz `hp_cutoff` branch (use 3 Hz `dc_reject`) | 0xa7651f / 0xa7591f | 0xa75922: `00 08`->`ff 07` | HIGH (structure) / MED (impact) |
| `highpass-apm-initialize-hpf` | highpass | WebRTC APM never constructs its capture `HighPassFilter` | 0x463bc0 / 0x462fc0 | 0x462fc0: `41`->`c3` (ret) | HIGH (function) / MED (side effects) |

"Confidence" separates *"is this really that code"* from *"will it produce the audible result
on a real client"* because nothing could be run.

## 2. Method

Tooling is committed in `tools/recon_a/` (run everything that reads the binary with `python -I`):

* `pelib.py`: PE parser (sections, RVA/offset, `.pdata` function table), rel32 xref scanner.
* `xrefs.py`, `fstrings.py`: string -> code xrefs; strings referenced by a function.
* `disrange.py`: capstone disassembly of an RVA range with string/section annotations.
* `callers.py`: direct `call`/`jmp` callers of a function; `rtti.py`: MSVC RTTI -> vtable resolver.
* `sigbuild.py` / `build_sigs.py`: build wildcard patterns from a known-good site (RIP-relative
  displacements, branch targets and stack/struct displacements become `??`, opcodes and
  immediates stay literal), check uniqueness over the whole file, write the JSON.
* `apply_to_copy.py`: applies the signatures to a copy in `recon_work/` and prints before/after
  disassembly for review. Reproduce with
  `python -I tools/recon_a/apply_to_copy.py recon_work/discord_voice.node.orig`.

Process:

1. Anchors -> code. `enforce_high_pass_filtering` / `high_pass_filter: { enabled` lead to
   `AudioProcessing::Config::ToString` (RVA 0x6641e0), which gives the Config field layout
   (`+0x00` max internal rate, `+0x04` multi_channel_render, `+0x05` multi_channel_capture,
   `+0x2c` high_pass_filter.enabled, `+0x2e` echo_canceller.enabled, `+0x30`
   enforce_high_pass_filtering). `ToString`'s callers include the APM constructor (0x461680,
   killswitch strings) and `ApplyConfig` (0x4644f0, string `AudioProcessing::ApplyConfig: `).
2. From `ApplyConfig` to the HPF: `InitializeHighPassFilter` (0x463bc0) is called with `edx=0`
   right after the config copy; it builds the `HighPassFilter` through 0x664f20, which selects
   one of three coefficient tables (RVA 0xe1df88 16 kHz, 0xe1dfc4 32 kHz, 0xe1e000 48 kHz;
   3 cascaded biquads each).
3. `opus_encoder.c` -> `opus_encode_native` (0xa76110). The VOIP branch is recognisable by the
   Opus constants `silk_lin2log(60)` (`mov ecx,0x3c`), smoothing coef `0x3d7` and the
   `hp_cutoff` constant `0x9a7`; the other branch is `dc_reject` with coef 18.9/Fs (= 6.3 x 3 Hz,
   the newer Opus formulation).
4. Stereo: the fmtp strings (`stereo`, `ptime`, `useinbandfec`, ...) lead to `SdpToConfig`
   (0x658f70). `WebrtcAdmHelper::{Configure,Preset}Stereo{Input,Output}` (RTTI names only; the
   lambda bodies are at 0xee6e0-0xee8f0) turned out to be near no-ops (section 5). The real
   mono forcing points were found through the exported JS-facing names
   `setVoiceChannelCountCap` / `setVoiceSampleRateCap`, and through the AudioEngine constructor
   (0xf1120, `Creating audio engine:`), which builds the APM.

## 3. How a mono signal is produced (stock) and what each patch does

```
 input device (Rust win_audio_device: native mix format first, then "stereo / mono s16 variations")
   -> EngineAudioTransport capture format (0x147d70):
        channels = min( max(1, every registered sender's channel count = encoder channels),
                        voice channel cap if != 0,                 <- stereo-voice-channel-cap
                        input device channels )
   -> AudioProcessing (WebRTC APM, built in the AudioEngine ctor):
        num_proc_channels = 1 if echo controller on and !multi_channel_capture   <- stereo-apm-multichannel-capture
        HighPassFilter if HPF/AEC-enforced/NS enabled                             <- highpass-apm-initialize-hpf
   -> Opus encoder (SdpToConfig):  num_channels = 1 unless fmtp stereo=1   <- stereo-opus-encoder-channels
        application kVoip (mono) / kAudio (stereo)
        opus_encode_native: VOIP -> hp_cutoff 60-100 Hz, else dc_reject 3 Hz  <- highpass-opus-voip-hp-cutoff
```

Stereo needs all three `stereo-*` signatures (and a 2-channel input device). They can be
bisected independently, see section 6.

## 4. Per-signature evidence and before/after

Disassembly is from `apply_to_copy.py` (`=>` marks instructions whose bytes change).

### 4.1 `stereo-opus-encoder-channels` (SdpToConfig, RVA 0x658f70)

Evidence: the function loads `"opus"`, `"stereo"`, `"ptime"`, `"useinbandfec"`, `"usedtx"`,
`"maxplaybackrate"`, `"maxaveragebitrate"`, `"minptime"`, `"maxptime"` and
`audio_encoder_opus.cc`; the on-stack `AudioEncoderOpusConfig` at `rsp+0xa8` has
`frame_size_ms=20`, `sample_rate_hz=48000`, `num_channels` (size_t) at `rsp+0xb0` (= `ebp`) and
`application` at `rsp+0xb8` = `(ebp != 1)` (kVoip=0 for mono, kAudio=1 otherwise, the upstream
rule). Default bitrate is multiplied by `ebp`.

```
before                                         after
=> 00659136  bd 01 00 00 00  mov ebp, 1        => 00659136  bd 02 00 00 00  mov ebp, 2
   0065913b  80 bc 24 80 01 00 00 01  cmp byte [rsp+0x180], 1   ; "stereo" fmtp present?
   00659143  75 6b           jne 0x6591b0
   ...                                           ...
   00659166  31 ed           xor ebp, ebp
   00659168  80 3b 31        cmp byte [rbx], '1'
=> 0065916b  40 0f 94 c5     sete bpl          => 0065916b  40 b5 01  mov bpl, 1
                                               => 0065916e  90        nop
   0065916f  ff c5           inc ebp              0065916f  ff c5     inc ebp
```

Side effects: default (no `maxaveragebitrate`) bitrate doubles because it is per channel. The
receiving side is unchanged (`AudioDecoderOpus` config at 0x45e920 takes the channel count from
the negotiated format).

### 4.2 `stereo-voice-channel-cap` (capture format function, RVA 0x147d70)

Evidence: `Discord::SetVoiceChannelCountCap(uint32_t)` (exported name `setVoiceChannelCountCap`)
calls `EngineAudioTransport::SetVoiceChannelCountCap` (0x149ee0), whose only effect is
`mov [this+0xfcd0], esi`; the constructor (0x145740) zero-initialises it. The reader at 0x147ea2
is the only other access: for the voice stream kind it clamps the capture channel count to the
cap when the cap is non-zero.

```
before                                              after
   00147ea0  75 18        jne 0x147eba                 00147ea0  75 18   jne 0x147eba
=> 00147ea2  8b 8f d0 fc 00 00  mov ecx,[rdi+0xfcd0] => 00147ea2  31 c9   xor ecx, ecx
                                                      => 00147ea4  90 x4   nop
   00147ea8  41 b9 e8 01 00 00  mov r9d, 0x1e8           00147ea8  41 b9 e8 01 00 00  mov r9d, 0x1e8
   00147eae  48 85 c9  test rcx, rcx                     00147eae  48 85 c9  test rcx, rcx
   00147eb1  74 07     je 0x147eba   ; skip clamp        00147eb1  74 07     je 0x147eba
```

It is a no-op if the client never calls `setVoiceChannelCountCap` (default 0 = uncapped). We
cannot tell from the binary which value the Discord JS passes.

### 4.3 `stereo-apm-multichannel-capture` (AudioEngine ctor, RVA 0xf1120)

Evidence: the constructor memsets a 0x598-byte `AudioProcessingBuilder` at `rsp+0x90` and
default-constructs `AudioProcessing::Config` at `rsp+0x98`: `[rsp+0x98] = 0x7d00`
(maximum_internal_processing_rate), `[rsp+0x9d] = 0` (**multi_channel_capture**, Config+5),
`[rsp+0xc5] = 1` (high_pass_filter.apply_in_full_band), word `[rsp+0xc7] = 0x100`
(echo_canceller.enforce_high_pass_filtering = 1). Afterwards the engine does
`GetConfig -> set echo_canceller.enabled / noise_suppression / gain_controller from user settings
-> ApplyConfig` three times, never touching `pipeline`.
`AudioProcessingImpl::num_proc_channels` (0x4649b0) is
`multi = config_.pipeline.multi_channel_capture && constants_.multi_channel_capture_support; if (echo_controller_enabled && !multi) return 1; return num_output_channels();`.

```
before                                               after
   000f12fc  c7 84 24 98 00 00 00 00 7d 00 00  mov dword [rsp+0x98], 0x7d00
=> 000f1307  c6 84 24 9d 00 00 00 00  mov byte [rsp+0x9d], 0   =>  ... 01   mov byte [rsp+0x9d], 1
```

The same default-Config sequence is inlined in two other APM builders (RVA 0xf0c40, 0xeff20); the
pattern is anchored by the AudioEngine-only tail `mov r8d, 0x1a08` so only 0xf1120 is patched.
`constants_.multi_channel_capture_support` depends on the field trial
`WebRTC-ApmExperimentalMultiChannelCaptureKillSwitch` (read in the APM ctor 0x461680); if Discord
sets that killswitch the flag has no effect.

### 4.4 `highpass-opus-voip-hp-cutoff` (opus_encode_native, RVA 0xa76110)

```
before                                                    after
=> 00a7651f  81 7f 70 00 08 00 00  cmp dword [rdi+0x70], 0x800   => ... ff 07 00 00  cmp dword [rdi+0x70], 0x7ff
   00a76526  44 8b 87 94 00 00 00  mov r8d,[rdi+0x94]  (Fs)
   ...
   00a76539  0f 85 a1 01 00 00  jne 0xa766e0   ; != VOIP -> dc_reject (3 Hz)   now always taken
   00a76540  69 c0 a7 09 00 00  imul eax, eax, 0x9a7   ; hp_cutoff() 1.5*pi/1000 in Q19
```

`[rdi+0x70]` is `st->application` (consistent with the `st->mode` compare against
`0x3ea = MODE_CELT_ONLY` at `[rdi+0x3798]` and the `variable_HP_smth2_Q15` at `[rdi+0x3780]`).
Only matters while the encoder runs as OPUS_APPLICATION_VOIP, i.e. mono; with
`stereo-opus-encoder-channels` the application is already AUDIO. It does not touch SILK's own
in-codec high-pass (SILK/hybrid mode only).

### 4.5 `highpass-apm-initialize-hpf` (InitializeHighPassFilter, RVA 0x463bc0)

```
before                              after
=> 00463bc0  41 56  push r14       => 00463bc0  c3     ret      (rest is dead code)
   00463bc2  56      push rsi
   ...
   00463bce  80 b9 a6 01 00 00 01  cmp byte [rcx+0x1a6], 1   ; echo_canceller.enabled
   ...                              ; HPF needed = HPF cfg || mobile AEC || NS enabled || (AEC && enforce_hpf)
   00463c05  a8 01  test al, 1      ; je 0x463cd5 -> free filter, else new HighPassFilter(rate, channels)
```

Both consumers of the filter pointer `[apm+0x758]` (0x465622 and 0x46599c, which calls
`HighPassFilter::Process`, 0x665060) null-check it, so a never-created filter is skipped. This
single early return also removes the filter that stock Discord gets implicitly from
`echo_canceller.enforce_high_pass_filtering = 1` and from noise suppression being enabled.

## 5. Candidates examined but NOT delivered

* **`WebrtcAdmHelper::ConfigureStereoInput / PresetStereoInput / ConfigureStereoOutput`**
  (lambda bodies 0xee850 / 0xee800 / 0xee760): they call ADM vtable slots `StereoRecordingIsAvailable`
  (+0x1a8), `SetStereoRecording` (+0x1b0), `StereoPlayoutIsAvailable` (+0x190),
  `SetStereoPlayout` (+0x198). In the two ADM classes in this build those slots are stubs
  (`audio_state_device_module.cpp`: "SetStereoRecording not implemented for audio state";
  `rust_adm.cpp` vtable 0xd9a4f0: `xor eax,eax; ret` / `mov al,1; ret` / "Not implemented"). They
  look like no-ops here, so no signature. The actual capture format is chosen inside the Rust
  `win_audio_device` code (strings: `trying stereo / mono s16 variations`).
* **AEC3 echo-reference high-pass** (`WebRTC-Aec3HighPassFilterEchoReference`, function 0x496c10,
  second `HighPassFilter` user at 0x49a4b0 with rate 16 kHz): filters only the render reference
  used for echo estimation, not the transmitted signal.
* **A 60 Hz-class biquad** with 48 kHz coefficients `{0.994462,-1.988924,0.994462,-1.988893,0.988954}`
  at RVA 0xe67298, used by the function at 0xa87760 (caller 0x841090). Purpose unknown (analysis
  path?); not shown to be in the transmit path, so not patched.
* **Direct coefficient edit** of the three HPF tables (0xe1df88 / 0xe1dfc4 / 0xe1e000) to an
  identity biquad would also work but is a 180-byte data rewrite; the early return is smaller.
* **Opus `stereo=0` fmtp / decoder side** (`AudioDecoderOpus` 0x45e920, field trial
  `WebRTC-Audio-OpusDecodeStereoByDefault`): receive side is the listener's client; not touched.

## 6. What a human should test (alt account, two clients, backup first)

Use the original-module backup the engine creates; every test is reversible with `restore`.
For all tests disable Discord's own processing first (Echo cancellation, Noise suppression /
Krisp, Automatic gain control) or you are measuring those instead of the patches.

1. **Stereo (left-only tone).** Feed a stereo input device (a virtual cable such as VB-Cable
   playing a file that has a 1 kHz tone on the **left channel only**, right channel silent).
   Client B, wearing headphones, listens to client A. Stock: tone in both ears or centered.
   Patched: tone in the left ear only. If it stays centered, bisect: apply
   `stereo-opus-encoder-channels` alone, then add `stereo-voice-channel-cap`, then
   `stereo-apm-multichannel-capture`, and note which one changes the result. If Discord's debug voice log is enabled, the `captured_audio_processor.cpp` frame log
   ("Audio frame samples: ... channels: N") should read `channels: 2` on client A when the
   capture side is stereo (string present in the binary; whether it is emitted at the default
   log level was not checked).
2. **High-pass (sub-100 Hz sweep).** Play a constant-level log sweep 20 Hz -> 400 Hz at about
   -12 dBFS through the virtual cable, record client B's output (loopback / virtual cable) and
   plot level vs frequency. Stock: roll-off beginning around 100-150 Hz (APM HPF, plus
   Opus VOIP 60-100 Hz when mono). Patched (`highpass-apm-initialize-hpf`, optionally with
   `highpass-opus-voip-hp-cutoff`): flat to roughly 30-40 Hz; the 3 Hz Opus DC filter, the codec
   bitrate and anything in Discord's noise canceller can still shape the extreme low end.
3. Promote a signature to `verified` only after its test passes; record the build and SHA.

## 7. What could NOT be determined

* **Runtime effect of everything above.** No code was executed; the effect on audio is inferred
  from reading disassembly of well-known WebRTC/Opus code.
* Which value the Discord client passes to `setVoiceChannelCountCap` (or whether it calls it),
  and whether it supplies the `stereo` fmtp parameter. Both are in the JS client, not in the node.
* Where Discord's own capture processing (`captured_audio_processor.cpp`; function at 0xfa260 is
  only the stats/logging path) and the Krisp noise canceller (`krisp/noise_canceller.cpp`)
  handle channel counts; a hidden downmix there would defeat stereo. The process function was not
  located.
* The channel choice made by the Rust `win_audio_device` capture code (stripped Rust, no symbols).
* Whether a remote client without the patch decodes/plays stereo (depends on its own build).
* SILK / hybrid in-codec variable high-pass (only relevant at low bitrates), and Opus
  `OPUS_SET_FORCE_CHANNELS` (not found being set; the mono decision is the `num_channels`
  above, not a force-channels CTL).
* Behaviour on other Discord builds: patterns tolerate relocated RIP-relative data, branch
  distances and stack frame offsets, but keep struct offsets that carry meaning
  (e.g. `0xfcd0`, `0x1a6`, `0x70`), so a rebuild that moves those will (safely) fail to match
  and need a re-derive, see `tools/recon_a/build_sigs.py`.
