"""Style per game: styles/<game>.json."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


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

    def full_prompt(self, prompt: str) -> str:
        return f"{self.prompt_prefix}{prompt.strip()}{self.prompt_suffix}"


def load_style(styles_dir: Path, game: str) -> Style:
    path = styles_dir / f"{game}.json"
    if not path.exists():
        known = ", ".join(sorted(p.stem for p in styles_dir.glob("*.json"))) or "keine"
        raise StyleError(f"Kein Stil für '{game}'. Vorhanden: {known}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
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


def generation_size(width: int, height: int, native_edge: int = 1024, multiple: int = 64) -> tuple[int, int]:
    """Native model size with the target's aspect ratio: long edge = native_edge, both multiples of 64."""
    scale = native_edge / max(width, height)

    def snap(value: float) -> int:
        return max(multiple, int(round(value * scale / multiple)) * multiple)

    return snap(width), snap(height)
