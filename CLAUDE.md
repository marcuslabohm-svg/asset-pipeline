# CLAUDE.md – asset-pipeline

Dieses Repo ist ein Werkzeug, kein Spiel. Es erzeugt Bild-Assets für zwei Godot-4-Spiele
(Comic Kitchen, Idle Space Cowboy). Die Spiele-Repos rufen es auf. Code und Regeln sind für
KI-Agenten optimiert. Code-Bezeichner auf Englisch, Doku und Meldungen an Marcus auf Deutsch.

## Arbeitsweise

- Jeder Meilenstein unten ist ein eigener Pull Request. Nach jedem PR Bescheid geben;
  Marcus reviewt und merged selbst. Nicht direkt auf `main` pushen.
- Dateien nicht nur wegen Zeilengrenzen aufteilen. Ein Modul pro Verantwortung reicht.
- Abhängigkeiten minimal halten: `requests`, `Pillow`, `google-genai`. Kein Framework.
- Läuft unter Windows (PowerShell und Git Bash). Pfade immer mit `pathlib`, nie mit `/` zusammenkleben.

## Feste Regeln (nicht verhandelbar)

1. **Kein stiller Wechsel zu Gemini.** Gemini nur, wenn der Aufruf oder der Wunsch es ausdrücklich
   verlangt. Ist ComfyUI nicht erreichbar: abbrechen, klare Meldung, Exit-Code 3.
2. **Vor jedem Batch mit Gemini-Bildern** Anzahl ausgeben und bestätigen lassen
   (`--yes` überspringt die Frage, für Läufe ohne Mensch). `--max-gemini N` begrenzt hart.
3. **Nur erlaubte Modelle.** Das Skript liest das Modell aus dem Workflow und vergleicht mit
   `ALLOWED_MODELS` in `pipeline/licenses.py`. Unbekanntes Modell: Warnung, Asset im Log als
   `license_unchecked` markieren.
   - Erlaubt: Z-Image Turbo/Base (Apache 2.0), SDXL Base 1.0 (OpenRAIL++), Flux.1 **Schnell**
     (Apache 2.0), BiRefNet (MIT), Qwen-Image (Apache 2.0).
   - Nicht erlaubt: Flux.1 Dev, RMBG-2.0 (nur nicht-kommerziell), LoRAs ohne geprüfte Lizenz.
   - Modellnamen aus diesen Eingängen lesen: `UNETLoader.unet_name`, `CheckpointLoaderSimple.ckpt_name`,
     `LoraLoader.lora_name`, `LoadBackgroundRemovalModel.bg_removal_name`. Vergleich per Muster,
     z. B. `z_image*`, `birefnet*`, `sd_xl_base_1.0*`, `flux1-schnell*`.
4. **Geheimnisse** nur aus Umgebungsvariablen (`GEMINI_API_KEY`). Nie in Dateien, Logs oder Commits.
5. **Kandidaten nie ins Spiele-Repo committen**, nur übernommene Assets.

## Verzeichnisstruktur (Ziel)

```
gen_asset.py              CLI: check | one | batch | accept | redo
pipeline/
  config.py               liest config.json + Umgebungsvariablen
  comfy.py                ComfyUI-HTTP-Client
  gemini.py               Gemini-Backend (Code aus dem Comic-Kitchen-Repo übernehmen)
  post.py                 Nachbearbeitung mit Pillow
  requests_file.py        liest/schreibt assets_gen/requests.json eines Spiele-Repos
  log.py                  assets_gen/log.jsonl
  licenses.py             ALLOWED_MODELS
workflows/*.json          ComfyUI-Workflows im API-Format (exportiert Marcus)
styles/<spiel>.json       Stil je Spiel
config.example.json
requirements.txt
tests/                    pytest, ComfyUI und Gemini gemockt
```

## Konfiguration

`config.json` (nicht im Git, Vorlage `config.example.json`):

```json
{
  "comfyui_url": "http://127.0.0.1:8188",
  "comfyui_timeout_s": 600,
  "gemini_model": "<Modell-ID wie im bestehenden Gemini-Code>",
  "default_workflow": "zimage_transparent"
}
```

`COMFYUI_URL` als Umgebungsvariable überschreibt `comfyui_url`.

## ComfyUI-Anbindung (`pipeline/comfy.py`)

- Workflow-JSON laden (API-Format: `{node_id: {class_type, inputs, _meta: {title}}}`).
- Nodes über `_meta.title` finden: `IN_PROMPT`, `IN_NEGATIVE`, `IN_SEED`, `IN_SIZE`, `OUT_IMAGE`,
  optional `IN_IMAGE`. Fehlt ein Pflicht-Titel: Fehlermeldung mit dem Hinweis, wie man in ComfyUI umbenennt.
