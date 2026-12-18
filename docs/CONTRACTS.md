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
