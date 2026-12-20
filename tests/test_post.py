import pytest
from PIL import Image

from pipeline.post import process_file, process_opaque, process_transparent


def object_image(size=(1024, 1024), box=(100, 300, 300, 700), faint_pixel=(900, 50)):
    """Transparent canvas with an opaque red rectangle and one almost invisible pixel far away."""
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste((255, 0, 0, 255), box)
    image.putpixel(faint_pixel, (0, 0, 255, 5))
    return image


def test_transparent_crops_pads_scales_and_centres():
    result = process_transparent(object_image(), 256, 256, padding_pct=6)
    assert result.size == (256, 256) and result.mode == "RGBA"
    left, top, right, bottom = result.getchannel("A").getbbox()
    # content is 200x400 -> fits height: 256 * 0.88 = 225 px high, 113 px wide, centred
    assert bottom - top == 225
    assert abs((right - left) - 113) <= 1
    assert abs(left - (256 - right)) <= 1
    assert abs(top - (256 - bottom)) <= 1


def test_faint_halo_pixels_do_not_count_as_content():
    # without the alpha floor the faint pixel at (900, 50) would widen the crop to the whole image
    result = process_transparent(object_image(), 100, 100, padding_pct=0)
    left, top, right, bottom = result.getchannel("A").getbbox()
    assert bottom - top == 100


def test_fully_transparent_is_an_error():
    with pytest.raises(ValueError, match="vollständig transparent"):
        process_transparent(Image.new("RGBA", (64, 64), (0, 0, 0, 0)), 32, 32, 6)


def test_opaque_covers_and_crops_centre():
    image = Image.new("RGB", (1024, 576), (0, 0, 255))
    image.paste((255, 0, 0), (0, 0, 100, 576))  # red stripe on the left edge gets cropped away
    result = process_opaque(image, 512, 512)
    assert result.size == (512, 512) and result.mode == "RGB"
    assert result.getpixel((0, 256)) == (0, 0, 255)


def test_process_file_writes_png(tmp_path):
    source = tmp_path / "raw.png"
    object_image().save(source)
    target = process_file(source, tmp_path / "deep" / "asset.png", 64, 32, transparent=True, padding_pct=6)
    with Image.open(target) as image:
        assert image.size == (64, 32) and image.format == "PNG"