- Werte setzen: Prompt-Text, Seed, Breite/Höhe. Referenzbild vorher per `POST /upload/image` hochladen.
- `POST /prompt` mit `{"prompt": workflow, "client_id": uuid}` -> `prompt_id`.
- `GET /history/{prompt_id}` pollen (1 s Abstand, Timeout aus der Config), dann
  Bilder des `OUT_IMAGE`-Nodes per `GET /view?filename=…&subfolder=…&type=output` laden.
- `check`: `GET /system_stats` (erreichbar? GPU?), `GET /object_info` (fehlende Node-Typen erkennen).
  Außerdem prüfen, ob `ROCBLAS_USE_HIPBLASLT=0` und `TORCH_BLAS_PREFER_HIPBLASLT=0` gesetzt sind
  (Windows-Benutzervariablen). Fehlen sie: deutliche Warnung mit dem `setx`-Befehl aus der README,
  denn ohne sie stürzt ComfyUI auf der RX 9070 ab.
- Port nicht fest annehmen: ComfyUI Desktop nutzt oft `8000`. Ist `comfyui_url` nicht erreichbar,
  in der Fehlermeldung auf beide üblichen Ports (8000, 8188) hinweisen.
- Erster echter Workflow: `workflows/zimage_transparent.json` (Z-Image Turbo, 8 Schritte, cfg 1,
  kein `IN_NEGATIVE`, Freistellen mit `RemoveBackground` + `InvertMask` + `JoinImageWithAlpha`).
  Den Seed in `IN_SEED` immer überschreiben, sonst erzeugt jeder Lauf dasselbe Bild.
- Varianten: gleicher Prompt, Seeds `seed, seed+1, …`. Ohne `--seed` zufälligen Start-Seed wählen und loggen.

## Gemini-Backend (`pipeline/gemini.py`)

- Bestehenden Gemini-Bildcode aus dem Comic-Kitchen-Repo übernehmen (dort liegt der Schlüssel als
  GitHub-Secret; lokal kommt er aus `GEMINI_API_KEY`).
- Referenzbilder unterstützen (für Figuren-Konsistenz): `--ref <png>` mehrfach erlaubt.
- Gemini liefert keinen sauberen Alpha-Kanal: Prompt um „auf einfarbig weißem Hintergrund“ ergänzen,
  danach durch `workflows/remove_bg.json` schicken, falls ComfyUI läuft. Läuft es nicht: Bild als
  `needs_bg_removal` loggen und Kandidat trotzdem speichern.

## Nachbearbeitung (`pipeline/post.py`)

Reihenfolge für Assets mit `transparent: true`:
1. RGBA erzwingen.
2. Fast transparente Randpixel (Alpha < 8) auf 0 setzen, gegen Halos.
3. Auf den sichtbaren Inhalt zuschneiden, dann mit `padding_pct` aus dem Stil gleichmäßig auffüllen.
4. Auf Zielgröße skalieren (LANCZOS), Seitenverhältnis halten, zentrieren.
5. Als PNG speichern, ohne `optimize`.

Hintergründe (`transparent: false`): nur auf Zielgröße skalieren/zuschneiden (Mitte).
Generiert wird in der nativen Modellgröße (Z-Image/SDXL/Flux: 1024 px Kante), erst danach skaliert.

## Wunschliste im Spiele-Repo (`assets_gen/requests.json`)

Agenten in den Spiele-Repos (auch in Cloud-Sitzungen ohne PC) tragen Wünsche ein. Generiert wird
nur auf dem PC. Format:

```json
[
  {
    "id": "fruit_banana",
    "out": "assets/fruits/fruit_banana.png",
    "prompt": "eine einzelne reife Banane",
    "size": "512x512",
    "transparent": true,
    "backend": "local",
    "workflow": "zimage_transparent",
    "variants": 4,
    "refs": [],
    "status": "open",
    "notes": "Obstschale, muss neben Apfel und Erdbeere passen"
  }
]
```

- `status`: `open` -> `generated` (Kandidaten liegen bereit) -> `accepted` / `rejected`.
- `backend`: `local` (Standard) oder `gemini`. Regeln, wann was, stehen im Stil des Spiels.
- `batch` verarbeitet nur `open`, schreibt Kandidaten nach `assets_gen/candidates/<id>/v1.png …`
  und setzt `generated`.
- `accept --id X --variant N` kopiert nach `out`, setzt `accepted`, schreibt das Log.

Im Spiele-Repo gehören dazu:
- `assets_gen/candidates/` steht in `.gitignore` und enthält eine leere `.gdignore`
  (Godot importiert den Ordner sonst).
- `assets_gen/requests.json` und `assets_gen/log.jsonl` werden committet.

## Log (`assets_gen/log.jsonl`, eine Zeile je übernommenem Asset)

```json
{"id":"fruit_banana","out":"assets/fruits/fruit_banana.png","backend":"local","workflow":"zimage_transparent","model":"z_image_turbo","seed":123456,"prompt_full":"<Stil-Präfix + Prompt>","negative":"…","size":"512x512","variant":2,"license":"Apache-2.0","created":"2026-12-19T16:00:00+01:00","pipeline_commit":"abc1234"}
```

