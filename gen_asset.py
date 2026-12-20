#!/usr/bin/env python3
"""Erzeugt Bild-Assets für die Godot-Spiele. Befehle: check | one | batch | accept | redo.

Beschreibung und Regeln: README.md und CLAUDE.md in diesem Repo.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pipeline import log
from pipeline.adopt import EXIT_NOT_IN_LOG, AdoptError, accept, redo
from pipeline.check import EXIT_COMFY_UNREACHABLE, EXIT_NO_GEMINI_KEY, EXIT_OK, EXIT_WORKFLOW, run_check
from pipeline.comfy import ComfyClient, ComfyRunError, ComfyUnreachable, WorkflowError, load_workflow, remove_background
from pipeline.config import ConfigError, load_config
from pipeline.gemini import GeminiClient, GeminiError
from pipeline.generate import Job, candidates_dir, check_id, gemini_prompt, generate_gemini, generate_local, random_seed
from pipeline.styles import StyleError, generation_size, load_style, parse_size

EXIT_BAD_ARGS = 2
EXIT_RUN_FAILED = 1

NOT_YET = {
    "batch": 5,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gen_asset.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True, metavar="BEFEHL")

    check = commands.add_parser("check", help="prüft ComfyUI, Workflows und Gemini-Schlüssel")
    check.add_argument("--gemini", action="store_true", help="fehlender GEMINI_API_KEY ist ein Fehler (Exit 5)")

    one = commands.add_parser("one", help="ein Asset erzeugen, mehrere Varianten")
    one.add_argument("--game", required=True, help="Stil aus styles/<game>.json, z. B. comic-kitchen")
    one.add_argument("--name", required=True, help="ID des Assets, z. B. fruit_banana")
    one.add_argument("--prompt", required=True, help="nur der Inhalt; Stil kommt aus der Stil-Datei")
    one.add_argument("--size", help="Zielgröße, z. B. 512x512 (Standard: aus dem Stil)")
    one.add_argument("--variants", type=int, default=4, help="Anzahl Varianten (Standard 4)")
    one.add_argument("--seed", type=int, help="Start-Seed; ohne: zufällig")
    one.add_argument("--workflow", help="Workflow aus workflows/ (Standard: aus dem Stil)")
    one.add_argument("--backend", choices=("local", "gemini"), default="local",
                     help="gemini kostet pro Bild und wird nur genutzt, wenn hier angegeben")
    one.add_argument("--ref", action="append", help="Referenzbild für Gemini (mehrfach erlaubt)")
    one.add_argument("--opaque", action="store_true", help="nicht freistellen (Hintergründe)")
    one.add_argument("--repo", type=Path, help="Spiele-Repo: Kandidaten nach <repo>/assets_gen/candidates/<name>/")

    acc = commands.add_parser("accept", help="Variante nachbearbeiten, an den finalen Pfad kopieren, Log schreiben")
    acc.add_argument("--repo", type=Path, required=True, help="Spiele-Repo mit assets_gen/candidates/<id>/")
    acc.add_argument("--id", required=True, dest="asset_id")
    acc.add_argument("--variant", type=int, required=True, help="Nummer der Variante (v<N>.png)")
    acc.add_argument("--out", help="Zielpfad relativ zum Repo (Standard: out aus assets_gen/requests.json)")

    re_ = commands.add_parser("redo", help="Asset aus dem Log exakt neu erzeugen")
    re_.add_argument("--repo", type=Path, required=True)
    re_.add_argument("--id", required=True, dest="asset_id")
    re_.add_argument("--replace", action="store_true", help="Ergebnis an den finalen Pfad schreiben (sonst candidates/<id>/redo.png)")

    commands.add_parser("batch", help=f"Wunschliste eines Spiels abarbeiten (Meilenstein {NOT_YET['batch']})")
    return parser


def cmd_check(args: argparse.Namespace) -> int:
    try:
        config = load_config()
    except ConfigError as error:
        print(f"FEHLER  {error}")
        return EXIT_BAD_ARGS
    report = run_check(config)
    print("\n".join(report.lines))
    code = report.exit_code(need_gemini=args.gemini)
    print("\nAlles bereit." if code == EXIT_OK else f"\nNicht bereit (Exit {code}).")
    return code


def cmd_one(args: argparse.Namespace) -> int:
    try:
        config = load_config()
        style = load_style(config.styles_dir, args.game)
        check_id(args.name)
        width, height = parse_size(args.size or style.default_size)
        if not 1 <= args.variants <= 16:
            raise ValueError("--variants muss zwischen 1 und 16 liegen")
        if args.repo is not None and not args.repo.is_dir():
            raise ValueError(f"--repo {args.repo} ist kein Ordner")
        refs = [Path(r) for r in args.ref or []]
        for ref in refs:
            if not ref.is_file():
                raise ValueError(f"Referenzbild {ref} fehlt")
        if refs and args.backend != "gemini":
            raise ValueError("--ref gibt es nur mit --backend gemini")
        workflow_name = args.workflow or ("zimage_opaque" if args.opaque else style.default_workflow)
        if args.backend == "gemini":
            workflow_name = "remove_bg"
        workflow_path = config.workflows_dir / f"{workflow_name}.json"
        if not workflow_path.exists() and args.backend == "local":
            raise ValueError(f"Workflow {workflow_path.name} fehlt in {config.workflows_dir}")
    except (ConfigError, StyleError, ValueError) as error:
        print(f"FEHLER  {error}")
        return EXIT_BAD_ARGS

    workflow = None
    if workflow_path.exists():
        try:
            workflow = load_workflow(workflow_path)
            problems = workflow.problems()
            if problems:
                raise WorkflowError(f"{workflow_path.name}: " + " ".join(problems))
        except WorkflowError as error:
            print(f"FEHLER  {error}")
            return EXIT_WORKFLOW

    client = ComfyClient(config.comfyui_url, config.comfyui_timeout_s)
    folder = candidates_dir(args.name, args.game, args.repo.resolve() if args.repo else None)
    if args.backend == "gemini":
        return one_gemini(args, config, style, width, height, refs, workflow, client, folder)

    gen_width, gen_height = generation_size(width, height)
    job = Job(
        id=args.name,
        game=args.game,
        prompt=args.prompt,
        prompt_full=style.full_prompt(args.prompt),
        negative=style.negative,
        size=f"{width}x{height}",
        gen_width=gen_width,
        gen_height=gen_height,
        workflow=workflow_name,
        variants=args.variants,
        seed=args.seed if args.seed is not None else random_seed(),
        transparent="RemoveBackground" in workflow.class_types(),
        padding_pct=style.padding_pct,
    )
    print(f"{job.id}: {job.variants} Varianten mit {workflow_name}, {gen_width}x{gen_height} -> Ziel {job.size}")
    try:
        client.system_stats()
        result = generate_local(job, workflow, client, folder)
    except ComfyUnreachable as error:
        print(f"FEHLER  {error}")
        return EXIT_COMFY_UNREACHABLE
    except ComfyRunError as error:
        print(f"FEHLER  {error}")
        return EXIT_RUN_FAILED
    return report_candidates(result, folder)


def one_gemini(args, config, style, width, height, refs, remove_bg, client, folder) -> int:
    """Gemini only because the call says so; never as a fallback."""
    if not GeminiClient.key_set():
        print("FEHLER  GEMINI_API_KEY ist nicht gesetzt. Einmalig: setx GEMINI_API_KEY \"<Schlüssel>\", dann neues Terminal.")
        return EXIT_NO_GEMINI_KEY
    transparent = not args.opaque
    job = Job(
        id=args.name,
        game=args.game,
        prompt=args.prompt,
        prompt_full=gemini_prompt(style.full_prompt(args.prompt), transparent),
        negative="",
        size=f"{width}x{height}",
        gen_width=width,
        gen_height=height,
        workflow="remove_bg" if transparent else "",
        variants=args.variants,
        seed=None,
        transparent=transparent,
        padding_pct=style.padding_pct,
        backend="gemini",
        refs=[str(r) for r in refs],
    )
    comfy = client
    if transparent:
        try:
            client.system_stats()
        except ComfyUnreachable:
            comfy = None
            print("WARNUNG ComfyUI läuft nicht: Freistellen später nötig (needs_bg_removal).")
    print(f"{job.id}: {job.variants} Gemini-Bild(er), kostenpflichtig, Modell {config.gemini_model}"
          + (f", {len(refs)} Referenzbild(er)" if refs else ""))
    gemini = GeminiClient(config.gemini_endpoint, config.gemini_model, config.gemini_timeout_s)
    try:
        result = generate_gemini(job, gemini, refs, folder, comfy, remove_bg)
    except GeminiError as error:
        print(f"FEHLER  {error}")
        return EXIT_RUN_FAILED
    except ComfyRunError as error:
        print(f"FEHLER  Freistellen: {error}")
        return EXIT_RUN_FAILED
    return report_candidates(result, folder)


def report_candidates(result, folder: Path) -> int:
    if result.license_unchecked:
        print("WARNUNG Lizenz eines Modells nicht geprüft, Kandidaten sind als license_unchecked markiert.")
    print(f"Fertig. Modell {result.model}, Kandidaten in {folder}:")
    for candidate in result.candidates:
        note = "  (noch freistellen)" if candidate.needs_bg_removal else ""
        print(f"  {candidate.path}{note}")
    return EXIT_OK


def cmd_accept(args: argparse.Namespace) -> int:
    if not args.repo.is_dir():
        print(f"FEHLER  --repo {args.repo} ist kein Ordner")
        return EXIT_BAD_ARGS
    def remove_bg(image: bytes, name: str) -> bytes:
        """Only for Gemini candidates without alpha; needs ComfyUI."""
        config = load_config()
        client = ComfyClient(config.comfyui_url, config.comfyui_timeout_s)
        client.system_stats()
        print("  Gemini-Bild wird jetzt in ComfyUI freigestellt ...")
        return remove_background(client, load_workflow(config.workflows_dir / "remove_bg.json"), image, name)

    try:
        result = accept(args.repo, args.asset_id, args.variant, args.out, remove_bg=remove_bg)
    except AdoptError as error:
        print(f"FEHLER  {error}")
        return error.exit_code
    except ComfyUnreachable as error:
        print(f"FEHLER  Freistellen nicht möglich: {error}")
        return EXIT_COMFY_UNREACHABLE
    except (ComfyRunError, WorkflowError) as error:
        print(f"FEHLER  Freistellen: {error}")
        return EXIT_RUN_FAILED
    except ValueError as error:
        print(f"FEHLER  {error}")
        return EXIT_BAD_ARGS
    entry = result.entry
    print(f"{args.asset_id} v{args.variant} übernommen -> {result.target}")
    seed = f"Seed {entry['seed']}" if entry.get("seed") is not None else "ohne Seed"
    print(f"  {entry['size']}, {seed}, {entry['model']}, Lizenz {entry['license']}")
    print(f"  Log: {result.log_file}")
    if entry["license"] == "license_unchecked":
        print("WARNUNG Lizenz nicht geprüft (license_unchecked).")
    return EXIT_OK


def cmd_redo(args: argparse.Namespace) -> int:
    if not args.repo.is_dir():
        print(f"FEHLER  --repo {args.repo} ist kein Ordner")
        return EXIT_BAD_ARGS
    try:
        if log.latest(args.repo, args.asset_id) is None:  # before ComfyUI: a typo needs no running server
            raise AdoptError(f"{args.asset_id} steht nicht in {log.log_path(args.repo)}.", EXIT_NOT_IN_LOG)
        config = load_config()
        client = ComfyClient(config.comfyui_url, config.comfyui_timeout_s)
        client.system_stats()
        result = redo(args.repo, args.asset_id, config.workflows_dir, client, replace=args.replace)
    except AdoptError as error:
        print(f"FEHLER  {error}")
        return error.exit_code
    except ComfyUnreachable as error:
        print(f"FEHLER  {error}")
        return EXIT_COMFY_UNREACHABLE
    except (ComfyRunError, WorkflowError, ConfigError, ValueError) as error:
        print(f"FEHLER  {error}")
        return EXIT_RUN_FAILED
    verdict = {True: "pixelgleich mit dem aktuellen Asset", False: "weicht vom aktuellen Asset ab",
               None: "kein aktuelles Asset zum Vergleich"}[result.identical]
    print(f"Neu erzeugt: {result.path} ({verdict})")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    # Windows-Konsolen nutzen sonst oft cp1252/cp850 und zerlegen Umlaute.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "one":
        return cmd_one(args)
    if args.command == "accept":
        return cmd_accept(args)
    if args.command == "redo":
        return cmd_redo(args)
    print(f"'{args.command}' kommt mit Meilenstein {NOT_YET[args.command]}.")
    return EXIT_BAD_ARGS


if __name__ == "__main__":
    sys.exit(main())
