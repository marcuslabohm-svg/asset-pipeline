"""Post-processing with Pillow: from the native model image to the final game asset."""
from __future__ import annotations

from pathlib import Path

from PIL import Image

ALPHA_FLOOR = 8  # alpha below this counts as fully transparent (against halos)


def process_transparent(image: Image.Image, width: int, height: int, padding_pct: float) -> Image.Image:
    """RGBA, clear faint alpha, crop to content, pad evenly, scale into the target and centre it."""
    image = image.convert("RGBA")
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


def process_file(source: Path, target: Path, width: int, height: int, transparent: bool, padding_pct: float) -> Path:
    with Image.open(source) as image:
        result = process_transparent(image, width, height, padding_pct) if transparent else process_opaque(image, width, height)
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target, format="PNG")  # no optimize: keeps saving fast and byte-stable
    return target
