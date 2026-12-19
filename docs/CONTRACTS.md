# Interface contracts (all agents code against these)

Package: `src/stereopatch/` (src layout). Python 3.10. Use the shared venv:
`e:\discord_stereo_patcher\.venv\Scripts\python.exe` (do not create other envs).
Stdlib-only in core modules except where noted. Type hints everywhere.

## discovery.py  (owner: core)
```python
@dataclass(frozen=True)
class Install:
    channel: str          # "Stable" | "PTB" | "Canary"
    root: Path            # %LocalAppData%\Discord
    app_version: str      # "1.0.9274"
    module_dir: Path      # ...\modules\discord_voice-N\discord_voice
    voice_node: Path      # module_dir / "discord_voice.node"
def find_installs(local_app_data: Path | None = None) -> list[Install]: ...
```

## signatures.py  (owner: core; recon agents only ADD json files)
Signature files: `src/stereopatch/signatures/<id>.json`
```json
{
  "id": "stereo-encoder-channels",
  "description": "...",
  "feature": "stereo",              // stereo | highpass | bitrate | gain
  "builds": ["1.0.9274"],
  "module_sha256": ["2051E349..."],  // module hashes this was derived from
  "status": "unverified",            // unverified | verified
  "pattern": "48 8B ?? E8 ?? ?? ?? ?? 83 F8 01",   // hex, ?? = wildcard
  "patch":   "?? ?? ?? ?? ?? ?? ?? ?? ?? ?? 02",    // same length; ?? = keep original byte
  "expect_matches": 1,
  "notes": "how it was found, confidence, what it changes"
}
```
```python
@dataclass(frozen=True)
class Signature: ...            # fields above
def load_signatures(dir: Path | None = None) -> list[Signature]: ...
def find_matches(data: bytes | mmap, pattern: str) -> list[int]: ...   # offsets
```

## engine.py  (owner: core)
```python
@dataclass
class SigResult: sig_id: str; status: str  # "applied"|"already"|"no_match"|"ambiguous"|"skipped"
                 offsets: list[int]; detail: str
@dataclass
class PatchReport: install: Install; sha_before: str; sha_after: str | None
                   results: list[SigResult]; dry_run: bool; backup: Path | None
def plan(install, sigs, features: set[str] | None = None) -> PatchReport      # read-only
def apply(install, sigs, features=None, dry_run=False) -> PatchReport          # backup first
def restore(install) -> bool
def status(install) -> dict          # patched?, backup present?, hashes
```
Rules: every signature must match exactly `expect_matches` times or nothing is written for it;
backup to `discord_voice.node.stereopatch.bak` + `stereopatch.json` manifest (hashes) before
the first write; write atomically (temp file + replace); if any signature is ambiguous, abort
the whole apply. Idempotent: patching an already-patched file reports `already`.

## process.py  (owner: core)
`discord_running() -> list[int]`, `close_discord(timeout=10, confirm=callable|None) -> bool`.
Tests MUST NOT kill real processes or touch the live Discord install. Use temp dirs and fakes.

