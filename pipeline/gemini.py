"""Gemini image backend (costs money per image). Taken over from the Comic Kitchen pipeline.

Only used when the call or the wish asks for it explicitly; never as a fallback for ComfyUI.
The key comes only from GEMINI_API_KEY and is never printed or stored.
"""
from __future__ import annotations

import base64
import io
import os
import time
from pathlib import Path
from typing import Any, Callable

import requests
from PIL import Image

WHITE_BACKGROUND = " On a plain, solid, pure white background, no shadow on the ground."

# Aspect ratios the image model accepts.
ASPECT_RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")


class GeminiError(Exception):
    """Gemini call failed."""


class GeminiKeyMissing(GeminiError):
    pass


def aspect_ratio(width: int, height: int) -> str:
    """The supported ratio closest to the target size."""
    target = width / height

    def distance(ratio: str) -> float:
        w, h = (int(x) for x in ratio.split(":"))
        return abs(w / h - target)

    return min(ASPECT_RATIOS, key=distance)


def mime_for(path: Path) -> str:
    return "image/png" if path.suffix.lower() == ".png" else "image/jpeg"


def find_blocks(node: Any, kind: str) -> list[dict[str, Any]]:
    """All content blocks of a type (image) with base64 data, however deeply nested."""
    found = []
    if isinstance(node, dict):
        if node.get("type") == kind and isinstance(node.get("data"), str):
            found.append(node)
        inline = node.get("inline_data") or node.get("inlineData")
        if isinstance(inline, dict) and str(inline.get("mime_type", inline.get("mimeType", ""))).startswith(kind):
            found.append(inline)
        for value in node.values():
            found += find_blocks(value, kind)
    elif isinstance(node, list):
        for value in node:
            found += find_blocks(value, kind)
    return found


class GeminiClient:
    def __init__(self, endpoint: str, model: str, timeout_s: int = 300, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.endpoint = endpoint
        self.model = model
        self.timeout_s = timeout_s
        self.session = session or requests.Session()
        self.sleep = sleep

    @staticmethod
    def key_set() -> bool:
        return bool(os.environ.get("GEMINI_API_KEY", "").strip())

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            raise GeminiKeyMissing("GEMINI_API_KEY ist nicht gesetzt.")
        # Overload (429, 503) is usually short: retry up to three times with growing pauses.
        for attempt in range(4):
            try:
                response = self.session.post(self.endpoint, json=body, timeout=self.timeout_s,
                                             headers={"x-goog-api-key": key})
            except requests.RequestException as error:
                raise GeminiError(f"Gemini nicht erreichbar ({error.__class__.__name__}).") from None
            if response.status_code == 200:
                return response.json()
            if response.status_code in (429, 503) and attempt < 3:
                wait = 30 * (attempt + 1)
                print(f"  Gemini HTTP {response.status_code}, neuer Versuch in {wait} s")
                self.sleep(wait)
                continue
            detail = response.text[:800].replace(key, "***")
            raise GeminiError(f"Gemini HTTP {response.status_code}: {detail}")
        raise GeminiError("Gemini antwortet nach mehreren Versuchen nicht.")

    def generate(self, prompt: str, refs: list[Path], ratio: str = "1:1", image_size: str = "1K") -> bytes:
        """One image as PNG bytes."""
        items: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for path in refs:
            items.append({"type": "image", "mime_type": mime_for(path),
                          "data": base64.b64encode(path.read_bytes()).decode()})
        body = {
            "model": self.model,
            "input": items,
            "response_format": {"type": "image", "mime_type": "image/jpeg", "aspect_ratio": ratio,
                                "image_size": image_size},
        }
        answer = self._post(body)
        blocks = find_blocks(answer, "image")
        if not blocks:
            raise GeminiError("Kein Bild in der Gemini-Antwort (Inhalt abgelehnt?).")
        with Image.open(io.BytesIO(base64.b64decode(blocks[-1]["data"]))) as image:
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="PNG")
        return buffer.getvalue()
