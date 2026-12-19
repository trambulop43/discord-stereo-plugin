# discord-stereo-plugin

Patches Discord's voice module (`discord_voice.node`, plus one line of its `index.js`) for **stereo**,
an **unfiltered mic signal** (no high-pass, no automatic gain) and, optionally, a **higher bitrate**.
Windows, Discord Stable (signatures match builds `app-1.0.9274` and `app-1.0.9275`).

> **Read this first**
> - Modifying the Discord client violates Discord's Terms of Service. Account risk is real. Try it on an alt account.
> - The patches were found by static analysis of the binary. **Nobody has confirmed yet that they change what you hear.** Every patch is marked `unverified` until it has been checked with two clients. See [Testing](#testing-it-yourself).
> - Patching needs a **license key** from the developer. Turning the patch off never does.

## Download

Download the zip from the **[Releases page](https://github.com/trambulop43/discord-stereo-plugin/releases)** (early test builds are marked pre-release). Unzip it anywhere. It contains:

| File | What it is |
|---|---|
| `StereoPatchGUI.exe` | Desktop window (glass-style interface). Double-click to open; it does the same things as the CLI. |
| `StereoPatch.exe` | Command-line tool. Everything works from this one file. |
| `SHA256SUMS.txt` | Checksums of the two exes. Check yours with `Get-FileHash .\StereoPatch.exe`. |
| `TESTER_GUIDE.md` | Step-by-step guide for testing it with a second person. |

No installer is needed. Put the folder anywhere. Double-click `StereoPatchGUI.exe` for the window, or run `StereoPatch.exe` from a terminal.

![Patch page](docs/screenshots/patch_active_on.jpg)

The window has an on/off switch for the patch, per-feature toggles, an *Advanced* group for the opt-in patches, and a License page that shows your machine ID. Restore and the off switch work without a key. More screenshots are in [docs/screenshots](docs/screenshots). `StereoPatch.exe gui --demo` opens the window with fake data and changes nothing.

**Windows may warn you.** The exe is not code-signed, so SmartScreen can say "Windows protected your PC"
(choose *More info, then Run anyway*). Antivirus tools sometimes flag programs that edit another app's files.
Compare the SHA-256 of the zip with the one in the release notes before you run anything, or build it yourself
([below](#build-from-source)).

## Quick start

```powershell
# 1. Get a license key. Send the printed ID to the developer; you get a key back.
.\StereoPatch.exe license machine-id
.\StereoPatch.exe license install <YOUR-KEY>

# 2. See what is installed and what would change. Nothing is written.
.\StereoPatch.exe scan
.\StereoPatch.exe patch --dry-run

# 3. Patch. --yes lets it close Discord if it is running.
.\StereoPatch.exe patch --yes

# 4. Start Discord again.

# Turn it back off whenever you like (needs no license):
.\StereoPatch.exe restore --yes
```

Before the first write the tool saves the original module (`discord_voice.node.stereopatch.bak`) and a
checksum manifest next to it; `index.js` gets the same treatment (`index.js.stereopatch.bak`,
`stereopatch.js.json`). `restore` puts those exact files back and keeps the patch off, so the automatic
re-patch task (below) will not turn it on again. Run `patch` again to turn it back on.

## What gets patched

| Feature | Patches | In a plain `patch`? |
|---|---|---|
| `stereo` | encoder channels, capture channel cap, multi-channel capture | yes |
| `highpass` | Opus VOIP high-pass, WebRTC capture high-pass | yes |
| `gain` | automatic gain control (3 sites) | yes |
| `gain` | noise suppression (2 sites) | no, opt-in |
| `bitrate` | forces the encoder to at least 384 kbps; lifts the libopus ceiling | no, opt-in |

The bitrate patch does not lift a cap, because Discord's 64/96/128/384 kbps limit comes from its own
JavaScript. It makes your encoder run at no less than 384 kbps, so you upload about 384 kbps all the time.
That is why it is off by default.

### The `index.js` hook
Next to the native module sits Discord's small `index.js`, which forwards every voice connection's
`setTransportOptions(options)` to the native code. The tool replaces that one property with the same call
fed through a tiny function (between `/*stereopatch:begin v1*/` and `/*stereopatch:end*/`, on a single line,
so removing it gives back the original text byte for byte):

| Id | Feature | Does | In a plain `patch`? |
|---|---|---|---|
| `js-stereo-channels` | `stereo` | asks for a 2-channel `audioEncoder` | yes |
| `js-bitrate-target` | `bitrate` | raises `encodingVoiceBitRate` to at least 256 kbps, never lowers it | no, opt-in |

The hook only touches plain option objects, passes anything else through unchanged, and falls back to the
original options if anything throws. It does no network access. Discord often already sends two channels,
so `js-stereo-channels` may change nothing; the native `stereo-*` patches are what make the encoder
produce stereo. To see what is really going on:

```powershell
.\StereoPatch.exe trace on      # then restart Discord and join a voice channel
.\StereoPatch.exe trace show    # "channels 1 -> 2" = the hook changed it, a bare "2" = Discord sent 2
.\StereoPatch.exe trace off
```

Tracing writes only key names and the encoder fields (no tokens, addresses or other values) to
`%APPDATA%\StereoPatch\transport-trace.log`, and only while `trace.on` exists next to it (the log stops
growing at 200 KB). If a Discord update changes `index.js` so the anchor no longer matches, `patch` reports
`partial` for that item and the native patch still applies.

```powershell
.\StereoPatch.exe patch --features bitrate               # every signature of a feature, opt-in ones included
.\StereoPatch.exe patch --only stereo-voice-channel-cap  # exact signatures; use it to bisect a bad one
.\StereoPatch.exe status                                 # state, backup, per-signature result
```

Flags: `--json`, `--silent` and `--yes` work on every command. `--channel Stable|PTB|Canary` limits a
command to one Discord channel.

### After a Discord update
Discord replaces the voice module on every update, which removes the patch, and `status` then shows
`update_needed`. If the new module still matches the signatures, running `patch` (or the logon task
below) applies the patch again. If Discord changed the code, the patterns no longer match and patching
stops with exit code 4 instead of guessing. The signatures in `src/stereopatch/signatures/` then have
to be re-derived: see [docs/RECON_stereo_hpf.md](docs/RECON_stereo_hpf.md) and
[docs/RECON_bitrate_gain.md](docs/RECON_bitrate_gain.md).

### Exit codes
`0` ok · `1` error · `2` no Discord install found · `3` license missing or invalid ·
`4` signature problem (no match or ambiguous; nothing written) · `5` Discord is running and was not closed.

## Install for a user or a whole fleet

```powershell
.\StereoPatch.exe install --silent --key <KEY>      # per user, no admin rights
.\StereoPatch.exe uninstall --silent                # restores the original module first
```

`install` copies the program to `%LocalAppData%\StereoPatch`, stores the key, and registers one scheduled
task (`StereoPatchRepatch`, at logon) that re-applies the patch after Discord updates. It does not patch or
start Discord by itself. `--no-task` installs without the scheduled task. The exact list of changes is in
[packaging/README.md](packaging/README.md), and a deployment example for admins is in
[packaging/deploy-example.ps1](packaging/deploy-example.ps1).

## Licensing

A key is a signed token. The program checks the signature offline against a public key built into it. A key
is either tied to one machine (you send your machine ID, as in Quick start) or a bulk key for a group.
`scan`, `status`, `restore` and `license` always work without a key.

This is a deterrent, not copy protection: someone who edits the program can skip the check. The tool that
issues keys and the private signing key are **not in this repository**.

## Testing it yourself

1. Use an alt account and a second device or account on the other end.
2. In Discord, turn off noise suppression, echo cancellation and automatic gain control, or you will be measuring those.
3. **Stereo:** play a left-only tone through a virtual cable as your mic. The listener should hear it only on the left.
4. **High-pass:** play a sweep below 100 Hz. The low end should come through.
5. Not sure what Discord is sending the voice engine? `trace on`, restart Discord, join a call, `trace show` (see [The `index.js` hook](#the-indexjs-hook)).
6. If something is off, bisect with `--only`, and use `restore` to go back.

Open questions (what Discord's JavaScript passes down, the receiving client, the capture path) are in the
recon notes in `docs/`.

## Build from source

Needs Windows and Python 3.10 or newer.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest                # tests use temp folders and never touch your Discord
.\packaging\build.ps1                           # writes dist\StereoPatch.exe, StereoPatchGUI.exe, SHA256SUMS.txt
```

`dist/` and `build/` are git-ignored. Publish the exes as **release assets**, not as files in the repository.

## Project layout

| Path | Contents |
|---|---|
| `src/stereopatch/` | the tool: discovery, patch engine, license check, CLI, installer |
| `src/stereopatch/signatures/` | one JSON file per patch (pattern, patched bytes, evidence, status) |
| `packaging/` | PyInstaller spec, build script, install notes |
| `tools/recon_a/`, `tools/recon_b/` | the analysis scripts that located the patches |
| `docs/` | [plan](docs/PLAN.md), [interface contracts](docs/CONTRACTS.md), recon notes |

Contributing and branch rules: [CONTRIBUTING.md](CONTRIBUTING.md).
