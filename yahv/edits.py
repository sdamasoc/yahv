"""Non-destructive edit state: a crop in source pixels, then quarter turns."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Edits:
    """Crop box (left, top, right, bottom) of the source, then clockwise turns."""

    crop: tuple[int, int, int, int] | None = None
    turns: int = 0

    def rotated(self, quarter_turns: int) -> Edits:
        return Edits(self.crop, (self.turns + quarter_turns) % 4)

    def box(self, size: tuple[int, int]) -> tuple[int, int, int, int]:
        return self.crop or (0, 0, size[0], size[1])

    def output_size(self, size: tuple[int, int]) -> tuple[int, int]:
        left, top, right, bottom = self.box(size)
        w, h = right - left, bottom - top
        return (h, w) if self.turns % 2 else (w, h)

    def cropped(self, rect: tuple[int, int, int, int], size: tuple[int, int]) -> Edits:
        """Crop again, with `rect` given in pixels of the image as displayed."""
        left, top, right, bottom = self.box(size)
        w, h = right - left, bottom - top
        x0, y0, x1, y1 = rect
        # Undo the rotation to express the rectangle in source orientation.
        if self.turns == 1:
            x0, y0, x1, y1 = y0, h - x1, y1, h - x0
        elif self.turns == 2:
            x0, y0, x1, y1 = w - x1, h - y1, w - x0, h - y0
        elif self.turns == 3:
            x0, y0, x1, y1 = w - y1, x0, w - y0, x1
        box = (left + max(0, x0), top + max(0, y0), left + min(w, x1), top + min(h, y1))
        if box[2] <= box[0] or box[3] <= box[1]:
            raise ValueError("Empty crop")
        return Edits(box, self.turns)
