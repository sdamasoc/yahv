"""Windows Explorer integration, for the current user only.

Two independent parts: the "Open with" menu and the thumbnails.
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import sys
import winreg
from pathlib import Path

from . import APP_NAME, __version__
from .formats import HEIC_EXTENSIONS, IMAGE_EXTENSIONS

PROG_ID = "YAHV.Image"
EXE_KEY = r"Software\Classes\Applications\YAHV.exe"
APP_KEY = r"Software\YAHV"
REGISTERED_APPS = r"Software\RegisteredApplications"

# Class of the DLL built from native/thumbnails.cpp.
THUMBNAIL_CLSID = "{7D3B0C52-6E0F-4C58-9A41-2F6C1B8E5D17}"
# Registry name under which Explorer looks for a thumbnail provider.
THUMBNAIL_HANDLER = "{e357fccd-a995-4576-b01f-234630154e96}"
# The DLL and the HEIC decoder it loads.
THUMBNAIL_FILES = ("YAHVThumbnails.dll", "libheif*.dll", "libde265*.dll", "libx265*.dll",
                   "libgcc_s*.dll", "libstdc++*.dll", "libwinpthread*.dll")
THUMBNAIL_BACKUP = APP_KEY + r"\PreviousThumbnails"


def is_available() -> bool:
    """Only the packaged executable can be registered."""
    return bool(getattr(sys, "frozen", False))


def is_registered(root: str = "") -> bool:
    """True when this very executable is the registered one."""
    try:
        command = winreg.QueryValue(
            winreg.HKEY_CURRENT_USER, rf"{root}Software\Classes\{PROG_ID}\shell\open\command")
    except OSError:
        return False
    # Version 1.0.0 only registered HEIC files: ask to register again.
    complete = all(
        _get(rf"{root}Software\Classes\{e}\OpenWithProgids", PROG_ID) is not None
        for e in IMAGE_EXTENSIONS)
    return complete and command.lower() == f'"{sys.executable}" "%1"'.lower()


def register(root: str = "", exe: str | None = None) -> None:
    """Add the app to "Open with". `root` lets tests use a scratch key."""
    if exe is None:
        if not is_available():
            raise RuntimeError("Only the packaged executable can be registered")
        exe = sys.executable
    command = f'"{exe}" "%1"'
    prog_id = rf"Software\Classes\{PROG_ID}"

    _set(root + prog_id, "", "Image")
    _set(root + prog_id + r"\DefaultIcon", "", f'"{exe}",0')
    _set(root + prog_id + r"\shell\open\command", "", command)

    _set(root + EXE_KEY, "FriendlyAppName", APP_NAME)
    _set(root + EXE_KEY + r"\DefaultIcon", "", f'"{exe}",0')
    _set(root + EXE_KEY + r"\shell\open\command", "", command)

    # Lists the app in Settings > Default apps.
    capabilities = APP_KEY + r"\Capabilities"
    _set(root + capabilities, "ApplicationName", APP_NAME)
    _set(root + capabilities, "ApplicationDescription", "Viewer for HEIC photos and other images")
    _set(root + REGISTERED_APPS, APP_NAME, capabilities)

    for extension in IMAGE_EXTENSIONS:
        _set(root + EXE_KEY + r"\SupportedTypes", extension, "")
        _set(root + capabilities + r"\FileAssociations", extension, PROG_ID)
        _set(root + rf"Software\Classes\{extension}\OpenWithProgids", PROG_ID, "")
    _notify()


def unregister(root: str = "") -> None:
    """Remove everything `register` added, and nothing else."""
    _delete_tree(root + rf"Software\Classes\{PROG_ID}")
    _delete_tree(root + EXE_KEY)
    _delete_tree(root + APP_KEY + r"\Capabilities")
    _delete_value(root + REGISTERED_APPS, APP_NAME)
    for extension in IMAGE_EXTENSIONS:
        _delete_value(root + rf"Software\Classes\{extension}\OpenWithProgids", PROG_ID)
    _notify()


def _data_folder() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "YAHV"


def _thumbnail_dll(base: Path) -> Path:
    # One folder per version: files of the previous one may still be in use.
    return base / f"thumbnails-{__version__}" / "YAHVThumbnails.dll"


def thumbnails_registered(root: str = "", base: Path | None = None) -> bool:
    """True when Explorer uses the thumbnail files of this version."""
    dll = _thumbnail_dll(base or _data_folder())
    key = rf"{root}Software\Classes\CLSID\{THUMBNAIL_CLSID}\InprocServer32"
    return dll.is_file() and (_get(key) or "").lower() == str(dll).lower()


def register_thumbnails(root: str = "", source: Path | None = None, base: Path | None = None,
                        extensions=HEIC_EXTENSIONS) -> None:
    """Let Explorer create HEIC thumbnails with our DLL.

    The program unpacks to a temporary folder, so the few files that Explorer
    needs are first copied from `source` to a permanent place under `base`.
    """
    if source is None:
        if not is_available():
            raise RuntimeError("Only the packaged executable can be registered")
        source = Path(sys._MEIPASS)
    base = base or _data_folder()
    dll = _thumbnail_dll(base)
    dll.parent.mkdir(parents=True, exist_ok=True)
    for pattern in THUMBNAIL_FILES:
        matches = list(source.glob(pattern))
        if not matches:
            raise FileNotFoundError(f"Missing file: {pattern}")
        for file in matches:
            copy = dll.parent / file.name
            # A file in use cannot be overwritten, and is already the right one.
            if not copy.is_file() or copy.stat().st_size != file.stat().st_size:
                shutil.copy(file, copy)

    clsid = rf"{root}Software\Classes\CLSID\{THUMBNAIL_CLSID}"
    _set(clsid, "", "YAHV thumbnails")
    _set(clsid + r"\InprocServer32", "", str(dll))
    _set(clsid + r"\InprocServer32", "ThreadingModel", "Apartment")
    for extension in extensions:
        key = _thumbnail_key(root, extension)
        previous = _get(key)
        if previous and previous.upper() != THUMBNAIL_CLSID:
            _set(root + THUMBNAIL_BACKUP, extension, previous)
        _set(key, "", THUMBNAIL_CLSID)
    _notify()
    _remove_thumbnail_files(base, keep=dll.parent)


def unregister_thumbnails(root: str = "", base: Path | None = None, extensions=HEIC_EXTENSIONS) -> None:
    """Remove our provider and put back the one it replaced, if any."""
    for extension in extensions:
        key = _thumbnail_key(root, extension)
        if (_get(key) or "").upper() == THUMBNAIL_CLSID:
            previous = _get(root + THUMBNAIL_BACKUP, extension)
            _set(key, "", previous) if previous else _delete_tree(key)
    _delete_tree(root + THUMBNAIL_BACKUP)
    _delete_tree(rf"{root}Software\Classes\CLSID\{THUMBNAIL_CLSID}")
    _notify()
    _remove_thumbnail_files(base or _data_folder())


def refresh(root: str = "", source: Path | None = None, base: Path | None = None) -> None:
    """After an update, bring the options the user had already chosen up to date."""
    command = _get(rf"{root}Software\Classes\{PROG_ID}\shell\open\command") or ""
    if command.lower() == f'"{sys.executable}" "%1"'.lower() and not is_registered(root):
        register(root, sys.executable)

    base = base or _data_folder()
    dll = _get(rf"{root}Software\Classes\CLSID\{THUMBNAIL_CLSID}\InprocServer32")
    installed = re.fullmatch(r"thumbnails-(\d+)\.(\d+)\.(\d+)", Path(dll).parent.name) if dll else None
    # An older copy of the program must not bring back its old files.
    if installed and tuple(map(int, installed.groups())) < tuple(map(int, __version__.split("."))):
        register_thumbnails(root, source, base)


def _remove_thumbnail_files(base: Path, keep: Path | None = None) -> None:
    """Delete copied files. Those still in use by Explorer are left behind."""
    for folder in base.glob("thumbnails-*"):
        if folder != keep:
            shutil.rmtree(folder, ignore_errors=True)
    try:
        base.rmdir()  # Only succeeds when empty.
    except OSError:
        pass


def _thumbnail_key(root: str, extension: str) -> str:
    return rf"{root}Software\Classes\{extension}\ShellEx\{THUMBNAIL_HANDLER}"


def _get(path: str, name: str = "") -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _set(path: str, name: str, value: str) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _delete_value(path: str, name: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def _delete_tree(path: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            children = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
        for child in children:
            _delete_tree(path + "\\" + child)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        pass


def _notify() -> None:
    """Tell Explorer that file associations changed (SHCNE_ASSOCCHANGED)."""
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
