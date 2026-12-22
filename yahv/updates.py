"""Finding, downloading and installing new versions published on GitHub.

Nothing is installed without the user's consent. The download must come from the
project's own releases over HTTPS, and match the SHA-256 published by GitHub.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__

API_URL = "https://api.github.com/repos/sdamasoc/yahv/releases/latest"
RELEASES_PAGE = "https://github.com/sdamasoc/yahv/releases/latest"
DOWNLOAD_PREFIX = "https://github.com/sdamasoc/yahv/releases/download/"
ASSET_NAME = "YAHV.exe"
MAX_SIZE = 300 * 1024 * 1024
TIMEOUT_MS = 20_000  # Without any data received.


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    size: int
    sha256: str


def parse_version(text: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text)
    if not match:
        raise ValueError(f"Unknown version number: {text}")
    return tuple(int(part) for part in match.groups())


def newer_release(answer: bytes, current: str = __version__) -> Update | None:
    """Read GitHub's answer. Returns None when `current` is already the latest."""
    release = json.loads(answer)
    version = release["tag_name"].removeprefix("v")
    if release.get("draft") or release.get("prerelease"):
        return None
    if parse_version(version) <= parse_version(current):
        return None
    for asset in release["assets"]:
        if asset["name"] == ASSET_NAME:
            digest = re.fullmatch(r"sha256:([0-9a-f]{64})", asset.get("digest") or "")
            if not digest or not asset["browser_download_url"].startswith(DOWNLOAD_PREFIX):
                raise ValueError("The new version cannot be verified")
            if not 0 < asset["size"] <= MAX_SIZE:
                raise ValueError("The new version has an unexpected size")
            return Update(version, asset["browser_download_url"], asset["size"], digest[1])
    return None  # Published a moment ago: its file is not there yet.


class Updater(QObject):
    """Talks to GitHub in the background and reports through signals."""

    checked = Signal(object)      # Update, or None when up to date.
    check_failed = Signal(str)
    progress = Signal(int)        # Percentage.
    downloaded = Signal(object)   # Path of the verified file.
    download_failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._reply: QNetworkReply | None = None
        self._file = None

    @property
    def busy(self) -> bool:
        return self._reply is not None

    def _get(self, url: str) -> QNetworkReply:
        request = QNetworkRequest(QUrl(url))
        request.setHeader(QNetworkRequest.UserAgentHeader, "YAHV")
        request.setTransferTimeout(TIMEOUT_MS)
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute,
                             QNetworkRequest.NoLessSafeRedirectPolicy)
        self._reply = self._network.get(request)
        return self._reply

    def check(self) -> None:
        if not self.busy:
            self._get(API_URL).finished.connect(self._on_checked)

    def _finish(self) -> tuple[str | None, bytes]:
        """Close the current request. Returns (error, remaining data)."""
        reply, self._reply = self._reply, None
        data = bytes(reply.readAll()) if reply.isOpen() else b""
        error = None if reply.error() == QNetworkReply.NoError else reply.errorString()
        reply.deleteLater()
        return error, data

    def _on_checked(self) -> None:
        error, data = self._finish()
        try:
            if error:
                raise ValueError(error)
            update = newer_release(data)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.check_failed.emit(str(exc))
        else:
            self.checked.emit(update)

    def download(self, update: Update, target: Path) -> None:
        """Save the new version as `target`, next to the program."""
        if self.busy:
            return
        try:
            self._file = open(target, "wb")
        except OSError as exc:
            self.download_failed.emit(str(exc))
            return
        self._update, self._target = update, target
        self._received, self._hash = 0, hashlib.sha256()
        reply = self._get(update.url)
        reply.readyRead.connect(self._on_data)
        reply.finished.connect(self._on_downloaded)

    def _on_data(self) -> None:
        if self._reply is not None:
            self._store(bytes(self._reply.readAll()))

    def _store(self, data: bytes) -> None:
        self._received += len(data)
        if self._received > self._update.size:
            self._reply and self._reply.abort()  # Not the announced file.
            return
        try:
            self._file.write(data)
        except (OSError, ValueError):  # Disk full: the hash will not match.
            self._reply and self._reply.abort()
            return
        self._hash.update(data)
        self.progress.emit(self._received * 100 // self._update.size)

    def _on_downloaded(self) -> None:
        error, rest = self._finish()
        if rest and not error:
            self._store(rest)
        try:
            self._file.close()
        except OSError as exc:
            error = error or str(exc)
        if not error and self._hash.hexdigest() != self._update.sha256:
            error = "The downloaded file is damaged"
        if error:
            self._target.unlink(missing_ok=True)
            self.download_failed.emit(error)
        else:
            self.downloaded.emit(self._target)

    def cancel(self) -> None:
        if self._reply is not None:
            self._reply.abort()


def download_path(exe: Path) -> Path:
    return exe.with_name(exe.name + ".new")


def _rename(source: Path, target: Path) -> None:
    """Rename, waiting a little if an antivirus is reading the file."""
    for _ in range(15):
        try:
            os.rename(source, target)
            return
        except PermissionError:
            time.sleep(0.2)
    os.rename(source, target)


def install(new: Path, exe: Path) -> None:
    """Put `new` in place of the running program.

    Windows can rename a running program, but not delete it: the old file is
    removed by `clean_up` at the next start.
    """
    number = 0
    while (old := exe.with_name(f"{exe.name}.old{number}")).exists():
        number += 1
    _rename(exe, old)
    try:
        _rename(new, exe)
    except OSError:
        _rename(old, exe)  # Never leave the user without a program.
        raise


def clean_up(exe: Path) -> None:
    """Delete previous versions, unless one of them is still running."""
    for old in exe.parent.glob(f"{exe.name}.old*"):
        try:
            old.unlink()
        except OSError:
            pass


def restart(exe: Path, photo: Path | None) -> None:
    # The new version must unpack its own files, not reuse those of this one.
    environment = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_")}
    environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([str(exe), *([str(photo)] if photo else [])],
                     env=environment, cwd=exe.parent, close_fds=True)
