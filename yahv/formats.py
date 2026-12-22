"""File types handled by the program."""

HEIC_EXTENSIONS = (".heic", ".heif", ".hif")
JPEG_EXTENSIONS = (".jpg", ".jpeg", ".jpe", ".jfif")
IMAGE_EXTENSIONS = (
    *HEIC_EXTENSIONS, *JPEG_EXTENSIONS,
    ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".avif",
)
