"""Post-processing with Pillow: from the native model image to the final game asset."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .metadata import strip_metadata

ALPHA_FLOOR = 8  # alpha below this counts as fully transparent (against halos)
BACKGROUND_MIN = 230  # all RGB channels at least this bright = the plain white background
EDGE_GROW_PX = 3  # keep the soft background-removal alpha this far into the object edge


def background_region(image: Image.Image) -> Image.Image:
    """Mask (L, 255 = background) of near-white or already transparent pixels connected to the border.

    Background removal models sometimes punch holes into objects (rings, coins). Only real
    background can be white *and* reach the border, so everything else stays opaque.
    """
    rgb = image.convert("RGB")
    channels = [band.point(lambda v: 255 if v >= BACKGROUND_MIN else 0) for band in rgb.split()]
    white = ImageChops.multiply(ImageChops.multiply(channels[0], channels[1]), channels[2])  # 255 only if all are
    if image.mode == "RGBA":  # already transparent pixels count as background too, whatever their colour
        clear = image.getchannel("A").point(lambda a: 255 if a < ALPHA_FLOOR else 0)
        white = ImageChops.lighter(white, clear)
    width, height = white.size
    border = [(x, 0) for x in range(width)] + [(x, height - 1) for x in range(width)]
    border += [(0, y) for y in range(height)] + [(width - 1, y) for y in range(height)]
    for point in border:
        if white.getpixel(point) == 255:
            ImageDraw.floodfill(white, point, 128)
    region = white.point(lambda v: 255 if v == 128 else 0)
    return region.filter(ImageFilter.MaxFilter(EDGE_GROW_PX * 2 + 1))


def close_holes(image: Image.Image) -> Image.Image:
    """Alpha stays as the model made it only inside the background region; elsewhere opaque."""
    image = image.convert("RGBA")
    alpha = image.getchannel("A")
    region = background_region(image)
    opaque = Image.new("L", image.size, 255)
    image.putalpha(Image.composite(alpha, opaque, region))
    return image


def process_transparent(image: Image.Image, width: int, height: int, padding_pct: float) -> Image.Image:
    """Close holes, clear faint alpha, crop to content, pad evenly, scale into the target and centre it."""
    image = close_holes(image)
    alpha = image.getchannel("A").point(lambda a: 0 if a < ALPHA_FLOOR else a)
    image.putalpha(alpha)
    box = alpha.getbbox()
    if box is None:
        raise ValueError("Bild ist vollständig transparent, Freistellen hat nichts übrig gelassen.")
    content = image.crop(box)

    pad = max(0.0, min(padding_pct, 45.0)) / 100
    inner_w = max(1, round(width * (1 - 2 * pad)))
    inner_h = max(1, round(height * (1 - 2 * pad)))
    scale = min(inner_w / content.width, inner_h / content.height)
    size = (max(1, round(content.width * scale)), max(1, round(content.height * scale)))
    content = content.resize(size, Image.LANCZOS)

    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(content, ((width - size[0]) // 2, (height - size[1]) // 2), content)
    return canvas


def process_opaque(image: Image.Image, width: int, height: int) -> Image.Image:
    """Backgrounds: scale until the target is covered, then crop the middle."""
    image = image.convert("RGB")
    scale = max(width / image.width, height / image.height)
    size = (max(width, round(image.width * scale)), max(height, round(image.height * scale)))
    image = image.resize(size, Image.LANCZOS)
    left = (size[0] - width) // 2
    top = (size[1] - height) // 2
    return image.crop((left, top, left + width, top + height))


def on_white(path: Path) -> bytes:
    """PNG bytes of a template picture laid on white: the VAE sees no transparency, it would show
    whatever colour lies below. Pixels only, so no metadata reaches ComfyUI either."""
    with Image.open(path) as image:
        picture = image.convert("RGBA")
    white = Image.new("RGBA", picture.size, (255, 255, 255, 255))
    white.alpha_composite(picture)
    buffer = io.BytesIO()
    white.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def process_file(source: Path, target: Path, width: int, height: int, transparent: bool, padding_pct: float) -> Path:
    """Post-process and export. strip_metadata is always the last step: the source may be a ComfyUI
    PNG with prompt and workflow in its text chunks, the target never has any metadata."""
    with Image.open(source) as image:
        result = process_transparent(image, width, height, padding_pct) if transparent else process_opaque(image, width, height)
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target, format="PNG")
    return strip_metadata(target)
