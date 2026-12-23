"""Creates docs/demo.gif and docs/social.png from the real window and computer-generated photos.

Usage: .venv\\Scripts\\python tools\\make_media.py
"""
import math
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pillow_heif
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from PySide6.QtCore import QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from yahv.window import MainWindow

PHOTO = (4032, 3024)
WINDOW = (1200, 800)
GIF_WIDTH = 800
CAPTION_HEIGHT = 44
FONTS = Path("C:/Windows/Fonts")


# ----- Photos --------------------------------------------------------------

def gradient(size, colors):
    """Vertical gradient through evenly spaced colors."""
    column = Image.new("RGB", (1, len(colors)))
    column.putdata(colors)
    return column.resize(size, Image.BICUBIC)


def landscape(seed, sky, sun, sun_color, hills):
    """Layers of hills under a gradient sky. `sun` is (x, y, radius), relative to the height."""
    rng = random.Random(seed)
    width, height = PHOTO
    image = gradient(PHOTO, sky)
    x, y, radius = (value * height for value in sun)
    for scale, blur, alpha in ((3.2, 260, 90), (1, 2, 255)):
        mask = Image.new("L", PHOTO)
        r = radius * scale
        ImageDraw.Draw(mask).ellipse((x - r, y - r, x + r, y + r), fill=alpha)
        image.paste(sun_color, mask=mask.filter(ImageFilter.GaussianBlur(blur)))
    for level, color in hills:
        waves = [(rng.uniform(0.7, 1.3) * f, rng.uniform(0, 7), 0.075 / f ** 0.95)
                 for f in (1, 2, 4, 8, 17, 35, 70)]
        ridge = [(px, height * (level + sum(a * math.sin(px / width * 6.3 * f + p)
                                            for f, p, a in waves)))
                 for px in range(0, width + 9, 8)]
        mask = Image.new("L", PHOTO)
        ImageDraw.Draw(mask).polygon([(0, height), *ridge, (width, height)], fill=255)
        image.paste(color, mask=mask)
    return image


def make_photos(folder):
    pillow_heif.register_heif_opener()
    photos = [
        landscape(4, [(48, 40, 110), (120, 60, 125), (220, 95, 120), (245, 170, 120), (250, 200, 140)],
                  (0.92, 0.42, 0.055), (255, 243, 214),
                  [(0.56, (176, 104, 142)), (0.68, (126, 76, 130)), (0.80, (80, 52, 106)),
                   (0.91, (32, 24, 56))]),
        landscape(8, [(60, 130, 210), (110, 172, 226), (170, 212, 238), (214, 234, 242)],
                  (0.4, 0.2, 0.045), (255, 254, 240),
                  [(0.50, (132, 160, 190)), (0.62, (78, 122, 140)), (0.75, (46, 98, 92)),
                   (0.88, (30, 66, 54))]),
        landscape(15, [(8, 12, 36), (16, 30, 72), (30, 64, 110), (58, 116, 140)],
                  (1.0, 0.24, 0.05), (236, 240, 250),
                  [(0.58, (40, 74, 106)), (0.70, (27, 52, 82)), (0.82, (17, 34, 58)),
                   (0.92, (8, 16, 32))]),
    ]
    for number, photo in enumerate(photos, 1):
        photo.save(folder / f"IMG_{number:04}.heic", quality=90)


# ----- Recording -----------------------------------------------------------

class Recorder:
    def __init__(self, window):
        self.window = window
        self.frames, self.durations = [], []
        self.font = ImageFont.truetype(str(FONTS / "segoeuib.ttf"), 19)

    def grab(self):
        QApplication.processEvents()
        shot = self.window.grab().toImage().convertToFormat(QImage.Format_RGB888)
        return Image.frombuffer("RGB", (shot.width(), shot.height()), bytes(shot.constBits()),
                                "raw", "RGB", shot.bytesPerLine(), 1)

    def add(self, caption, duration):
        shot = self.grab()
        shot = shot.resize((GIF_WIDTH, round(shot.height * GIF_WIDTH / shot.width)), Image.LANCZOS)
        frame = Image.new("RGB", (GIF_WIDTH, shot.height + CAPTION_HEIGHT), (47, 95, 208))
        frame.paste(shot, (0, CAPTION_HEIGHT))
        ImageDraw.Draw(frame).text((GIF_WIDTH / 2, CAPTION_HEIGHT / 2), caption, "white",
                                   self.font, "mm")
        # Pillow only dithers towards an existing palette, hence the two passes.
        palette = frame.quantize(256, Image.Quantize.MEDIANCUT)
        self.frames.append(frame.quantize(palette=palette, dither=Image.Dither.FLOYDSTEINBERG))
        self.durations.append(duration)

    def save(self, path):
        self.frames[0].save(path, save_all=True, append_images=self.frames[1:],
                            duration=self.durations, loop=0, optimize=True)


