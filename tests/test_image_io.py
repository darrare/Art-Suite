"""Tests for reading image files."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from core.image_io import (
    ImageLoadError,
    has_transparency,
    list_images,
    load_image,
    load_thumbnail,
)


def test_rgba_pixels_are_read_exactly(tmp_path: Path) -> None:
    pixels = np.array(
        [[[255, 0, 0, 255], [0, 255, 0, 128]], [[0, 0, 255, 0], [9, 8, 7, 1]]],
        dtype=np.uint8,
    )
    path = tmp_path / "sample.png"
    Image.fromarray(pixels).save(path)

    result = load_image(path)

    assert result.dtype == np.uint8
    np.testing.assert_array_equal(result, pixels)


def test_image_without_alpha_becomes_opaque(tmp_path: Path) -> None:
    path = tmp_path / "wide.png"
    Image.new("RGB", (3, 2), (10, 20, 30)).save(path)

    result = load_image(path)

    assert result.shape == (2, 3, 4)
    assert (result == (10, 20, 30, 255)).all()


def test_jpeg_with_png_extension_opens(tmp_path: Path) -> None:
    path = tmp_path / "really_a_jpeg.png"
    Image.new("RGB", (8, 8), (200, 200, 200)).save(path, format="JPEG")

    assert load_image(path).shape == (8, 8, 4)


def test_loading_leaves_the_file_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "sample.png"
    Image.new("RGBA", (4, 4), (1, 2, 3, 4)).save(path)
    before = path.read_bytes()

    load_image(path)

    assert path.read_bytes() == before


def test_missing_file_has_a_plain_message(tmp_path: Path) -> None:
    with pytest.raises(ImageLoadError, match="couldn't be found"):
        load_image(tmp_path / "nope.png")


def test_non_image_has_a_plain_message(tmp_path: Path) -> None:
    path = tmp_path / "notes.png"
    path.write_text("not an image")
    with pytest.raises(ImageLoadError, match="isn't an image"):
        load_image(path)


def test_truncated_image_has_a_plain_message(tmp_path: Path) -> None:
    path = tmp_path / "cut_short.png"
    noise = np.random.default_rng(0).integers(0, 256, (64, 64, 3), dtype=np.uint8)
    Image.fromarray(noise).save(path)
    path.write_bytes(path.read_bytes()[:2000])
    with pytest.raises(ImageLoadError, match="damaged"):
        load_image(path)


def test_thumbnail_fits_and_keeps_shape(tmp_path: Path) -> None:
    for name in ("a.png", "b.jpg"):
        path = tmp_path / name
        Image.new("RGB", (400, 200), (10, 20, 30)).save(path)
        assert load_thumbnail(path, 100).shape == (50, 100, 4)


def test_list_images_skips_other_files(tmp_path: Path) -> None:
    for name in ("b.PNG", "a.jpg", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    (tmp_path / "folder.png").mkdir()
    assert [path.name for path in list_images(tmp_path)] == ["a.jpg", "b.PNG"]
    assert list_images(tmp_path / "missing") == []


def test_has_transparency() -> None:
    pixels = np.full((2, 2, 4), 255, dtype=np.uint8)
    assert not has_transparency(pixels)
    pixels[1, 1, 3] = 254
    assert has_transparency(pixels)
