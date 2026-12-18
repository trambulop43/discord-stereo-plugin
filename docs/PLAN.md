# Discord Stereo Patcher: Project Plan (v2)

Installer that patches Discord's native voice module (`discord_voice.node`) to enable
stereo, a higher bitrate and unfiltered audio. Distributed as a mass-installable package
that only activates with a developer-issued license key.

Scope: Windows, Discord Stable first (target build `app-1.0.9274`, module `discord_voice-1`,
SHA-256 `2051E34987BD16A1C937A0F100EB4E4FD81BC13721B94894C3B5714EFCDD95B7`).

## How it works
- `discord_voice.node` (x64 PE, ~22 MB, stripped) bundles WebRTC + Opus. Stereo, bitrate cap,
  high-pass filter and gain are hardcoded.
- We find those spots with wildcard byte signatures and patch them in place.
- Discord replaces the module on every update, so the patch must be re-applied.

## Phases
1. **Scope**: Windows + Stable. Personal use first, then licensed distribution.
2. **Recon**: capstone-based disassembly from string anchors (`enforce_high_pass_filtering`,
   `high_pass_filter: { enabled`, `WebrtcAdmHelper::ConfigureStereoInput`, `opus_encoder.c`).
   No Ghidra needed. Independent work; no reliance on any other project's patched binary.
3. **Patcher core**: wildcard signatures, each must match exactly once, hash before/after,
   dry-run, backup + one-click restore.
4. **Installer**: discover installs, close Discord (with consent), patch, report.
5. **Testing**: alt account, two clients. Left-only tone, sub-100 Hz sweep, WebRTC stats.
   Signatures stay `unverified` until a human confirms by ear.
6. **Staying working**: re-patch task after Discord updates; doc for updating signatures.
7. **Licensing + distribution** (new, see below).
8. **GUI** (new): sleek dark desktop front end over the same core.

## Phase 7: Licensing and mass install
Goal: package can be mass-installed, but patching only activates with a developer-issued key.

- **Token**: `base64url(payload_json) + "." + base64url(ed25519_signature)`.
  Payload: `{v, id, sub, mid, exp, feat}`; `mid` is a machine id or `"*"` for a site/bulk key,
  `exp` is a unix time or `0` for none, `feat` is a feature list.
- **Client** (public repo): embeds only the Ed25519 **public** key and verifies offline.
  No key, bad signature, wrong machine or expired means the CLI/GUI refuse to patch
  (`scan`, `status` and `restore` always work; users can always undo).
- **Developer side** (NOT in git, `dev-private/`, gitignored): the keygen and the Ed25519
  **private** key. Modes: issue for a machine id ("permission" flow: user sends their machine
  id, dev returns a key) and issue a bulk key (`mid="*"`, "secret key" flow).
- **VPS**: the keygen can run on a VPS the developers control. Deploy only after the owner
  names the host. Nothing in the repo contains VPS addresses or credentials.
- **Mass install**: `StereoPatch.exe install --silent --key <token>` copies itself to
  `%LocalAppData%\StereoPatch`, stores the key, registers a logon scheduled task that re-patches
  after Discord updates. Uninstall reverses it and restores the original module.
- **Honest limit**: a local check can be bypassed by someone who edits the client. This is a
  deterrent, not DRM. Optional hardening later: serve the signature JSON from the VPS only to
  activated machines.

## Risks
- Modifying the Discord client violates Discord's ToS. Account risk is real; test on an alt.
- Signatures break on every Discord rebuild; ongoing maintenance.
- A mass-installed tool that patches another app must be transparent: clear consent prompts,
  a restore path, no hidden persistence beyond the documented scheduled task.

## Agent / branch map (round 1)
| Branch | Owner | Deliverable |
|---|---|---|
| `agent/core` | core | discovery, engine, backup/restore, process handling, CLI, tests |
| `agent/recon-stereo-hpf` | recon A | signatures for stereo + high-pass filter, `docs/RECON_stereo_hpf.md` |
| `agent/recon-bitrate-gain` | recon B | signatures for bitrate cap + gain/filters, `docs/RECON_bitrate_gain.md` |
| `agent/licensing` | licensing | client verifier + machine id + token store; private keygen in `dev-private/` |
| `agent/gui` | gui | sleek dark GUI (`customtkinter`) |
| `agent/packaging` | packaging | PyInstaller build, silent install/uninstall, scheduled task |

Round 2: merge, resolve conflicts, integration tests, fix.
