#!/usr/bin/env python3
"""Erzeugt Bild-Assets für die Godot-Spiele. Befehle: check | one | batch | accept | redo.

Beschreibung und Regeln: README.md und CLAUDE.md in diesem Repo.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pipeline import log, requests_file
from pipeline.adopt import EXIT_NOT_IN_LOG, AdoptError, accept, redo
from pipeline.check import EXIT_COMFY_UNREACHABLE, EXIT_NO_GEMINI_KEY, EXIT_OK, EXIT_WORKFLOW, run_check
from pipeline.comfy import ComfyClient, ComfyRunError, ComfyUnreachable, WorkflowError, load_workflow, remove_background
from pipeline.config import ConfigError, load_config
from pipeline.gemini import GeminiClient, GeminiError
from pipeline.batch import PlanError, build_plan, describe, execute, run_batch
from pipeline.generate import candidates_dir
from pipeline.styles import StyleError, load_style

EXIT_BAD_ARGS = 2
EXIT_RUN_FAILED = 1
NO_KEY = "FEHLER  GEMINI_API_KEY ist nicht gesetzt. Einmalig: setx GEMINI_API_KEY \"<Schlüssel>\", dann neues Terminal."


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
    one.add_argument("--gen-size", help="lokal: Größe, in der ComfyUI zeichnet, z. B. 1008x2240 (Standard: lange Kante 1024)")
    one.add_argument("--variants", type=int, default=4, help="Anzahl Varianten (Standard 4)")
    one.add_argument("--seed", type=int, help="Start-Seed; ohne: zufällig")
    one.add_argument("--workflow", help="Workflow aus workflows/ (Standard: aus dem Stil)")
    one.add_argument("--backend", choices=("local", "gemini"), default="local",
                     help="gemini kostet pro Bild und wird nur genutzt, wenn hier angegeben")
    one.add_argument("--ref", action="append",
                     help="Referenzbild: lokal genau eines als Bildvorlage, für Gemini mehrfach erlaubt")
    one.add_argument("--strength", type=float, metavar="0..1",
                     help="lokal mit --ref: wie stark die Vorlage verändert wird (klein = nah an der Vorlage)")
    one.add_argument("--opaque", action="store_true", help="nicht freistellen (Hintergründe)")
    one.add_argument("--kind", help="Asset-Art, z. B. icon oder flat: fügt den Baustein aus dem Stil an")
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

    bat = commands.add_parser("batch", help="offene Wünsche aus assets_gen/requests.json eines Spiele-Repos erzeugen")
    bat.add_argument("--game", required=True, help="Stil aus styles/<game>.json")
    bat.add_argument("--repo", type=Path, required=True, help="Spiele-Repo mit assets_gen/requests.json")
    bat.add_argument("--only", action="append", metavar="ID", help="nur diesen Wunsch (mehrfach erlaubt)")
    bat.add_argument("--yes", action="store_true", help="Gemini-Bilder ohne Rückfrage erzeugen (Läufe ohne Mensch)")
    bat.add_argument("--max-gemini", type=int, metavar="N", help="höchstens N Gemini-Bilder, der Rest bleibt offen")
    bat.add_argument("--dry-run", action="store_true", help="nur zeigen, was erzeugt würde")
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
    wish = {
        "id": args.name, "prompt": args.prompt, "size": args.size, "variants": args.variants,
        "seed": args.seed, "workflow": args.workflow, "backend": args.backend, "refs": args.ref or [],
        "transparent": False if args.opaque else None, "kind": args.kind, "strength": args.strength,
        "gen_size": args.gen_size,
    }
    try:
        config = load_config()
        style = load_style(config.styles_dir, args.game)
        if args.repo is not None and not args.repo.is_dir():
            raise ValueError(f"--repo {args.repo} ist kein Ordner")
        plan = build_plan(wish, style, config)
    except (ConfigError, StyleError, ValueError) as error:
        print(f"FEHLER  {error}")
        return EXIT_BAD_ARGS
    except PlanError as error:
        print(f"FEHLER  {error}")
        return error.exit_code

    client = ComfyClient(config.comfyui_url, config.comfyui_timeout_s)
    folder = candidates_dir(args.name, args.game, args.repo.resolve() if args.repo else None)
    gemini = None
    if plan.is_gemini:
        # Gemini only because the call says so; never as a fallback.
        if not GeminiClient.key_set():
            print(NO_KEY)
            return EXIT_NO_GEMINI_KEY
        gemini = GeminiClient(config.gemini_endpoint, config.gemini_model, config.gemini_timeout_s)
    print(describe(plan) + (f", Modell {config.gemini_model}" if plan.is_gemini else ""))
    try:
        client.system_stats()
    except ComfyUnreachable as error:
        if not plan.is_gemini:
            print(f"FEHLER  {error}")
            return EXIT_COMFY_UNREACHABLE
        client = None
        if plan.job.transparent:
            print("WARNUNG ComfyUI läuft nicht: Freistellen später nötig (needs_bg_removal).")
    try:
        result = execute(plan, folder, client, gemini)
    except ComfyUnreachable as error:
        print(f"FEHLER  {error}")
        return EXIT_COMFY_UNREACHABLE
    except GeminiError as error:
        print(f"FEHLER  {error}")
        return EXIT_RUN_FAILED
    except ComfyRunError as error:
        print(f"FEHLER  {error}")
        return EXIT_RUN_FAILED
    return report_candidates(result, folder)


def ask(question: str) -> bool:
    """Interactive yes/no; without a console (cloud, CI) the answer is no."""
    try:
        return input(f"{question} [j/N] ").strip().lower() in ("j", "ja", "y", "yes")
    except EOFError:
        print("(keine Eingabe möglich: nein. Ohne Rückfrage mit --yes)")
        return False


def cmd_batch(args: argparse.Namespace) -> int:
    try:
        config = load_config()
        style = load_style(config.styles_dir, args.game)
        if not args.repo.is_dir():
            raise ValueError(f"--repo {args.repo} ist kein Ordner")
        if args.max_gemini is not None and args.max_gemini < 0:
            raise ValueError("--max-gemini darf nicht negativ sein")
        repo = args.repo.resolve()
        requests_file.load(repo)
    except (ConfigError, StyleError, ValueError, requests_file.RequestsError) as error:
        print(f"FEHLER  {error}")
        return EXIT_BAD_ARGS
    comfy = ComfyClient(config.comfyui_url, config.comfyui_timeout_s)
    gemini = GeminiClient(config.gemini_endpoint, config.gemini_model, config.gemini_timeout_s)
    summary = run_batch(repo, style, config, comfy, gemini, confirm=ask, yes=args.yes,
                        max_gemini=args.max_gemini, only=args.only, dry_run=args.dry_run)
    if summary.aborted:
        print(f"FEHLER  {summary.aborted}")
        print("Abgebrochen, nichts auf Gemini umgestellt. ComfyUI starten und batch erneut ausführen.")
        return summary.exit_code
    print(f"\nErzeugt: {len(summary.generated)}, übersprungen: {len(summary.skipped)}, Fehler: {len(summary.failed)}"
          + (f", Gemini-Bilder: {summary.gemini_images}" if summary.gemini_images else ""))
    for asset_id, folder in summary.generated:
        print(f"  OK      {asset_id}: {folder}")
    for asset_id, reason in summary.skipped:
        print(f"  SKIP    {asset_id}: {reason}")
    for asset_id, reason in summary.failed:
        print(f"  FEHLER  {asset_id}: {reason}")
    if summary.generated:
        print("Auswählen und übernehmen: gen_asset.py accept --repo <repo> --id <id> --variant <n>")
    return summary.exit_code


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
    return cmd_batch(args)


if __name__ == "__main__":
    sys.exit(main())
