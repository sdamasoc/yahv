"""Decoding HEIC files for display and exporting them as JPEG or PNG."""
from __future__ import annotations

import ctypes
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cmp_to_key
from pathlib import Path

from PIL import Image
from pillow_heif import register_heif_opener
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColorSpace, QImage

from .edits import Edits

register_heif_opener()

HEIC_EXTENSIONS = (".heic", ".heif", ".hif")
JPEG_EXTENSIONS = (".jpg", ".jpeg")
JPEG_QUALITY = 95
MAX_JPEG_EXIF = 65000  # An EXIF block must fit in a single 64 KB JPEG segment.

_CW_TRANSPOSE = {
    1: Image.Transpose.ROTATE_270,  # Pillow angles are counter-clockwise.
    2: Image.Transpose.ROTATE_180,
    3: Image.Transpose.ROTATE_90,
}


@dataclass
class LoadedImage:
    """A decoded photo with smaller copies used to draw it smoothly zoomed out."""

    path: Path
    levels: list[QImage]

    @property
    def size(self) -> tuple[int, int]:
        return self.levels[0].width(), self.levels[0].height()

    @property
    def byte_count(self) -> int:
        return sum(level.sizeInBytes() for level in self.levels)


def list_images(folder: Path) -> list[Path]:
    """HEIC files of a folder, in the order Windows Explorer sorts names."""
    files = [
        Path(e.path) for e in os.scandir(folder)
        if e.is_file() and e.name.lower().endswith(HEIC_EXTENSIONS)
    ]
    compare = ctypes.windll.shlwapi.StrCmpLogicalW
    compare.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    return sorted(files, key=cmp_to_key(lambda a, b: compare(a.name, b.name)))


def load_image(path: Path) -> LoadedImage:
    """Decode a photo, convert it to sRGB and build its zoomed-out levels."""
    # pillow-heif already applies the orientation stored in the file.
    with Image.open(path) as source:
        icc = source.info.get("icc_profile")
        has_alpha = "A" in source.getbands()
        pixels = source.convert("RGBA" if has_alpha else "RGB")

    data = pixels.tobytes()
    if has_alpha:
        fmt, channels, target = QImage.Format_RGBA8888, 4, QImage.Format_ARGB32_Premultiplied
    else:
        fmt, channels, target = QImage.Format_RGB888, 3, QImage.Format_RGB32
    image = QImage(data, pixels.width, pixels.height, pixels.width * channels, fmt)
    image = image.convertToFormat(target)  # Also detaches from `data`.

    # iPhones store Display P3 colors, which look dull if shown as sRGB.
    if icc:
        space = QColorSpace.fromIccProfile(QByteArray(icc))
        if space.isValid():
            image.setColorSpace(space)
            image.convertToColorSpace(QColorSpace(QColorSpace.SRgb))

    levels = [image]
    while max(levels[-1].width(), levels[-1].height()) > 1000:
        last = levels[-1]
        levels.append(last.scaled(
            max(1, last.width() // 2), max(1, last.height() // 2),
            Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    return LoadedImage(path, levels)


@contextmanager
def atomic_output(target: Path):
    """Yield a temporary path that replaces `target` only on success."""
    fd, name = tempfile.mkstemp(prefix=".yahv-", suffix=target.suffix, dir=target.parent)
    os.close(fd)
    temp = Path(name)
    try:
        yield temp
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def export_image(source: Path, target: Path, edits: Edits) -> None:
    """Write the edited photo at full resolution, keeping EXIF and color profile."""
    suffix = target.suffix.lower()
    if suffix not in (*JPEG_EXTENSIONS, ".png"):
        raise ValueError("Choose a file name ending in .jpg or .png")

    with Image.open(source) as image:
        exif = image.getexif()
        icc = image.info.get("icc_profile")
        result = image.crop(edits.box(image.size))
    if edits.turns:
        result = result.transpose(_CW_TRANSPOSE[edits.turns])

    # The pixels are already upright, and the size may have changed.
    exif[0x0112] = 1
    details = exif.get_ifd(0x8769)
    if details:
        details[0xA002], details[0xA003] = result.size
    exif_bytes = exif.tobytes()

    options: dict = {"icc_profile": icc} if icc else {}
    if suffix == ".png":
        options.update(format="PNG", exif=exif_bytes, compress_level=4)
        if result.mode not in ("RGB", "RGBA", "L"):
            result = result.convert("RGB")
    else:
        if "A" in result.getbands():
            # JPEG has no transparency: flatten on white.
            rgba = result.convert("RGBA")
            result = Image.new("RGB", rgba.size, "white")
            result.paste(rgba, mask=rgba.getchannel("A"))
        elif result.mode != "RGB":
            result = result.convert("RGB")
        options.update(format="JPEG", quality=JPEG_QUALITY, subsampling=0)
        if len(exif_bytes) <= MAX_JPEG_EXIF:
            options["exif"] = exif_bytes

    with atomic_output(target) as temp:
        result.save(temp, **options)
