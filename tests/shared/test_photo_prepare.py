"""Tests for shared/photo_prepare.py."""
import hashlib
from pathlib import Path

import pytest
from PIL import Image

from shared import photo_prepare


def test_strips_metadata_and_rotates(tmp_path):
    src = tmp_path / "in.jpg"
    exif = Image.Exif(); exif[0x0112] = 6; exif[0x010F] = "Google"          # orientation 6, Make
    Image.new("RGB", (400, 300), "red").save(src, exif=exif)
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "out"))
    with Image.open(out["path"]) as img:
        assert img.size == (300, 400) and len(img.getexif()) == 0 and img.format == "JPEG"
    assert (out["width"], out["height"], out["padded"]) == (300, 400, False)
    assert out["sha256"] == hashlib.sha256(Path(out["path"]).read_bytes()).hexdigest()
    assert out["bytes"] == Path(out["path"]).stat().st_size
    assert Path(out["path"]).name == f"{hashlib.sha256(src.read_bytes()).hexdigest()}-2048.jpg"


def test_strips_comment_xmp_and_color_profile(tmp_path):
    src = tmp_path / "in.jpg"
    Image.new("RGB", (40, 30)).save(src, comment=b"home address", xmp=b"<x:xmpmeta/>", icc_profile=b"profile")
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "out"))
    with Image.open(out["path"]) as img:
        assert not {"comment", "xmp", "icc_profile", "exif"} & set(img.info)


def test_shrinks_long_edge_never_enlarges(tmp_path):
    big, small = tmp_path / "big.jpg", tmp_path / "small.jpg"
    Image.new("RGB", (4000, 3000)).save(big); Image.new("RGB", (800, 600)).save(small)
    assert photo_prepare.prepare_photo(str(big), str(tmp_path / "o"))["width"] == 2048
    assert photo_prepare.prepare_photo(str(small), str(tmp_path / "o"))["width"] == 800


def test_png_with_transparency_becomes_rgb_jpeg(tmp_path):                 # Review Focus 4
    src = tmp_path / "logo.png"; Image.new("RGBA", (300, 300), (0, 0, 0, 0)).save(src)
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "o"))
    with Image.open(out["path"]) as img:
        assert img.mode == "RGB" and img.getpixel((0, 0)) == (255, 255, 255)


def test_fit_ratio_pads_tall_photo(tmp_path):
    src = tmp_path / "tall.jpg"; Image.new("RGB", (750, 1000), "blue").save(src)   # 0.75
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "o"), fit_ratio=(0.8, 1.91))
    assert out["padded"] and (out["width"], out["height"]) == (800, 1000)


def test_fit_ratio_pads_wide_photo(tmp_path):
    src = tmp_path / "wide.jpg"; Image.new("RGB", (1000, 400), "blue").save(src)   # 2.5
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "o"), fit_ratio=(0.8, 2.0))
    assert out["padded"] and (out["width"], out["height"]) == (1000, 500)
    with Image.open(out["path"]) as img:
        assert min(img.getpixel((0, 0))) > 250


def test_each_variant_gets_its_own_file_and_is_reused(tmp_path):
    src = tmp_path / "tall.jpg"; Image.new("RGB", (750, 1000), "blue").save(src)
    out_dir = str(tmp_path / "o")
    variants = [None, (0.8, 1.91), (1.0, 1.91)]
    first = [photo_prepare.prepare_photo(str(src), out_dir, fit_ratio=r) for r in variants]
    assert len({o["path"] for o in first}) == 3 and "-fit" in Path(first[1]["path"]).name
    stamps = [Path(o["path"]).stat().st_mtime_ns for o in first]
    again = [photo_prepare.prepare_photo(str(src), out_dir, fit_ratio=r) for r in variants]
    assert again == first
    assert [Path(o["path"]).stat().st_mtime_ns for o in again] == stamps


def test_corrupt_file_raises_photo_error(tmp_path):                        # Review Focus 4
    src = tmp_path / "bad.jpg"; src.write_bytes(b"not an image")
    with pytest.raises(photo_prepare.PhotoError, match="bad.jpg"):
        photo_prepare.prepare_photo(str(src), str(tmp_path / "o"))


def test_default_cache_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert Path(photo_prepare.default_cache_dir()) == tmp_path / "ads-mcp" / "photos"
