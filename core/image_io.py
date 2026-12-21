"""Reading image files into RGBA arrays."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

IMAGE_EXTENSIONS: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


class ImageLoadError(Exception):
    """An image could not be opened. The message is safe to show to the user."""


def load_image(path: str | Path) -> np.ndarray:
    """Read an image file as a ``(height, width, 4)`` RGBA ``uint8`` array.

    The format is detected from the file's contents, since Gemini images are
    sometimes JPEGs named ``.png``. The file itself is never modified.

    Raises:
        ImageLoadError: if the file is missing, unreadable or not an image.
    """
    path = Path(path)
    if not path.is_file():
        raise ImageLoadError(f"“{path.name}” couldn't be found.")
    try:
        with Image.open(path) as image:
            upright = ImageOps.exif_transpose(image)
            return np.array(upright.convert("RGBA"), dtype=np.uint8)
    except UnidentifiedImageError as error:
        raise ImageLoadError(
            f"“{path.name}” isn't an image ArtSuite can read. "
            "Try a PNG, JPEG, WebP or BMP file."
        ) from error
    except Image.DecompressionBombError as error:
        raise ImageLoadError(f"“{path.name}” is too large to open.") from error
    except PermissionError as error:
        raise ImageLoadError(
            f"Windows won't let ArtSuite read “{path.name}”. "
            "It may be open in another program."
        ) from error
    except (OSError, ValueError, SyntaxError) as error:
        raise ImageLoadError(
            f"“{path.name}” looks damaged or incomplete, so it couldn't be opened."
        ) from error


def has_transparency(rgba: np.ndarray) -> bool:
    """Whether any pixel of an RGBA image is at least partly see-through."""
    return bool((rgba[..., 3] < 255).any())