## license.py  (owner: licensing)
```python
@dataclass(frozen=True)
class LicenseResult: valid: bool; reason: str; licensee: str | None; features: tuple[str, ...]; expires: int
def machine_id() -> str                      # stable, non-reversible hash (e.g. MachineGuid + salt)
def verify_token(token: str, machine: str | None = None, now: int | None = None) -> LicenseResult
def load_token() -> str | None               # %APPDATA%\StereoPatch\license.key
def save_token(token: str) -> None
def current_license() -> LicenseResult       # load + verify with this machine
```
Public key lives in `src/stereopatch/_pubkey.py` (`PUBLIC_KEY_B64`). Private key and keygen live ONLY in
`e:\discord_stereo_patcher\dev-private\` (gitignored, main checkout, NOT inside any worktree).
Requires `cryptography`.

## cli.py  (owner: core; license subcommands added by licensing, gate wired by core via `gate.py`)
`python -m stereopatch <scan|status|patch|restore|license|install|uninstall|repatch|gui>`
Flags: `--dry-run`, `--yes`, `--silent`, `--features stereo,highpass`, `--json`.
`patch` and `repatch` require a valid license (`gate.require_license()`); `scan`, `status`,
`restore`, `license` never do. Exit codes: 0 ok, 2 no installs, 3 license, 4 signature problem, 5 Discord running.

## gate.py  (owner: licensing)
`require_license(feature: str | None = None) -> LicenseResult`: raises `LicenseError`.

## app.py  (owner: core)  - single facade used by CLI and GUI
```python
def list_installs() -> list[Install]
def preview(install, features) -> PatchReport
def run_patch(install, features, *, close_discord=False, dry_run=False, confirm=None) -> PatchReport  # calls gate
def run_restore(install) -> bool
def get_status(install) -> dict
```
GUI and packaging call ONLY `app.py`, `license.py`, `discovery.py`.

## packaging (owner: packaging)
`packaging/` dir: PyInstaller spec, `build.ps1`, installer logic in `src/stereopatch/selfinstall.py`
(`install(silent, key)`, `uninstall()`), scheduled task name `StereoPatchRepatch`.

---

# Round 1 additions (as built; all backward compatible)

## Signatures
- `default` (bool, default `true`): `false` marks an opt-in signature. A plain `patch` applies only
  default signatures. `--features X` applies every signature of feature X (opt-in ones included).
  `--only id1,id2` applies exactly those ids and wins over `--features` (use it to bisect).
- Opt-in today: `bitrate-*` (forces an encoder floor of 384 kbps) and `gain-ns-*` (noise suppression).
- All signatures are `unverified` until a human confirms them by ear on an alt account.
- `engine.select_signatures`, `engine.skip_reason`, `engine.normalize_only`; `plan`/`apply`/`app.run_patch`/
  `app.preview` take `only=`. The license gate is asked about the features of the *selected* signatures.

## Engine / app (core)
- `PatchReport` has `outcome`, `error`, `wrote`, `sha_predicted`, `to_dict()`. Outcomes:
  `applied | already | partial | no_signatures | signature_problem | locked | discord_running | error`.
- Status `state`: `missing | patched | partial | original | update_needed | unknown`.
- Turning it off: `app.run_disable` (= restore + persistent `user_disabled`), `app.run_enable` (= `run_patch`),
  `app.is_user_disabled`, `app.repatch_allowed` (False when the user turned it off; the logon task honors it).
  The flag lives in the manifest and in `<DiscordRoot>\stereopatch.state.json` so it survives Discord updates.
- Restore, disable, status and preview never import `stereopatch.gate` and need no license.
- `app.run_purge(install)` / `engine.purge`: delete backup, manifest, state file; refuses while patched.
  `uninstall` calls it after a successful restore (not with `--keep-patch`).
- Exit codes: 0 ok, 1 other error/usage, 2 no installs, 3 license, 4 signature problem, 5 Discord running,
  6 installed but task/uninstall entry could not be created.

## index.js hook (`jspatches.py`)
- `jspatches.JS_PATCHES`: `js-stereo-channels` (feature `stereo`, default) and `js-bitrate-target`
  (feature `bitrate`, `default: false`). They duck-type as signatures (`id`, `feature`, `default`, `status`,
  `builds`), so `--features`, `--only`, the license gate and the GUI toggles treat them like any signature.
- One anchor (`setTransportOptions: (options) => instance.setTransportOptions(options),`) must occur exactly
  once. The hook lives between `/*stereopatch:begin v1*/` and `/*stereopatch:end*/` on one line;
  `jspatches.unhook` removes it exactly. Modules accumulate (the result of patching again is the union).
- Engine: `plan/apply(..., js_patches=)` (default `None` = leave index.js alone; `app` always passes
  `JS_PATCHES`). Results are appended to `PatchReport.results` with ids `js-*`. Files in the module dir:
  `index.js.stereopatch.bak` and `stereopatch.js.json` (own manifest: `sha256_original`, `sha256_patched`,
  `sha256_patched_history`, `modules`). The backup is the *unhooked* text and is reused only while it verifies.
- Rules: native write first, then index.js (atomic, hash-verified, rolled back on mismatch); an index.js
  failure after the native write reports `locked`/`error` with `wrote == true`; if no native signature
  matches, the hook is **not** written alone (its result is `skipped`).
- `restore_report` restores both files; a native `no_backup` is never turned into success by the JS part.
  Without a JS backup the hook is cut out by its markers. `purge` also removes the JS files and refuses
  while the hook is present.
- `status()` has a `js` object (`hooked`, `modules`, `backup_present`, `backup_valid`, `problem`) and the
  `js-*` ids in `signatures`. `patched` needs both halves; a node patched by an older tool shows `partial`;
  `update_needed` and `missing` are never hidden by the hook.
- `cli_trace.register`: `trace on|off|show [--lines N --raw]|clear` (no license). The hook logs only while
  `trace.on` exists in `%APPDATA%\StereoPatch` (or `STEREOPATCH_HOME`), key names plus encoder fields only,
  capped at 200 KB.

## Licensing
- Token store: `%APPDATA%\StereoPatch\license.key` (or `STEREOPATCH_HOME`). Machine id has no env override.
- `LicenseResult.token_id`, `license.remove_token`, `has_feature`, `format_expiry`. A `"*"` entry in `feat` = all features.
- `cli_license.register`: `license machine-id|status|install <token>|remove`.
- The key generator and private key are NOT in git (`dev-private/`).

## Packaging
- Two exes from one spec: `StereoPatch.exe` (console; CLI + silent deploys, exit codes survive) and
  `StereoPatchGUI.exe` (windowed; used by the logon task). `selfinstall.register` adds `install`
  (`--silent --key --no-task/--pause-repatch`), `uninstall` (`--silent --keep-patch`), `repatch --silent`.
- Changes on a machine: `%LocalAppData%\StereoPatch`, the license key under `%APPDATA%`, scheduled task
  `StereoPatchRepatch` (per user, at logon), and an HKCU Apps & features uninstall entry. See `packaging/README.md`.
