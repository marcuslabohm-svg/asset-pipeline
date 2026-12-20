#!/usr/bin/env python3
"""Erzeugt Bild-Assets für die Godot-Spiele. Befehle: check | one | batch | accept | redo.

Beschreibung und Regeln: README.md und CLAUDE.md in diesem Repo.
"""
from __future__ import annotations

import argparse
import sys

from pipeline.check import EXIT_OK, run_check
from pipeline.config import ConfigError, load_config

EXIT_BAD_ARGS = 2

NOT_YET = {
    "one": 2,
    "batch": 5,
    "accept": 3,
    "redo": 3,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gen_asset.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True, metavar="BEFEHL")

    check = commands.add_parser("check", help="prüft ComfyUI, Workflows und Gemini-Schlüssel")
    check.add_argument("--gemini", action="store_true", help="fehlender GEMINI_API_KEY ist ein Fehler (Exit 5)")

    for name, help_text in (
        ("one", "ein Asset erzeugen"),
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


def main(argv: list[str] | None = None) -> int:
    # Windows-Konsolen nutzen sonst oft cp1252/cp850 und zerlegen Umlaute.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return cmd_check(args)
    print(f"'{args.command}' kommt mit Meilenstein {NOT_YET[args.command]}.")
    return EXIT_BAD_ARGS


if __name__ == "__main__":
    sys.exit(main())
