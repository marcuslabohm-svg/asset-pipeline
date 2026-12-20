"""assets_gen/requests.json of a game repo: the wish list agents fill in, `batch` works through."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

STATUSES = ("open", "generated", "accepted", "rejected")


class RequestsError(Exception):
    """requests.json missing or not a list of wishes."""


def requests_path(repo: Path) -> Path:
    return repo / "assets_gen" / "requests.json"


def load(repo: Path) -> list[dict[str, Any]]:
    path = requests_path(repo)
    if not path.exists():
        raise RequestsError(f"Keine Wunschliste: {path} fehlt.")
    try:
        wishes = json.loads(path.read_text(encoding="utf-8-sig"))  # BOM: PowerShell 5.1, Notepad
    except json.JSONDecodeError as error:
        raise RequestsError(f"{path.name} ist kein gültiges JSON: {error}") from None
    if not isinstance(wishes, list) or not all(isinstance(w, dict) for w in wishes):
        raise RequestsError(f"{path.name} muss eine Liste von Wünschen sein ([{{...}}, ...]).")
    return wishes


def find(repo: Path, asset_id: str) -> dict[str, Any] | None:
    try:
        wishes = load(repo)
    except RequestsError:
        return None
    return next((w for w in wishes if w.get("id") == asset_id), None)


def set_status(repo: Path, asset_id: str, status: str) -> bool:
    """Re-reads the file before writing, so edits made meanwhile (other wishes) survive."""
    if status not in STATUSES:
        raise ValueError(f"Unbekannter Status {status}")
    path = requests_path(repo)
    if not path.exists():
        return False
    wishes = load(repo)
    changed = False
    for wish in wishes:
        if wish.get("id") == asset_id:
            wish["status"] = status
            changed = True
    if changed:
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(wishes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)  # never a half-written wish list
    return changed
