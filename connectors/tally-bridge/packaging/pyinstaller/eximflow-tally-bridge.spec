# PyInstaller build of the bridge as one Windows executable (build on Windows, Python 3.12):
#
#   py -3.12 -m venv .venv && .venv\Scripts\pip install pyinstaller httpx==0.29.0
#   .venv\Scripts\pyinstaller packaging\pyinstaller\eximflow-tally-bridge.spec
#
# Output: dist\eximflow-tally-bridge.exe. Sign it before shipping (README, "Code signing").
# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parents[1]  # noqa: F821 - provided by PyInstaller

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "pyinstaller" / "entry.py")],
    pathex=[str(ROOT / "src")],
    hiddenimports=[],
    excludes=["tkinter", "unittest", "pydoc"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="eximflow-tally-bridge",
    console=True,  # WinSW runs it hidden; a console lets `check` print when run by hand
    upx=False,
    version=None,
)
