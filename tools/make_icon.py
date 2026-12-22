"""Draws the application icon (a smartphone showing a photo) into assets/."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZE = 1024
ASSETS = Path(__file__).resolve().parent.parent / "assets"


def gradient(top, bottom):
    column = Image.new("RGB", (1, SIZE))
    for y in range(SIZE):
        t = y / (SIZE - 1)
        column.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    return column.resize((SIZE, SIZE)).convert("RGBA")


def rounded_mask(box, radius):
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius, fill=255)
    return mask


def draw() -> Image.Image:
    icon = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    background = rounded_mask((24, 24, 1000, 1000), 220)
    icon.paste(gradient((94, 114, 255), (150, 60, 220)), mask=background)

    phone, screen = (282, 110, 742, 914), (314, 142, 710, 882)

    # Soft shadow, kept inside the background shape.
    shadow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((292, 146, 752, 950), 96, fill=(20, 10, 70, 150))
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    icon = Image.composite(Image.alpha_composite(icon, shadow), icon, background)

    ImageDraw.Draw(icon).rounded_rectangle(phone, 92, fill=(24, 26, 38, 255))

    # The photo on the screen: sunset sky, sun and mountains.
    photo = gradient((255, 214, 120), (255, 110, 120))
    pen = ImageDraw.Draw(photo)
    pen.ellipse((520, 290, 640, 410), fill=(255, 250, 225))
    pen.polygon([(250, 760), (440, 460), (640, 760)], fill=(104, 72, 168))
    pen.polygon([(430, 790), (600, 560), (790, 790)], fill=(78, 52, 142))
    pen.rectangle((250, 750, 790, 900), fill=(50, 36, 104))
    icon.paste(photo, mask=rounded_mask(screen, 64))

    ImageDraw.Draw(icon).rounded_rectangle((452, 166, 572, 198), 16, fill=(24, 26, 38, 255))
    return icon


if __name__ == "__main__":
    ASSETS.mkdir(exist_ok=True)
    image = draw()
    image.resize((256, 256), Image.Resampling.LANCZOS).save(ASSETS / "icon.png")
    image.save(ASSETS / "icon.ico", sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
