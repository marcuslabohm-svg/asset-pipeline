#!/usr/bin/env python3
"""Erzeugt Bild-Assets für die Godot-Spiele. Befehle: check | one | batch | accept | redo.

Beschreibung und Regeln: README.md und CLAUDE.md in diesem Repo.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pipeline.check import EXIT_COMFY_UNREACHABLE, EXIT_OK, EXIT_WORKFLOW, run_check
from pipeline.comfy import ComfyClient, ComfyRunError, ComfyUnreachable, WorkflowError, load_workflow
from pipeline.config import ConfigError, load_config
from pipeline.generate import Job, candidates_dir, check_id, generate_local, random_seed
from pipeline.styles import StyleError, generation_size, load_style, parse_size

EXIT_BAD_ARGS = 2
EXIT_RUN_FAILED = 1

NOT_YET = {
    "batch": 5,
    "accept": 3,
    "redo": 3,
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
    one.add_argument("--backend", choices=("local", "gemini"), default="local")
    one.add_argument("--repo", type=Path, help="Spiele-Repo: Kandidaten nach <repo>/assets_gen/candidates/<name>/")

    for name, help_text in (
        ("batch", "Wunschliste eines Spiels abarbeiten"),
        ("accept", "Variante übernehmen"),
        ("redo", "Asset aus dem Log neu erzeugen"),
    ):
        commands.add_parser(name, help=f"{help_text} (Meilenstein {NOT_YET[name]})")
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
    if args.backend == "gemini":
        print("Gemini kommt mit Meilenstein 4.")
        return EXIT_BAD_ARGS
    try:
        config = load_config()
        style = load_style(config.styles_dir, args.game)
        check_id(args.name)
        width, height = parse_size(args.size or style.default_size)
        if not 1 <= args.variants <= 16:
            raise ValueError("--variants muss zwischen 1 und 16 liegen")
        if args.repo is not None and not args.repo.is_dir():
            raise ValueError(f"--repo {args.repo} ist kein Ordner")
        workflow_name = args.workflow or style.default_workflow
        workflow_path = config.workflows_dir / f"{workflow_name}.json"
        if not workflow_path.exists():
            raise ValueError(f"Workflow {workflow_path.name} fehlt in {config.workflows_dir}")
    except (ConfigError, StyleError, ValueError) as error:
        print(f"FEHLER  {error}")
        return EXIT_BAD_ARGS

    try:
        workflow = load_workflow(workflow_path)
        problems = workflow.problems()
        if problems:
            raise WorkflowError(f"{workflow_path.name}: " + " ".join(problems))
    except WorkflowError as error:
        print(f"FEHLER  {error}")
        return EXIT_WORKFLOW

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
    )
    client = ComfyClient(config.comfyui_url, config.comfyui_timeout_s)
    folder = candidates_dir(job.id, job.game, args.repo.resolve() if args.repo else None)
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

    if result.license_unchecked:
        print("WARNUNG Lizenz eines Modells nicht geprüft, Kandidaten sind als license_unchecked markiert.")
    print(f"Fertig. Modell {result.model}, Kandidaten in {folder}:")
    for candidate in result.candidates:
        print(f"  {candidate.path}")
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
    print(f"'{args.command}' kommt mit Meilenstein {NOT_YET[args.command]}.")
    return EXIT_BAD_ARGS


if __name__ == "__main__":
    sys.exit(main())
