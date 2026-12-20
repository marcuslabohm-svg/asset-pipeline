"""strip_metadata: the last step before an image goes into a game repo.

ComfyUI writes the whole workflow and prompt as PNG text chunks ("prompt", "workflow"), other tools
write "parameters", EXIF or XMP. None of that may reach the games. The image is rebuilt from its
pixel data only and saved without pnginfo/exif/xmp; afterwards a check reads the file again and
fails if any such key is still there.

Also usable on its own for existing images:  python -m pipeline.metadata <file or folder> [--fix]
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

from PIL import Image

FORBIDDEN_KEYS = ("prompt", "workflow", "parameters", "exif", "xmp", "comment", "icc_profile")
# Chunks that only describe pixels. Everything else in a PNG counts as metadata.
PNG_PIXEL_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"}
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


class MetadataError(Exception):
    """Metadata survived the cleaning: stop before it reaches a game."""


def _pixels_only(image: Image.Image) -> Image.Image:
    """A new image from the pixel data alone: same mode, alpha kept, palette kept, no info."""
    clean = Image.frombytes(image.mode, image.size, image.tobytes())
    if image.mode in ("P", "PA"):
        clean.putpalette(image.getpalette())
    if "transparency" in image.info:  # tRNS is pixel data (transparent colour), not metadata
        clean.info["transparency"] = image.info["transparency"]
    return clean


def strip_metadata(source: Path, target: Path | None = None) -> Path:
    """Rewrite the image without any metadata, then verify. target defaults to source (in place)."""
    target = target or source
    with Image.open(source) as image:
        image.load()
        file_format = image.format
        clean = _pixels_only(image)
    target.parent.mkdir(parents=True, exist_ok=True)
    if file_format == "PNG":
        params = {"transparency": clean.info["transparency"]} if "transparency" in clean.info else {}
        clean.save(target, format="PNG", optimize=True, **params)
    elif file_format == "JPEG":
        clean.save(target, format="JPEG", quality=95)
    elif file_format == "WEBP":
        clean.save(target, format="WEBP", lossless=True)
    else:
        raise MetadataError(f"{source.name}: Format {file_format} wird nicht unterstützt.")
    verify_clean(target)
    return target


def png_extra_chunks(path: Path) -> list[str]:
    """Names of all PNG chunks that are not pixel data (tEXt/iTXt keys included)."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return []
    found, pos = [], 8
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind not in PNG_PIXEL_CHUNKS:
            body = data[pos + 8:pos + 8 + min(length, 80)]
            key = body.split(b"\0", 1)[0].decode("latin-1") if kind in (b"tEXt", b"iTXt", b"zTXt") else ""
            found.append(f"{kind.decode('latin-1')}({key})" if key else kind.decode("latin-1"))
        if kind == b"IEND":
            break
        pos += 12 + length
    return found


def metadata_found(path: Path) -> list[str]:
    """Every metadata key/chunk still in the file; empty list = clean."""
    found = []
    with Image.open(path) as image:
        info_keys = [k for k in image.info if k != "transparency" and not k.startswith("jfif") and k != "dpi"]
        found += [k for k in info_keys if any(word in k.lower() for word in FORBIDDEN_KEYS) or image.format == "PNG"]
        if len(image.getexif()):
            found.append("exif")
    if path.suffix.lower() == ".png":
        found += png_extra_chunks(path)
    return sorted(set(found))


def verify_clean(path: Path) -> None:
    found = metadata_found(path)
    if found:
        raise MetadataError(f"{path.name} enthält noch Metadaten: {', '.join(found)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bilder auf Metadaten prüfen und bei Bedarf bereinigen.")
    parser.add_argument("paths", nargs="+", type=Path, help="Bilddateien oder Ordner (rekursiv)")
    parser.add_argument("--fix", action="store_true", help="betroffene Dateien an Ort und Stelle bereinigen")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    files = []
    for path in args.paths:
        if path.is_dir():
            files += [p for p in path.rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES and ".git" not in p.parts
                      and ".godot" not in p.parts]
        else:
            files.append(path)
    affected = 0
    for path in sorted(files):
        found = metadata_found(path)
        if not found:
            continue
        affected += 1
        if args.fix:
            strip_metadata(path)
            print(f"bereinigt  {path}  ({', '.join(found)})")
        else:
            print(f"betroffen  {path}  ({', '.join(found)})")
    print(f"{len(files)} Bilder geprüft, {affected} mit Metadaten{' (bereinigt)' if args.fix and affected else ''}.")
    return 1 if affected and not args.fix else 0


if __name__ == "__main__":
    sys.exit(main())
