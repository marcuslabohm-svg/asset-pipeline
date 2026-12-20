"""Reads config.json and environment variables."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "comfyui_url": "http://127.0.0.1:8188",
    "comfyui_timeout_s": 600,
    "gemini_model": "gemini-nano-banana-2.1",
    "gemini_endpoint": "https://generativelanguage.googleapis.com/v1beta/interactions",
    "gemini_timeout_s": 300,
    "default_workflow": "zimage_transparent",
}


class ConfigError(Exception):
    """config.json is unreadable or contains wrong values."""


@dataclass(frozen=True)
class Config:
    comfyui_url: str
    comfyui_timeout_s: int
    gemini_model: str
    gemini_endpoint: str
    gemini_timeout_s: int
    default_workflow: str
    repo_root: Path
    source: Path | None  # config.json that was read, None = defaults only

    @property
    def workflows_dir(self) -> Path:
        return self.repo_root / "workflows"

    @property
    def styles_dir(self) -> Path:
        return self.repo_root / "styles"

    @property
    def gemini_key_set(self) -> bool:
        return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def load_config(repo_root: Path = REPO_ROOT) -> Config:
    path = repo_root / "config.json"
    values = dict(DEFAULTS)
    source = None
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))  # BOM: Notepad, PowerShell 5.1
        except (OSError, json.JSONDecodeError) as error:
            raise ConfigError(f"{path} ist kein gültiges JSON: {error}") from None
        if not isinstance(data, dict):
            raise ConfigError(f"{path} muss ein JSON-Objekt sein.")
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise ConfigError(f"Unbekannte Schlüssel in {path.name}: {', '.join(unknown)}")
        values.update(data)
        source = path

    env_url = os.environ.get("COMFYUI_URL", "").strip()
    if env_url:
        values["comfyui_url"] = env_url

    try:
        timeout = int(values["comfyui_timeout_s"])
    except (TypeError, ValueError):
        raise ConfigError("comfyui_timeout_s muss eine Zahl sein.") from None
    if timeout <= 0:
        raise ConfigError("comfyui_timeout_s muss größer als 0 sein.")

    return Config(
        comfyui_url=str(values["comfyui_url"]).rstrip("/"),
        comfyui_timeout_s=timeout,
        gemini_model=str(values["gemini_model"]),
        gemini_endpoint=str(values["gemini_endpoint"]),
        gemini_timeout_s=int(values["gemini_timeout_s"]),
        default_workflow=str(values["default_workflow"]),
        repo_root=repo_root,
        source=source,
    )
