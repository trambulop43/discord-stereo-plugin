# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: one Analysis, two onefile executables.

  StereoPatch.exe     console=True   CLI / silent deployment (exit codes, stdout, y/N prompts)
  StereoPatchGUI.exe  console=False  GUI + what the logon task runs (no console window)

Build with packaging\\build.ps1 (it uses the shared venv). Output: dist\\ (gitignored).
No UPX (packed executables trigger more antivirus false positives).
"""
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

SPEC_DIR = Path(SPECPATH).resolve()          # <repo>/packaging
ROOT = SPEC_DIR.parent                       # <repo>
SRC = ROOT / "src"
PKG = SRC / "stereopatch"

VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', (PKG / "__init__.py").read_text(encoding="utf-8")).group(1)
_nums = [int(x) for x in re.findall(r"\d+", VERSION)[:4]]
VERSION_TUPLE = tuple(_nums + [0] * (4 - len(_nums)))

# --- data files -------------------------------------------------------------------------------
# signatures are loaded from <package>/signatures/*.json (the GUI draws its own glass with Pillow; no theme data).
datas = []
sig_dir = PKG / "signatures"
datas += [(str(p), "stereopatch/signatures") for p in sorted(sig_dir.glob("*.json"))]

# --- hidden imports ---------------------------------------------------------------------------
# cli.py loads extensions through importlib and several modules are imported lazily, so PyInstaller's
# static analysis cannot see them. Walk the source tree (anything merged later is picked up
# automatically) and also list the modules the contracts promise.
def _walk_modules():
    names = []
    for py in sorted(PKG.rglob("*.py")):
        rel = py.relative_to(SRC).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts.pop()
        names.append(".".join(parts))
    return names

hiddenimports = sorted(set(_walk_modules()) | {
    "stereopatch.cli", "stereopatch.app", "stereopatch.discovery", "stereopatch.signatures",
    "stereopatch.engine", "stereopatch.process", "stereopatch.license", "stereopatch._pubkey",
    "stereopatch.gate", "stereopatch.cli_license", "stereopatch.selfinstall",
    "stereopatch.cli_trace", "stereopatch.jspatches",
    "stereopatch.gui", "stereopatch.gui.cli_hook",
    "PIL", "PIL.ImageTk", "PIL._tkinter_finder", "tkinter", "winreg",
    "cryptography.hazmat.primitives.asymmetric.ed25519",
})

excludes = ["pytest", "capstone", "matplotlib", "numpy", "scipy", "pandas", "IPython", "setuptools"]

# --- version resource -------------------------------------------------------------------------
_VERSION_TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'StereoPatch'),
      StringStruct('FileDescription', '{desc}'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{name}'),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', 'StereoPatch'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""

def _version_file(name, desc):
    out = ROOT / "build" / "version"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}.txt"
    path.write_text(_VERSION_TEMPLATE.format(
        tup=VERSION_TUPLE, ver=".".join(map(str, VERSION_TUPLE)), name=name, desc=desc), encoding="utf-8")
    return str(path)

icon_path = SPEC_DIR / "stereopatch.ico"
icon = str(icon_path) if icon_path.exists() else None

# --- build ------------------------------------------------------------------------------------
a = Analysis(
    [str(SPEC_DIR / "entry.py")],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

_common = dict(
    upx=False,
    runtime_tmpdir=None,
    icon=icon,
    disable_windowed_traceback=False,
)

exe_cli = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="StereoPatch",
    console=True,
    version=_version_file("StereoPatch", "StereoPatch command line (install, uninstall, patch, restore)"),
    **_common,
)

exe_gui = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="StereoPatchGUI",
    console=False,
    version=_version_file("StereoPatchGUI", "StereoPatch (graphical interface)"),
    **_common,
)
