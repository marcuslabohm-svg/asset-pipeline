"""From a wish (one entry of requests.json, or the arguments of `one`) to a Job, and `batch`.

build_plan validates a wish and turns it into a Job; `one` and `batch` both use it, so a wish
behaves exactly like the same `one` call. run_batch works through the open wishes of a game repo.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import requests_file
from .comfy import TITLE_PROMPT, ComfyClient, ComfyRunError, ComfyUnreachable, Workflow, WorkflowError, load_workflow
from .config import Config
from .gemini import GeminiClient, GeminiError
from .generate import Job, Result, candidates_dir, check_id, generate_gemini, generate_local, random_seed
from .styles import Style, generation_size, parse_gen_size, parse_size

EXIT_OK = 0
EXIT_RUN_FAILED = 1
EXIT_BAD_ARGS = 2
EXIT_COMFY_UNREACHABLE = 3
EXIT_WORKFLOW = 4
MAX_VARIANTS = 16
# Local workflow for a wish with a template picture: transparent? -> name
REF_WORKFLOWS = {True: "zimage_ref_transparent", False: "zimage_ref_opaque"}


class PlanError(Exception):
    def __init__(self, message: str, exit_code: int = EXIT_BAD_ARGS):
        super().__init__(message)
        self.exit_code = exit_code


@dataclass
class Plan:
    job: Job
    workflow: Workflow | None  # local: the generation workflow; gemini: remove_bg (None = not available)
    refs: list[Path] = field(default_factory=list)
    hint: str = ""             # shown, never changes what happens

    @property
    def is_gemini(self) -> bool:
        return self.job.backend == "gemini"


def _load_checked(path: Path) -> Workflow:
    try:
        workflow = load_workflow(path)
        problems = workflow.problems()
    except WorkflowError as error:
        raise PlanError(str(error), EXIT_WORKFLOW) from None
    if problems:
        raise PlanError(f"{path.name}: " + " ".join(problems), EXIT_WORKFLOW)
    return workflow


def build_plan(wish: dict[str, Any], style: Style, config: Config, ref_base: Path | None = None) -> Plan:
    """ref_base: folder relative refs are resolved against (the game repo in batch, cwd for one)."""
    asset_id = wish.get("id")
    if not isinstance(asset_id, str):
        raise PlanError("Wunsch ohne id")
    try:
        check_id(asset_id)
        width, height = parse_size(wish.get("size") or style.default_size)
        gen_size = None if wish.get("gen_size") is None else parse_gen_size(str(wish["gen_size"]))
    except ValueError as error:
        raise PlanError(str(error)) from None
    prompt = wish.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise PlanError(f"{asset_id}: prompt fehlt")
    variants = 4 if wish.get("variants") is None else wish["variants"]
    if not isinstance(variants, int) or isinstance(variants, bool) or not 1 <= variants <= MAX_VARIANTS:
        raise PlanError(f"variants muss zwischen 1 und {MAX_VARIANTS} liegen")
    backend = wish.get("backend") or "local"
    if backend not in ("local", "gemini"):
        raise PlanError(f"{asset_id}: backend '{backend}' unbekannt (local oder gemini)")
    transparent = wish.get("transparent")
    if transparent is not None and not isinstance(transparent, bool):
        raise PlanError(f"{asset_id}: transparent muss true oder false sein")
    refs = []
    for ref in wish.get("refs") or []:
        path = Path(ref) if ref_base is None or Path(ref).is_absolute() else ref_base / ref
        if not path.is_file():
            raise PlanError(f"Referenzbild {ref} fehlt")
        refs.append(path)
    if len(refs) > 1 and backend == "local":
        raise PlanError(f"{asset_id}: lokal geht genau eine Bildvorlage; mehrere Bilder vorher zu einem zusammensetzen")
    strength = wish.get("strength")
    if strength is not None:
        if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0 < strength <= 1:
            raise PlanError(f"{asset_id}: strength muss eine Zahl über 0 und höchstens 1 sein")
        if backend != "local" or not refs:
            raise PlanError(f"{asset_id}: strength gilt nur lokal mit Bildvorlage (refs)")
    if gen_size is not None and backend != "local":
        raise PlanError(f"{asset_id}: gen_size gilt nur lokal")
    seed = wish.get("seed")
    if seed is not None and (not isinstance(seed, int) or backend == "gemini"):
        raise PlanError(f"{asset_id}: seed muss eine Zahl sein und gilt nur lokal")

    kind = wish.get("kind")
    hint = ""
    if kind is not None and not isinstance(kind, str):
        raise PlanError(f"{asset_id}: kind muss ein Text sein")
    if kind and kind in style.gemini_for and backend == "local":
        hint = f"Art '{kind}' ist laut Stil für Gemini gedacht; der Wunsch sagt local, also bleibt es lokal."
    elif kind and kind not in style.kinds and kind not in style.gemini_for:
        known = ", ".join(sorted(style.kinds)) or "keine"
        hint = f"Art '{kind}' hat keinen Baustein im Stil (vorhanden: {known}); Prompt ohne Art-Baustein."

    if backend == "gemini":
        transparent = True if transparent is None else transparent
        remove_bg_path = config.workflows_dir / "remove_bg.json"
        workflow = _load_checked(remove_bg_path) if transparent and remove_bg_path.exists() else None
        job = Job(
            id=asset_id, game=style.game, prompt=prompt,
            prompt_full=style.full_prompt(prompt, transparent, kind, with_refs=bool(refs)), negative="",
            size=f"{width}x{height}", gen_width=width, gen_height=height,
            workflow="remove_bg" if transparent else "", variants=variants, seed=None,
            transparent=transparent, padding_pct=style.padding_pct, backend="gemini",
            refs=[str(r) for r in wish.get("refs") or []],
        )
        return Plan(job=job, workflow=workflow, refs=refs, hint=hint)

    if refs:
        standard = REF_WORKFLOWS[transparent is not False]
    else:
        standard = "zimage_opaque" if transparent is False else style.default_workflow
    workflow_name = wish.get("workflow") or standard
    workflow_path = config.workflows_dir / f"{workflow_name}.json"
    if not workflow_path.exists():
        raise PlanError(f"Workflow {workflow_path.name} fehlt in {config.workflows_dir}")
    workflow = _load_checked(workflow_path)
    workflow_transparent = "RemoveBackground" in workflow.class_types()
    if transparent is not None and transparent != workflow_transparent:
        raise PlanError(f"{asset_id}: transparent={str(transparent).lower()} passt nicht zu Workflow {workflow_name}")
    if TITLE_PROMPT not in workflow.titles:
        raise PlanError(f"{asset_id}: Workflow {workflow_name} erzeugt kein neues Bild ({TITLE_PROMPT} fehlt)")
    if workflow.takes_image != bool(refs):
        raise PlanError(f"{asset_id}: Workflow {workflow_name} "
                        + ("nimmt keine Bildvorlage (IN_IMAGE fehlt)" if refs else "braucht eine Bildvorlage (refs)"))
    if refs and strength is None:
        strength = workflow.strength
    gen_width, gen_height = gen_size or generation_size(width, height)
    job = Job(  # no reference block in the prompt: the text encoder does not see the picture
        id=asset_id, game=style.game, prompt=prompt, prompt_full=style.full_prompt(prompt, workflow_transparent, kind),
        negative=style.negative, size=f"{width}x{height}", gen_width=gen_width, gen_height=gen_height,
        workflow=workflow_name, variants=variants, seed=seed if seed is not None else random_seed(),
        transparent=workflow_transparent, padding_pct=style.padding_pct,
        refs=[str(r) for r in wish.get("refs") or []], strength=strength,
    )
    return Plan(job=job, workflow=workflow, refs=refs, hint=hint)


def execute(plan: Plan, folder: Path, comfy: ComfyClient | None, gemini: GeminiClient | None,
            progress: Callable[[str], None] = print) -> Result:
    if plan.is_gemini:
        assert gemini is not None
        return generate_gemini(plan.job, gemini, plan.refs, folder, comfy, plan.workflow, progress)
    assert comfy is not None and plan.workflow is not None
    return generate_local(plan.job, plan.workflow, comfy, folder, progress, template=next(iter(plan.refs), None))


def describe(plan: Plan) -> str:
    job = plan.job
    if plan.is_gemini:
        refs = f", {len(plan.refs)} Referenzbild(er)" if plan.refs else ""
        return f"{job.id}: {job.variants} Gemini-Bild(er), kostenpflichtig, Ziel {job.size}{refs}"
    count = "1 Variante" if job.variants == 1 else f"{job.variants} Varianten"
    template = f", Vorlage {plan.refs[0].name} (Stärke {job.strength:g})" if plan.refs else ""
    return f"{job.id}: {count} mit {job.workflow}, {job.gen_width}x{job.gen_height} -> Ziel {job.size}{template}"


@dataclass
class BatchSummary:
    generated: list[tuple[str, Path]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    gemini_images: int = 0
    aborted: str = ""

    @property
    def exit_code(self) -> int:
        if self.aborted:
            return EXIT_COMFY_UNREACHABLE
        return EXIT_RUN_FAILED if self.failed else EXIT_OK


def gemini_budget(plans: list[Plan], max_gemini: int | None) -> tuple[list[Plan], list[Plan]]:
    """Hard limit on Gemini images: whole wishes in list order until the next one would exceed it."""
    allowed, over, used = [], [], 0
    for plan in plans:
        if max_gemini is not None and used + plan.job.variants > max_gemini:
            over.append(plan)
        else:
            allowed.append(plan)
            used += plan.job.variants
    return allowed, over


def run_batch(
    repo: Path,
    style: Style,
    config: Config,
    comfy: ComfyClient,
    gemini: GeminiClient,
    confirm: Callable[[str], bool],
    yes: bool = False,
    max_gemini: int | None = None,
    only: list[str] | None = None,
    dry_run: bool = False,
    progress: Callable[[str], None] = print,
) -> BatchSummary:
    """Never switches a wish to Gemini. Errors of one wish are collected; ComfyUI down stops it all."""
    summary = BatchSummary()
    wishes = requests_file.load(repo)
    open_wishes = [w for w in wishes if (w.get("status") or "open") == "open"]
    if only:
        unknown = sorted(set(only) - {w.get("id") for w in wishes})
        for asset_id in unknown:
            summary.failed.append((asset_id, "steht nicht in der Wunschliste"))
        open_wishes = [w for w in open_wishes if w.get("id") in only]

    plans: list[Plan] = []
    seen: set[str] = set()
    for wish in open_wishes:
        label = str(wish.get("id") or "?")
        if label in seen:
            summary.failed.append((label, "id kommt mehrfach in der Wunschliste vor"))
            continue
        seen.add(label)
        try:
            plan = build_plan(wish, style, config, ref_base=repo)
        except PlanError as error:
            summary.failed.append((label, str(error)))
            continue
        if not wish.get("out"):
            progress(f"HINWEIS {label}: kein out im Wunsch, accept braucht dann --out.")
        if plan.hint:
            progress(f"HINWEIS {plan.hint}")
        plans.append(plan)

    if not plans:
        progress("Keine offenen Wünsche." if not summary.failed else "Keine gültigen offenen Wünsche.")
        return summary

    local = [p for p in plans if not p.is_gemini]
    gemini_plans = [p for p in plans if p.is_gemini]
    progress(f"{len(plans)} offene Wünsche: {len(local)} lokal, {len(gemini_plans)} Gemini.")
    for plan in plans:
        progress(f"  {describe(plan)}")

    comfy_ok = True
    try:
        comfy.system_stats()
    except ComfyUnreachable as error:
        comfy_ok = False
        if local and not dry_run:
            summary.aborted = str(error)  # rule 1: stop, no switch to Gemini
            return summary

    if gemini_plans:
        if not GeminiClient.key_set():
            for plan in gemini_plans:
                summary.failed.append((plan.job.id, "GEMINI_API_KEY ist nicht gesetzt"))
            gemini_plans = []
        allowed, over = gemini_budget(gemini_plans, max_gemini)
        for plan in over:
            summary.skipped.append((plan.job.id, f"über --max-gemini {max_gemini}"))
        count = sum(p.job.variants for p in allowed)
        if allowed:
            progress(f"Gemini: {count} Bild(er) für {len(allowed)} Wunsch/Wünsche, kostenpflichtig "
                     f"(Modell {config.gemini_model}).")
            if not comfy_ok:
                progress("WARNUNG ComfyUI läuft nicht: Gemini-Bilder bleiben weiß (needs_bg_removal).")
        if allowed and not dry_run and not yes and not confirm(f"{count} Gemini-Bild(er) erzeugen?"):
            for plan in allowed:
                summary.skipped.append((plan.job.id, "Gemini nicht bestätigt"))
            allowed = []
        gemini_plans = allowed

    if dry_run:
        progress("Probelauf: nichts erzeugt.")
        return summary

    run_ids = {p.job.id for p in local + gemini_plans}
    for plan in plans:
        if plan.job.id not in run_ids:
            continue
        progress(describe(plan))
        folder = candidates_dir(plan.job.id, style.game, repo)
        try:
            execute(plan, folder, comfy if comfy_ok else None, gemini, progress)
        except ComfyUnreachable as error:
            summary.aborted = str(error)
            return summary
        except (ComfyRunError, GeminiError) as error:
            summary.failed.append((plan.job.id, str(error)))
            continue
        if plan.is_gemini:
            summary.gemini_images += plan.job.variants
        requests_file.set_status(repo, plan.job.id, "generated")
        summary.generated.append((plan.job.id, folder))
    return summary