def ease(steps):
    """Progress from 0 (excluded) to 1, slower at both ends."""
    return [(1 - math.cos(math.pi * i / steps)) / 2 for i in range(1, steps + 1)]


def wait_for_photo(window):
    while window.image is None:
        if window.current in window._errors:
            raise RuntimeError(window._errors[window.current])
        QApplication.processEvents()


def record(window, path):
    recorder, view = Recorder(window), window.view
    recorder.add("Open iPhone photos (HEIC) on Windows", 1800)
    for _ in range(2):
        window.step(1)
        wait_for_photo(window)
        recorder.add("Browse the whole folder with the arrow keys", 1100)
    window.step(1)
    wait_for_photo(window)

    caption = "Zoom with the mouse wheel"
    start, target = view.zoom, view.zoom * 3.2
    x, y, _ = (value * PHOTO[1] for value in (0.92, 0.42, 0))
    anchor = view._origin + QPointF(x, y) * view._scale()
    recorder.add(caption, 500)
    for progress in ease(9):
        view.set_zoom(start * (target / start) ** progress, anchor)
        recorder.add(caption, 70)
    recorder.durations[-1] = 1100
    view.fit()

    caption = "Rotate left or right"
    recorder.add(caption, 500)
    window.rotate(1)
    recorder.add(caption, 1100)
    window.undo()

    caption = "Crop with handles and guides"
    window.toggle_crop()
    recorder.add(caption, 600)
    first, last = QRectF(view._crop), QRectF(1500, 480, 2160, 1440)
    for t in ease(9):
        view._crop = QRectF(*(a + (b - a) * t for a, b in zip(first.getRect(), last.getRect())))
        view.crop_changed.emit()
        view.update()
        recorder.add(caption, 70)
    recorder.durations[-1] = 1000
    window.apply_crop()
    recorder.add("Export to JPEG or PNG. The original stays untouched.", 2400)
    window.undo()
    recorder.save(path)
    return recorder


# ----- Social preview ------------------------------------------------------

def social(shot, path):
    """The 1280 x 640 image shown when the project link is shared."""
    image = gradient((1280, 640), [(38, 32, 84), (27, 28, 48), (23, 24, 27)])
    draw = ImageDraw.Draw(image)
    icon = Image.open(ROOT / "assets/icon.png").convert("RGBA").resize((112, 112), Image.LANCZOS)
    image.paste(icon, (64, 84), icon)
    bold, regular = str(FONTS / "segoeuib.ttf"), str(FONTS / "segoeui.ttf")
    draw.text((64, 216), "YAHV", "white", ImageFont.truetype(bold, 84))
    draw.multiline_text((64, 334), "Free portable HEIC\nviewer for Windows", (232, 234, 237),
                        ImageFont.truetype(bold, 38), spacing=6)
    draw.multiline_text((64, 456), "One .exe. No install.\nNo codec to buy.", (178, 184, 200),
                        ImageFont.truetype(regular, 29), spacing=6)
    shot = shot.resize((720, 480), Image.LANCZOS)
    mask = Image.new("L", shot.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 719, 479), 12, fill=255)
    image.paste(shot, (500, 80), mask)
    image.save(path, optimize=True)


def main():
    # The user's settings, registry options and network stay out of this.
    MainWindow._after_start = lambda self: None
    app = QApplication([])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(folder / "settings"))
        app.setOrganizationName("Media")
        make_photos(folder)
        window = MainWindow()
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.resize(*WINDOW)
        window.show()
        window.open_path(folder / "IMG_0001.heic")
        wait_for_photo(window)
        recorder = record(window, ROOT / "docs/demo.gif")
        social(recorder.grab(), ROOT / "docs/social.png")
        window.close()


if __name__ == "__main__":
    main()
