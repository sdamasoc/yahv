# PyInstaller recipe: one self-contained YAHV.exe.
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

version = re.search(r'__version__ = "(.+)"', Path("yahv/__init__.py").read_text())[1]
numbers = tuple(int(n) for n in version.split(".")) + (0,)

# Windows shows FileDescription as the program name in "Open with".
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "YAHV - Yet Another HEIC Viewer"),
            StringStruct("ProductName", "YAHV"),
            StringStruct("FileVersion", version),
            StringStruct("ProductVersion", version),
            StringStruct("OriginalFilename", "YAHV.exe")])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])])])

a = Analysis(
    ["main.py"],
    datas=[("assets/icon.ico", "assets"), ("build/native/YAHVThumbnails.dll", ".")],
    # Everything here is unpacked at each start: leave out what is never used.
    excludes=["tkinter", "numpy", "ssl", "_ssl", "_hashlib", "_decimal", "unittest", "pydoc",
              "PIL._avif", "PIL._webp", "PIL._imagingft", "PIL._imagingtk",
              "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick"],
)
UNUSED = ("opengl32sw", "libcrypto", "libssl", "qt6network", "qt6pdf", "qpdf", "qt6qml", "qt6quick",
          "qt6virtualkeyboard", "translations", "platforms\\qoffscreen", "platforms\\qminimal",
          "platforms\\qdirect2d", "networkinformation", "tls\\")
a.binaries = [b for b in a.binaries if not any(u in b[0].lower() for u in UNUSED)]
a.datas = [d for d in a.datas if not any(u in d[0].lower() for u in UNUSED)]

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="YAHV", icon="assets/icon.ico",
          version=version_info, console=False, upx=False)
