"""Generation of one asset in several variants, saved as candidates: locally (ComfyUI) or via Gemini."""
from __future__ import annotations

import datetime
import json
import random
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .comfy import TITLE_OUT, ComfyClient, ComfyRunError, ComfyUnreachable, Workflow, apply_inputs, remove_background
from .config import REPO_ROOT
from .gemini import GeminiClient, aspect_ratio
from .licenses import classify
from .post import on_white

# Loader nodes whose model file is "the" model of a workflow (for the log).
MAIN_MODEL_LOADERS = ("UNETLoader", "CheckpointLoaderSimple", "UnetLoaderGGUF", "DiffusionModelLoader")

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_\-]*$")


@dataclass
class Job:
    id: str
    game: str
    prompt: str          # as given, content only
    prompt_full: str     # style prefix + prompt + suffix
    negative: str
    size: str            # target size, e.g. "512x512"
    gen_width: int
    gen_height: int
    workflow: str
    variants: int
    seed: int | None     # start seed, variants use seed, seed+1, ... (None for Gemini: no seeds)
    transparent: bool
    padding_pct: float = 0.0  # from the style, used when the candidate is accepted
    backend: str = "local"    # "local" | "gemini"
    refs: list[str] = field(default_factory=list)  # reference images (local: one template), as given
    strength: float | None = None  # local with template: share that is redrawn (0 keep, 1 ignore)


@dataclass
class Candidate:
    variant: int
    seed: int | None
    path: str
    needs_bg_removal: bool = False


@dataclass
class Result:
    job: Job
    model: str
    license: str
    license_unchecked: bool
    candidates: list[Candidate] = field(default_factory=list)
    folder: Path | None = None


def check_id(asset_id: str) -> None:
    if not ID_PATTERN.match(asset_id):
        raise ValueError(f"Name '{asset_id}' ungültig: nur Kleinbuchstaben, Ziffern, _ und -")


def random_seed() -> int:
    return random.randrange(1, 2**48)


def model_info(workflow: Workflow) -> tuple[str, str, bool]:
    """(main model, licenses of all model files, any file unchecked?)"""
    files = workflow.model_files()
    verdicts = [classify(filename) for _, _, filename in files]
    main = next((classify(f).model or f for cls, _, f in files if cls in MAIN_MODEL_LOADERS), "")
    licenses = sorted({v.license for v in verdicts if v.license})
    unchecked = any(v.status != "allowed" for v in verdicts)
    return main or "unbekannt", ", ".join(licenses), unchecked


def candidates_dir(asset_id: str, game: str, repo: Path | None) -> Path:
    if repo is not None:
        return repo / "assets_gen" / "candidates" / asset_id
    return REPO_ROOT / "output" / game / asset_id


def prepare_folder(folder: Path) -> None:
    """Create the candidates folder; in a game repo also candidates/.gdignore so Godot skips the
    raw images (they still carry ComfyUI metadata and never belong in the game)."""
    folder.mkdir(parents=True, exist_ok=True)
    if folder.parent.name == "candidates" and folder.parent.parent.name == "assets_gen":
        (folder.parent / ".gdignore").touch()
    for old in folder.glob("v*.png"):  # never mix candidates of two runs
        old.unlink()


def pipeline_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=10, check=True
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def upload_template(client: ComfyClient, path: Path, asset_id: str) -> str:
    """Sends the template picture of a job to ComfyUI; returns the name IN_IMAGE needs."""
    try:
        picture = on_white(path)
    except OSError:
        raise ComfyRunError(f"Bildvorlage {path.name} ist kein lesbares Bild.") from None
    return client.upload_image(picture, f"{asset_id}_ref.png")


def generate_local(job: Job, workflow: Workflow, client: ComfyClient, folder: Path,
                   progress: Callable[[str], None] = print, template: Path | None = None) -> Result:
    """template: picture to start from, for workflows with IN_IMAGE."""
    model, licenses, unchecked = model_info(workflow)
    result = Result(job=job, model=model, license=licenses, license_unchecked=unchecked, folder=folder)
    prepare_folder(folder)
    output_node = workflow.titles[TITLE_OUT][0]
    image_name = upload_template(client, template, job.id) if template else ""
    for index in range(job.variants):
        seed = job.seed + index
        progress(f"  Variante {index + 1}/{job.variants} (Seed {seed}) ...")
        prompt = apply_inputs(
            workflow, job.prompt_full, seed, job.gen_width, job.gen_height,
            negative=job.negative, filename_prefix=f"asset-pipeline/{job.game}/{job.id}",
            image=image_name, strength=job.strength,
        )
        image = client.run(prompt, output_node)[0]
        path = folder / f"v{index + 1}.png"
        path.write_bytes(image)
        result.candidates.append(Candidate(variant=index + 1, seed=seed, path=str(path)))
    write_meta(result)
    return result


GEMINI_LICENSE = "Gemini-API (Google-Nutzungsbedingungen)"


def generate_gemini(job: Job, gemini: GeminiClient, ref_paths: list[Path], folder: Path,
                    comfy: ComfyClient | None, remove_bg: Workflow | None,
                    progress: Callable[[str], None] = print) -> Result:
    """Gemini variants. Transparent assets go through remove_bg in ComfyUI if it runs; otherwise
    the white-background image is kept and marked needs_bg_removal."""
    result = Result(job=job, model=gemini.model, license=GEMINI_LICENSE, license_unchecked=False, folder=folder)
    prepare_folder(folder)
    width, height = (int(x) for x in job.size.split("x"))
    ratio = aspect_ratio(width, height)
    for index in range(job.variants):
        progress(f"  Gemini-Bild {index + 1}/{job.variants} ({ratio}) ...")
        image = gemini.generate(job.prompt_full, ref_paths, ratio)
        path = folder / f"v{index + 1}.png"
        needs_bg_removal = False
        if job.transparent:
            (folder / f"v{index + 1}_raw.png").write_bytes(image)
            try:
                if comfy is None or remove_bg is None:
                    raise ComfyUnreachable("kein ComfyUI")
                image = remove_background(comfy, remove_bg, image, f"{job.id}_v{index + 1}.png")
            except ComfyUnreachable:
                needs_bg_removal = True
                progress("  ComfyUI läuft nicht: Bild bleibt mit weißem Hintergrund (needs_bg_removal).")
        path.write_bytes(image)
        result.candidates.append(Candidate(variant=index + 1, seed=None, path=str(path), needs_bg_removal=needs_bg_removal))
    write_meta(result)
    return result


def write_meta(result: Result) -> Path:
    """meta.json next to the candidates: everything `accept` needs for the log line."""
    assert result.folder is not None
    meta = {
        **asdict(result.job),
        "model": result.model,
        "license": "license_unchecked" if result.license_unchecked else result.license,
        "candidates": [asdict(c) | {"path": Path(c.path).name} for c in result.candidates],
        "created": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "pipeline_commit": pipeline_commit(),
    }
    path = result.folder / "meta.json"
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
