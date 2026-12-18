# Packaging, mass install and uninstall

This folder builds the distributable and documents **everything** the installer does to a machine.
The installer logic lives in `src/stereopatch/selfinstall.py`.

> **Transparency is a requirement.** The installer touches exactly the four things listed under
> [What `install` changes](#what-install-changes). There is no other persistence: no service, no Run key,
> no startup-folder shortcut, no hidden task, no network access. `uninstall` removes all of it.

## Turning the patch off (any time, no license needed)

Restoring the original voice module never needs a license key.

| How | What happens |
|---|---|
| **GUI**: switch the patch **Off** | restores the original `discord_voice.node` and records that you turned it off |
| **CLI**: `StereoPatch.exe restore` | same, from the command line |
| **`StereoPatch.exe uninstall`** (or *Apps & features > StereoPatch*) | restores the original module, then removes the task, registry entry and files |
| **Install with `--no-task`** (alias `--pause-repatch`) | installs the program and key but registers **no** logon task, so nothing is ever re-applied automatically |

The logon task never re-applies the patch behind your back: for every Discord install `repatch` asks
`app.repatch_allowed(install)` and, when that is `False` (you turned the patch off), logs
`skipped: user disabled` and leaves Discord alone. Turn the patch on again in the GUI to resume.
(This relies on core recording the choice in `app.py`; see [Deviations / dependencies](#deviations--dependencies).)

## What `install` changes

`StereoPatch.exe install [--silent] [--key TOKEN] [--no-task|--pause-repatch]`, for the **current user only**, no administrator rights:

1. **Folder** `%LocalAppData%\StereoPatch` (env `STEREOPATCH_HOME` overrides it; used by the tests). Contains:
   `StereoPatch.exe`, `StereoPatchGUI.exe` (copies of the running build and its sibling, if present),
   `install.json` (a manifest of what was done) and `logs\stereopatch.log`.
   A development (non-frozen) install writes a small `StereoPatch.cmd` launcher instead of the exes.
2. **License key** (only if `--key` was given): validated first with `license.verify_token` and then stored by
   `license.save_token` at `%APPDATA%\StereoPatch\license.key`. An invalid, expired or wrong-machine key aborts the
   install with exit code 3 and **nothing** is written. The key value is never logged.
3. **Scheduled task** `StereoPatchRepatch` (skipped with `--no-task`): per user, trigger *at logon*, run level limited,
   action `"%LocalAppData%\StereoPatch\StereoPatchGUI.exe" repatch --silent`. Created with
   `schtasks /Create /SC ONLOGON /TN StereoPatchRepatch /TR ... /RL LIMITED /F`. Some systems refuse the generic
   logon trigger without admin; in that case the installer retries once with an XML definition whose trigger is
   limited to your own account (still no elevation, the task is not hidden). The task only runs `repatch`, which
   does nothing unless a valid license exists and the patch has not been turned off.
4. **Registry** `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\StereoPatch`: the *Apps & features* entry
   (`DisplayName`, `DisplayVersion`, `Publisher`, `InstallLocation`, `InstallDate`, `DisplayIcon`, `UninstallString`,
   `QuietUninstallString`, `EstimatedSize`, `NoModify`, `NoRepair`). Current user hive only.

`install` does **not** patch Discord and does not start or stop Discord. The first automatic re-patch happens at your
next logon (or run `StereoPatch.exe repatch`, or use the GUI).

Without `--silent` the installer prints this list (with your real paths) plus how to turn the patch off, and asks
`Proceed? [y/N]`. In the windowed build there is no console, so the same text appears in a Yes/No message box.
`--yes` skips only the question. Anything but `y`/`yes` (or end of input) cancels without changing anything.

Install is **idempotent**: running it again overwrites the same files, the same single task (`/F`) and the same
registry values; nothing is duplicated. If the exe is locked (for example the task is running), the old one is renamed
aside and the new one put in place.

## What `uninstall` does

`StereoPatch.exe uninstall [--silent] [--keep-patch]`, in this order:

1. Delete the `StereoPatchRepatch` task (so nothing re-patches while you restore).
2. Restore the original voice module of every detected Discord install via `app.run_restore` (skipped with `--keep-patch`).
   If a restore fails (for example Discord is running and has the file locked), the task is already gone, **the program and
   registry entry are kept** so you can retry, and the exit code is 1.
3. Delete the registry entry.
4. Delete only the files the installer created (`StereoPatch*.exe`, launcher, `install.json`, `logs\`, leftover `.old/.tmp`),
   then the folder if it is empty. Files of yours in that folder are never touched. The running exe cannot delete itself,
   so a small detached `cmd /c` helper removes it a few seconds after exit.

The license key file is **left in place** so a reinstall needs no new key; delete `%APPDATA%\StereoPatch\license.key` yourself
if you want it gone.

## `repatch`

`StereoPatch.exe repatch [--silent]` (what the logon task runs): checks `license.current_license()`; with no valid license it logs
`repatch skipped: not licensed` and exits **3**, printing nothing. Otherwise for every detected install it skips those the user turned
off (`skipped: user disabled`) and calls `app.run_patch(install, None, close_discord=False)` for the rest. It never closes Discord;
if Discord holds the file, that install is logged as failed and retried at the next logon. Everything goes to `logs\stereopatch.log`
(rotated at 1 MB). With `--silent` nothing is printed.

## Exit codes

`0` ok, `1` failed or cancelled, `2` no Discord installs, `3` license problem, `4` signature problem, `5` Discord running (the
`CONTRACTS.md` codes), plus **`6`**: installed, but the logon task or the uninstall entry could not be created (use `--no-task` to
opt out of the task on purpose; the installed program works either way).

## Building

```powershell
.\packaging\build.ps1 -Python E:\discord_stereo_patcher\.venv\Scripts\python.exe
```

Output (gitignored): `dist\StereoPatch.exe`, `dist\StereoPatchGUI.exe`, `dist\SHA256SUMS.txt`; intermediate files in `build\`.
Python lookup order: `-Python`, env `STEREOPATCH_PYTHON`, `<repo>\.venv`, `python` on PATH. Needs `pip install -e .[dev]`.

* **One spec, two onefile exes** (`stereopatch.spec`, one Analysis):
  * `StereoPatch.exe`, **console** build: CLI and scripted deployment. A console-subsystem exe makes `cmd`/batch scripts wait for it,
    returns real exit codes and supports the `y/N` prompt. Use this for `install --silent`.
  * `StereoPatchGUI.exe`, **windowed** build (`console=False`): opens the GUI when started without arguments, and is what the logon task
    runs so no console window flashes at every logon.

  A single exe that attaches to the parent console was rejected: a GUI-subsystem exe does not make `cmd` wait, loses its exit code in
  batch files, and needs fragile `AttachConsole` handling for redirected output.
* Bundled: Pillow (the GUI draws its own glass look; `PIL.ImageTk` is a hidden import), `src/stereopatch/signatures/*.json` (to `stereopatch/signatures/`), a `hiddenimports`
  list built by walking `src/stereopatch` (so anything merged later is picked up) plus the modules named in `CONTRACTS.md`. While some of them
  do not exist yet, PyInstaller logs `ERROR: Hidden import ... not found`; that is expected and harmless until they are merged.
* No UPX, version-info resource generated from `stereopatch.__version__`, optional `packaging\stereopatch.ico` is used if present.
* `entry.py` calls `stereopatch.cli.main`; if the core CLI is not part of the build yet it falls back to the three self-install commands
  and says so on stderr, which lets a pre-integration build be smoke-tested.
* The directory is named `packaging`; never add an `__init__.py` to it (it would shadow the `packaging` library that PyInstaller uses).

## Mass deployment

`deploy-example.ps1` shows the pattern for admins, GPO, Intune or SCCM:

```powershell
StereoPatch.exe install --silent --key <TOKEN>
```

Run it **as the user** (per-user install; Intune: *Install behavior = User*). Ship `StereoPatchGUI.exe` next to `StereoPatch.exe`, publish
`SHA256SUMS.txt` and pass the expected hash to the wrapper. Detection rule: the registry key above. Uninstall command:
`StereoPatch.exe uninstall --silent`. Bulk keys (`mid="*"`) come from the developers; never commit a key. A key given on the command line is
visible to other processes of the same user while the installer runs; pass it from your deployment tool's secret store.

## Known limits

* PyInstaller onefile executables are frequently flagged by antivirus/SmartScreen. Code-sign the exes for real deployments.
* Onefile unpacks to `%TEMP%` on each start (1-3 s); acceptable for a logon task.
* Tasks created by plain `schtasks /Create` use Windows' defaults (for example "do not start on battery"); the XML fallback explicitly allows
  battery. Verify behaviour on a real laptop before a wide rollout.
* A local license check is a deterrent, not DRM (see `docs/PLAN.md`).

## Deviations / dependencies

* Exit code `6` (installed with warnings) is new; the other codes follow `CONTRACTS.md`.
* `install` / `uninstall` take an extra keyword `assume_yes` (honours a global `--yes`); `register()` uses `argparse.SUPPRESS` defaults so
  flags that core also defines on the root parser (`--silent`) are not overwritten by the subparser.
* Needs from core: `app.list_installs()`, `app.run_patch(install, features, close_discord=...)`, `app.run_restore(install)`, and the new
  `app.repatch_allowed(install)` (if it is missing, every install is treated as allowed). **Turning the patch off must record the user's choice
  in core** (GUI switch and `restore`) for `repatch` to honour it. Needs from licensing: `verify_token`, `save_token`, `current_license`.
