"""Style per game: styles/<game>.json."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

# Background removal (BiRefNet) and hole closing work best on plain white.
DEFAULT_TRANSPARENT_SUFFIX = ("Only this one object, centred, fully visible, nothing cut off. "
                              "On a plain, solid, pure white background, no shadow on the ground.")
DEFAULT_REFERENCE_SUFFIX = "Match the drawing style, line work and colours of the attached reference image."


class StyleError(Exception):
    """Style file missing or broken."""


@dataclass(frozen=True)
class Style:
    game: str
    prompt_prefix: str
    prompt_suffix: str
    negative: str
    padding_pct: float
    default_size: str
    default_workflow: str
    gemini_for: tuple[str, ...]
    kinds: dict[str, str] = field(default_factory=dict)  # asset kind -> extra block (2D, icon, background ...)
    transparent_suffix: str = DEFAULT_TRANSPARENT_SUFFIX
    reference_suffix: str = DEFAULT_REFERENCE_SUFFIX

    def full_prompt(self, prompt: str, transparent: bool = False, kind: str | None = None,
                    with_refs: bool = False) -> str:
        """prefix + prompt + suffix, then the kind block, the reference hint (Gemini with refs) and,
        for transparent assets, the background block."""
        text = f"{self.prompt_prefix}{prompt.strip().rstrip('.')}{self.prompt_suffix}".strip()
        extras = [self.kinds.get(kind or "", ""), self.reference_suffix if with_refs else "",
                  self.transparent_suffix if transparent else ""]
        for block in (b.strip() for b in extras):
            if block:
                text = text if text.endswith((".", "!", "?")) else text + "."
                text = f"{text} {block}"
        return text


def load_style(styles_dir: Path, game: str) -> Style:
    path = styles_dir / f"{game}.json"
    if not path.exists():
        known = ", ".join(sorted(p.stem for p in styles_dir.glob("*.json"))) or "keine"
        raise StyleError(f"Kein Stil für '{game}'. Vorhanden: {known}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))  # BOM: Notepad, PowerShell 5.1
    except json.JSONDecodeError as error:
        raise StyleError(f"{path.name} ist kein gültiges JSON: {error}") from None
    try:
        return Style(
            game=game,
            prompt_prefix=data.get("prompt_prefix", ""),
            prompt_suffix=data.get("prompt_suffix", ""),
            negative=data.get("negative", ""),
            padding_pct=float(data.get("padding_pct", 0)),
            default_size=data["default_size"],
            default_workflow=data["default_workflow"],
            gemini_for=tuple(data.get("gemini_for", [])),
            kinds=dict(data.get("kinds", {})),
            transparent_suffix=data.get("transparent_suffix", DEFAULT_TRANSPARENT_SUFFIX),
            reference_suffix=data.get("reference_suffix", DEFAULT_REFERENCE_SUFFIX),
        )
    except KeyError as error:
        raise StyleError(f"{path.name}: Feld {error} fehlt.") from None


def parse_size(text: str) -> tuple[int, int]:
    """'512x512' -> (512, 512)."""
    try:
        width, height = (int(part) for part in text.lower().split("x"))
    except ValueError:
        raise ValueError(f"Größe '{text}' ungültig, erwartet z. B. 512x512") from None
    if width <= 0 or height <= 0 or width > 8192 or height > 8192:
        raise ValueError(f"Größe '{text}' außerhalb von 1..8192")
    return width, height


GEN_STEP = 16  # Z-Image: 8 pixels per VAE cell, 2 cells per patch
MAX_GEN_PIXELS = 2_400_000  # tried on the RX 9070 (16 GB): 1008x2240 takes a bit over two minutes


def parse_gen_size(text: str) -> tuple[int, int]:
    """Drawing size given by a wish instead of generation_size(), for pictures with many small details."""
    width, height = parse_size(text)
    if width % GEN_STEP or height % GEN_STEP:
        raise ValueError(f"gen_size '{text}': Breite und Höhe müssen durch {GEN_STEP} teilbar sein")
    if width * height > MAX_GEN_PIXELS:
        raise ValueError(f"gen_size '{text}' ist zu groß, höchstens {MAX_GEN_PIXELS / 1e6:g} Millionen Pixel")
    return width, height


def generation_size(width: int, height: int, native_edge: int = 1024, multiple: int = 64) -> tuple[int, int]:
    """Native model size with the target's aspect ratio: long edge = native_edge, both multiples of 64."""
    scale = native_edge / max(width, height)

    def snap(value: float) -> int:
        return max(multiple, int(round(value * scale / multiple)) * multiple)

    return snap(width), snap(height)
