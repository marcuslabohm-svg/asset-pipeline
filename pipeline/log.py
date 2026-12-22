"""assets_gen/log.jsonl in a game repo: one line per accepted asset."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LOG_FIELDS = (
    "id", "out", "backend", "workflow", "model", "seed", "prompt_full", "negative", "size", "variant",
    "license", "created", "pipeline_commit",
    # needed by redo to rebuild the exact image:
    "gen_width", "gen_height", "transparent", "padding_pct",
    # reference images used (local: the template picture) and how much of the template was redrawn
    "refs", "strength",
)


def log_path(repo: Path) -> Path:
    return repo / "assets_gen" / "log.jsonl"


def append(repo: Path, entry: dict[str, Any]) -> Path:
    path = log_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({key: entry.get(key) for key in LOG_FIELDS}, ensure_ascii=False)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
    return path


def read_all(repo: Path) -> list[dict[str, Any]]:
    path = log_path(repo)
    if not path.exists():
        return []
    entries = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise ValueError(f"{path.name} Zeile {number} ist kein gültiges JSON: {error}") from None
    return entries


def latest(repo: Path, asset_id: str) -> dict[str, Any] | None:
    """The newest log line for an asset (an asset can be accepted several times)."""
    matches = [entry for entry in read_all(repo) if entry.get("id") == asset_id]
    return matches[-1] if matches else None
