import json

import pytest
from PIL import Image, ImageChops, PngImagePlugin

from pipeline import metadata
from pipeline.metadata import MetadataError, metadata_found, strip_metadata, verify_clean


def comfy_png(path, mode="RGBA"):
    """Like a ComfyUI SaveImage output: prompt + workflow text chunks, plus XMP and EXIF for good measure."""
    image = Image.new(mode, (40, 30), (10, 20, 30, 128) if mode == "RGBA" else (10, 20, 30))
    image.putpixel((5, 5), (250, 0, 0, 0) if mode == "RGBA" else (250, 0, 0))
    info = PngImagePlugin.PngInfo()
    info.add_text("prompt", json.dumps({"69": {"inputs": {"text": "secret prompt"}}}))
    info.add_text("workflow", json.dumps({"nodes": []}))
    info.add_itxt("XML:com.adobe.xmp", "<x:xmpmeta/>")
    exif = Image.Exif()
    exif[0x010E] = "description"
    image.save(path, format="PNG", pnginfo=info, exif=exif)
    return path


def same_pixels(a, b):
    with Image.open(a) as first, Image.open(b) as second:
        return first.mode == second.mode and ImageChops.difference(first, second).getbbox() is None


def test_comfy_png_is_detected(tmp_path):
    found = metadata_found(comfy_png(tmp_path / "raw.png"))
    assert "prompt" in found and "workflow" in found
    assert any("xmp" in key.lower() for key in found)
    assert "exif" in found
    with pytest.raises(MetadataError, match="enthält noch Metadaten"):
        verify_clean(tmp_path / "raw.png")


@pytest.mark.parametrize("mode", ["RGBA", "RGB"])
def test_strip_keeps_pixels_mode_and_alpha(tmp_path, mode):
    raw = comfy_png(tmp_path / "raw.png", mode)
    clean = strip_metadata(raw, tmp_path / "clean.png")
    assert metadata_found(clean) == []
    assert same_pixels(raw, clean)
    with Image.open(clean) as image:
        assert image.mode == mode
        assert b"secret prompt" not in clean.read_bytes()


def test_strip_in_place(tmp_path):
    raw = comfy_png(tmp_path / "raw.png")
    strip_metadata(raw)
    assert metadata_found(raw) == []


def test_palette_image_keeps_palette_and_transparency(tmp_path):
    image = Image.new("P", (8, 8), 1)
    image.putpalette([0, 0, 0, 255, 0, 0, 0, 255, 0] + [0] * 759)
    image.putpixel((0, 0), 2)
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "steps: 20")
    path = tmp_path / "p.png"
    image.save(path, pnginfo=info, transparency=0)
    strip_metadata(path, tmp_path / "clean.png")
    with Image.open(tmp_path / "clean.png") as clean:
        assert clean.convert("RGBA").getpixel((0, 0)) == (0, 255, 0, 255)
        assert clean.convert("RGBA").getpixel((1, 1)) == (255, 0, 0, 255)
    assert metadata_found(tmp_path / "clean.png") == []


@pytest.mark.parametrize("fmt, suffix", [("JPEG", ".jpg"), ("WEBP", ".webp")])
def test_jpeg_and_webp_lose_exif_and_xmp(tmp_path, fmt, suffix):
    exif = Image.Exif()
    exif[0x010E] = "made with a prompt"
    path = tmp_path / f"x{suffix}"
    Image.new("RGB", (16, 16), (1, 2, 3)).save(path, format=fmt, exif=exif, xmp=b"<x:xmpmeta/>")
    assert "exif" in metadata_found(path)
    strip_metadata(path)
    assert metadata_found(path) == []


def test_accept_output_never_has_metadata(tmp_path):
    from pipeline.post import process_file

    raw = comfy_png(tmp_path / "raw.png")
    target = process_file(raw, tmp_path / "game" / "asset.png", 20, 20, transparent=True, padding_pct=0)
    assert metadata_found(target) == []


def test_cli_scan_and_fix(tmp_path, capsys):
    comfy_png(tmp_path / "a.png")
    Image.new("RGB", (4, 4)).save(tmp_path / "clean.png")
    assert metadata.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "betroffen" in out and "a.png" in out and "2 Bilder geprüft, 1 mit Metadaten" in out
    assert metadata.main([str(tmp_path), "--fix"]) == 0
    assert metadata.main([str(tmp_path)]) == 0
