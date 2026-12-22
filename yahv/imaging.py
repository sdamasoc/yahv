"""Decoding photos for display and exporting them as JPEG or PNG."""
from __future__ import annotations

import ctypes
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cmp_to_key
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColorSpace, QImage

from .edits import Edits
from .formats import IMAGE_EXTENSIONS, JPEG_EXTENSIONS

register_heif_opener()

# Pillow refuses images over twice this size, to protect against malicious files.
# Its default is too low for large panoramas.
Image.MAX_IMAGE_PIXELS = 150_000_000

JPEG_QUALITY = 95
# Description, camera, resolution, software, date, author and copyright.
EXIF_TAGS = (0x010E, 0x010F, 0x0110, 0x011A, 0x011B, 0x0128, 0x0131, 0x0132, 0x013B, 0x8298)
EXIF_GROUPS = (0x8769, 0x8825)  # Shooting settings and GPS.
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
    """Supported images of a folder, in the order Windows Explorer sorts names."""
    files = [
        Path(e.path) for e in os.scandir(folder)
        if e.is_file() and e.name.lower().endswith(IMAGE_EXTENSIONS)
    ]
    compare = ctypes.windll.shlwapi.StrCmpLogicalW
    compare.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    return sorted(files, key=cmp_to_key(lambda a, b: compare(a.name, b.name)))


def _to_8_bit(image: Image.Image) -> Image.Image:
    """Bring 16-bit, 32-bit and floating point grayscale down to 8 bits."""
    if image.mode == "F":
        low, high = image.getextrema()
        scale = 255 / (high - low) if high > low else 0
        return image.point(lambda v: v * scale - low * scale).convert("L")
    image = image.convert("I")
    high = image.getextrema()[1]
    if high <= 255:
        return image.convert("L")
    scale = 255 / max(65535, high)
    return image.point(lambda v: v * scale + 0).convert("L")


def _read(path: Path) -> tuple[Image.Image, bytes | None, Image.Exif]:
    """Open any supported file as upright RGB or RGBA pixels.

    Also returns the RGB color profile, if any, and the photo details. Only the
    first picture of animations and multi-page files is read.
    """
    with Image.open(path) as source:
        icc = source.info.get("icc_profile")
        exif = _photo_details(source)
        # pillow-heif already applies the orientation: this is for other formats.
        image = ImageOps.exif_transpose(source)

    if image.mode in ("CMYK", "LAB"):
        # These need a real color conversion, with the profile of the file if possible.
        try:
            profile = (ImageCms.ImageCmsProfile(BytesIO(icc)) if icc
                       else ImageCms.createProfile("LAB") if image.mode == "LAB" else None)
            if profile:
                image = ImageCms.profileToProfile(
                    image, profile, ImageCms.createProfile("sRGB"), outputMode="RGB")
        except (ImageCms.PyCMSError, OSError):
            pass  # Unusable profile: fall back on the simple conversion below.
    elif image.mode == "F" or image.mode.startswith("I"):
        image = _to_8_bit(image)

    if image.mode not in ("RGB", "RGBA"):
        icc = None  # It described the original colors, not the converted ones.
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    elif image.mode == "RGB" and image.has_transparency_data:
        image = image.convert("RGBA")  # PNG with one transparent color.
    if icc and icc[16:20] != b"RGB ":
        icc = None
    return image, icc, exif


def _photo_details(source: Image.Image) -> Image.Exif:
    """EXIF data without the tags that describe how the file itself is stored."""
    original, details = source.getexif(), Image.Exif()
    for tag in EXIF_TAGS:
        if tag in original:
            details[tag] = original[tag]
    for group in EXIF_GROUPS:
        values = original.get_ifd(group)
        if values:
            details.get_ifd(group).update(values)
    return details


def load_image(path: Path) -> LoadedImage:
    """Decode a photo, convert it to sRGB and build its zoomed-out levels."""
    pixels, icc, _ = _read(path)
    has_alpha = pixels.mode == "RGBA"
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
    if target.exists() and target.samefile(source):
        raise ValueError("The export cannot replace the original photo. Choose another name.")

    image, icc, exif = _read(source)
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
    else:
        if result.mode == "RGBA":
            # JPEG has no transparency: flatten on white.
            flat = Image.new("RGB", result.size, "white")
            flat.paste(result, mask=result.getchannel("A"))
            result = flat
        options.update(format="JPEG", quality=JPEG_QUALITY, subsampling=0)
        if len(exif_bytes) <= MAX_JPEG_EXIF:
            options["exif"] = exif_bytes

    with atomic_output(target) as temp:
        result.save(temp, **options)