`redo` liest diese Zeile und erzeugt dasselbe Bild erneut (gleicher Workflow, Seed, Prompt).

## Stile (`styles/<spiel>.json`)

Felder: `prompt_prefix`, `prompt_suffix`, `negative`, `padding_pct`, `default_size`,
`default_workflow`, `gemini_for` (Liste von Asset-Arten, die immer Gemini nutzen), `notes`.
Der finale Prompt ist `prompt_prefix + prompt + prompt_suffix`. Stil-Dateien pflegt Marcus;
Änderungen daran nur auf Wunsch.

## CLI-Verhalten

| Befehl | Exit 0 | Fehler |
|---|---|---|
| `check` | alles bereit | 3 = ComfyUI nicht erreichbar, 4 = Workflow/Node-Titel fehlen, 5 = kein Gemini-Schlüssel (nur Warnung, wenn kein Gemini gebraucht) |
| `one` | Kandidaten gespeichert, Pfade ausgegeben | 2 = falsche Argumente |
| `batch` | Zusammenfassung: erzeugt / übersprungen / Fehler | bricht pro Asset nicht ab, sammelt Fehler |
| `accept` | Datei kopiert, Log geschrieben | 6 = Variante existiert nicht |
| `redo` | Bild neu erzeugt | 7 = Eintrag nicht im Log |

Ausgaben kurz und auf Deutsch. Am Ende von `one`/`batch` die Kandidatenpfade auflisten, damit
Marcus sie im Explorer öffnen kann.

## Meilensteine (je ein PR)

1. **Grundgerüst + `check`**: Struktur, Config, ComfyUI-Erreichbarkeit, Workflow- und Titelprüfung, Tests.
2. **`one` lokal**: ComfyUI-Client, Varianten, Kandidaten speichern. Erst testen, wenn Marcus
   `zimage_transparent.json` exportiert hat; bis dahin mit gemocktem ComfyUI.
3. **Nachbearbeitung + Log + `accept` + `redo`**.
4. **Gemini-Backend** inkl. Referenzbilder und Freistellen über `remove_bg.json`.
5. **`batch` + Wunschliste** inkl. Gemini-Zähler und Bestätigung.
6. **Stile**: `styles/comic-kitchen.json` und `styles/idle-space-cowboy.json` aus den Spiele-Repos
   abgleichen (vorhandene Gemini-Prompts dort lesen und daraus Präfixe ableiten, Marcus vorlegen).
7. **Anbindung der Spiele-Repos**: je Spiel ein PR im Spiele-Repo mit dem Abschnitt aus
   `docs/claude-abschnitt-spiele.md`, `assets_gen/`-Ordner, `.gitignore`-Eintrag, `.gdignore`.
8. **Asset-Runner** (Ablauf mit möglichst wenig Handarbeit, siehe unten): `repos.json`,
   Befehl `contact-sheet`, `docs/runner.md` mit dem Auftrag für die geplante Aufgabe.

## Asset-Runner (Meilenstein 8)

Ziel: Marcus muss nur noch Pull Requests in den Spiele-Repos mergen oder kommentieren.

- `repos.json` (im Git) listet die Spiele-Repos mit lokalem Pfad und `--game`-Namen.
- `gen_asset.py contact-sheet --repo <pfad> --id <id>` legt alle Varianten eines Wunsches
  nummeriert nebeneinander in ein Bild (`assets_gen/candidates/<id>/sheet.png`).
- `docs/runner.md` ist der Auftrag, den eine geplante Aufgabe in der Claude-App auf Marcus' PC
  ausführt. Ablauf je Lauf:
  1. `check`; scheitert er, Lauf abbrechen und Marcus kurz Bescheid geben.
  2. Für jedes Repo aus `repos.json`: `git pull` auf `main`, offene Wünsche lesen.
     Offene PRs des Runners auf neue Kommentare prüfen (z. B. „Variante 3“ oder „neu: dunkler“)
     und umsetzen.
  3. `batch` mit `--max-gemini` aus `repos.json` (Standard 5 pro Lauf) und `--yes`.
  4. Pro Wunsch das Kontaktblatt ansehen und die Variante wählen, die Prompt und Stil am besten
     trifft (Freistellung sauber, nichts abgeschnitten, kein Text im Bild). Taugt keine: einmal
     mit neuem Seed wiederholen, danach als `rejected` mit Begründung markieren.
  5. `accept`, dann je Repo **ein** Branch `assets/<datum>` und ein PR. Im PR-Text pro Asset:
     gewählte Variante, Begründung in einem Satz, Backend, Kosten (Anzahl Gemini-Bilder).
  6. Nie direkt auf `main` pushen, nie fremde Dateien ändern.

## Prüfen vor jedem PR

- `pytest` grün.
- `python gen_asset.py check` gegen das echte ComfyUI, wenn es läuft (sonst im PR vermerken).
- Ab Meilenstein 2: ein echtes Testbild erzeugen und den Pfad im PR nennen.
