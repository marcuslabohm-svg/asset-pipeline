"""accept (candidate -> final asset + log line) and redo (log line -> same image again)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageChops

from . import log
from .comfy import ComfyClient, apply_inputs, load_workflow, TITLE_OUT
from .generate import candidates_dir
from .post import process_file
from .styles import parse_size


class AdoptError(Exception):
    def __init__(self, message: str, exit_code: int):
        super().__init__(message)
        self.exit_code = exit_code


EXIT_BAD_ARGS = 2
EXIT_NO_VARIANT = 6
EXIT_NOT_IN_LOG = 7


def resolve_out(repo: Path, out: str) -> Path:
    """Final path inside the game repo; refuses paths that leave the repo."""
    target = (repo / out).resolve()
    if repo.resolve() not in target.parents:
        raise AdoptError(f"Zielpfad {out} liegt nicht im Spiele-Repo.", EXIT_BAD_ARGS)
    if target.suffix.lower() != ".png":
        raise AdoptError(f"Zielpfad {out} muss auf .png enden.", EXIT_BAD_ARGS)
    return target


def out_from_requests(repo: Path, asset_id: str) -> str | None:
    """`out` of the wish in assets_gen/requests.json, if there is one."""
    path = repo / "assets_gen" / "requests.json"
    if not path.exists():
        return None
    for wish in json.loads(path.read_text(encoding="utf-8")):
        if wish.get("id") == asset_id:
            return wish.get("out")
    return None


def mark_accepted(repo: Path, asset_id: str) -> bool:
    path = repo / "assets_gen" / "requests.json"
    if not path.exists():
        return False
    wishes = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for wish in wishes:
        if wish.get("id") == asset_id:
            wish["status"] = "accepted"
            changed = True
    if changed:
        path.write_text(json.dumps(wishes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return changed


@dataclass
class Accepted:
    target: Path
    entry: dict[str, Any]
    log_file: Path


def accept(repo: Path, asset_id: str, variant: int, out: str | None = None,
           remove_bg: Callable[[bytes, str], bytes] | None = None) -> Accepted:
    """remove_bg is only called for Gemini candidates that still have their white background."""
    folder = candidates_dir(asset_id, "", repo)
    meta_path = folder / "meta.json"
    if not meta_path.exists():
        raise AdoptError(f"Keine Kandidaten für {asset_id} in {folder}. Erst one/batch mit --repo ausführen.", EXIT_NO_VARIANT)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    candidate = next((c for c in meta["candidates"] if c["variant"] == variant), None)
    if candidate is None or not (folder / candidate["path"]).exists():
        found = ", ".join(str(c["variant"]) for c in meta["candidates"]) or "keine"
        raise AdoptError(f"Variante {variant} von {asset_id} gibt es nicht (vorhanden: {found}).", EXIT_NO_VARIANT)

    out = out or out_from_requests(repo, asset_id)
    if not out:
        raise AdoptError(f"Kein Zielpfad für {asset_id}: --out angeben (z. B. assets/ui/{asset_id}.png).", EXIT_BAD_ARGS)
    target = resolve_out(repo, out)
    source = folder / candidate["path"]
    if candidate.get("needs_bg_removal") and meta["transparent"]:
        if remove_bg is None:
            raise AdoptError(f"{source.name} ist noch nicht freigestellt und ComfyUI läuft nicht. Bitte ComfyUI starten.", 3)
        source.write_bytes(remove_bg(source.read_bytes(), f"{asset_id}_v{variant}.png"))
        candidate["needs_bg_removal"] = False
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    width, height = parse_size(meta["size"])
    process_file(source, target, width, height, meta["transparent"], meta.get("padding_pct", 0.0))

    entry = dict(meta)
    entry.update({
        "out": target.relative_to(repo.resolve()).as_posix(),
        "seed": candidate["seed"],
        "variant": variant,
    })
    log_file = log.append(repo, entry)
    mark_accepted(repo, asset_id)
    return Accepted(target=target, entry=entry, log_file=log_file)


@dataclass
class Redone:
    path: Path
    identical: bool | None  # None: no current asset to compare with


def same_pixels(first: Path, second: Path) -> bool:
    with Image.open(first) as a, Image.open(second) as b:
        if a.size != b.size or a.mode != b.mode:
            return False
        return ImageChops.difference(a, b).getbbox() is None


def redo(repo: Path, asset_id: str, workflows_dir: Path, client: ComfyClient, replace: bool = False,
         progress: Callable[[str], None] = print) -> Redone:
    entry = log.latest(repo, asset_id)
    if entry is None:
        raise AdoptError(f"{asset_id} steht nicht in {log.log_path(repo)}.", EXIT_NOT_IN_LOG)
    if entry.get("backend") == "gemini":
        raise AdoptError(
            "Gemini-Bilder lassen sich nicht exakt reproduzieren (keine Seeds) und jeder Versuch kostet. "
            "Bei Bedarf neu erzeugen mit: one --backend gemini, Prompt und Referenzen stehen im Log.", EXIT_BAD_ARGS)
    if entry.get("backend") != "local":
        raise AdoptError(f"Unbekanntes Backend {entry.get('backend')} im Log.", EXIT_BAD_ARGS)
    workflow_path = workflows_dir / f"{entry['workflow']}.json"
    if not workflow_path.exists():
        raise AdoptError(f"Workflow {workflow_path.name} aus dem Log fehlt.", EXIT_BAD_ARGS)
    workflow = load_workflow(workflow_path)

    progress(f"{asset_id}: Seed {entry['seed']}, {entry['workflow']}, {entry['gen_width']}x{entry['gen_height']} ...")
    prompt = apply_inputs(workflow, entry["prompt_full"], entry["seed"], entry["gen_width"], entry["gen_height"],
                          negative=entry.get("negative") or "", filename_prefix=f"asset-pipeline/redo/{asset_id}")
    raw = client.run(prompt, workflow.titles[TITLE_OUT][0])[0]

    folder = candidates_dir(asset_id, "", repo)
    folder.mkdir(parents=True, exist_ok=True)
    raw_path = folder / "redo_raw.png"
    raw_path.write_bytes(raw)
    width, height = parse_size(entry["size"])
    current = resolve_out(repo, entry["out"])
    result = folder / "redo.png"
    process_file(raw_path, result, width, height, entry["transparent"], entry.get("padding_pct") or 0.0)
    identical = same_pixels(result, current) if current.exists() else None
    if replace:
        current.parent.mkdir(parents=True, exist_ok=True)
        current.write_bytes(result.read_bytes())
        return Redone(path=current, identical=identical)
    return Redone(path=result, identical=identical)
