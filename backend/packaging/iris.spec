# PyInstaller recipe for IRIS.exe.  Build from backend/:  pyinstaller packaging/iris.spec --noconfirm
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent  # backend/

a = Analysis(
    [str(ROOT / "packaging" / "iris_app.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "iris" / "web"), "iris/web")],
    # The SDK and its HTTP stack import some modules lazily; include them explicitly.
    hiddenimports=collect_submodules("anthropic.resources") + collect_submodules("anthropic.types")
    + collect_submodules("meta_engine") + collect_submodules("iris")
    # Windows text recognition for the screen reader (only present in Windows builds).
    + (collect_submodules("winrt") if sys.platform == "win32" else []),
    excludes=["tkinter", "pytest", "PIL"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="IRIS",
    icon=str(ROOT / "packaging" / "iris.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="IRIS", upx=False)
