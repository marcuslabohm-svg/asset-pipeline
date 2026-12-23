# CLAUDE.md – asset-pipeline

Dieses Repo ist ein Werkzeug, kein Spiel. Es erzeugt Bild-Assets für zwei Godot-4-Spiele
(Comic Kitchen, Idle Space Cowboy). Die Spiele-Repos rufen es auf. Code und Regeln sind für
KI-Agenten optimiert. Code-Bezeichner auf Englisch, Doku und Meldungen an Marcus auf Deutsch.

## Arbeitsweise

- Jeder Meilenstein unten ist ein eigener Pull Request. Nach jedem PR Bescheid geben;
  Marcus reviewt und merged selbst. Nicht direkt auf `main` pushen.
- Dateien nicht nur wegen Zeilengrenzen aufteilen. Ein Modul pro Verantwortung reicht.
- Abhängigkeiten minimal halten: `requests`, `Pillow` (Gemini wird direkt per HTTP angesprochen). Kein Framework.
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
     (Apache 2.0), BiRefNet (MIT), Qwen-Image (Apache 2.0), für Bild zu 3D TRELLIS.2 und Pixal3D (MIT)
     sowie DINOv3 (eigene Lizenz von Meta: kommerziell erlaubt, ohne Gebühr, Ergebnisse gehören uns;
     Nutzung heißt Zustimmung, kalifornisches Recht, Freistellung von Meta, kein militärischer Einsatz.
     Von Marcus am 2026-12-21 angenommen).
   - Nicht erlaubt: Flux.1 Dev, RMBG-2.0 (nur nicht-kommerziell), LoRAs ohne geprüfte Lizenz.
4. **Geheimnisse** nur aus Umgebungsvariablen (`GEMINI_API_KEY`). Nie in Dateien, Logs oder Commits.
5. **Kandidaten nie ins Spiele-Repo committen**, nur übernommene Assets.
6. **Keine Metadaten in den Spielen.** ComfyUI schreibt Prompt und Workflow als Text-Chunks in jede PNG.
   `strip_metadata` (`pipeline/metadata.py`) ist immer der letzte Schritt vor dem Export: Bild nur aus den
   Pixeldaten neu aufbauen (gleicher Modus, Alpha und Palette bleiben), ohne pnginfo/EXIF/XMP/ICC speichern,
   danach die Datei neu lesen und abbrechen, wenn noch `prompt`, `workflow`, `parameters`, `exif`, `xmp`
   oder irgendein anderer Nicht-Pixel-Chunk drin ist. Die Rohbilder mit Metadaten bleiben in
   `assets_gen/candidates/` (nie im Git, mit `.gdignore`). Wer ein Bild an der Pipeline vorbei ins Spiel
   bringt, prüft es vorher: `python -m pipeline.metadata <ordner> [--fix]`.

## Verzeichnisstruktur (Ziel)

```
gen_asset.py              CLI: check | one | batch | accept | redo
pipeline/
  config.py               liest config.json + Umgebungsvariablen
  comfy.py                ComfyUI-HTTP-Client
  gemini.py               Gemini-Backend (Code aus dem Comic-Kitchen-Repo übernehmen)
  post.py                 Nachbearbeitung mit Pillow
  requests_file.py        liest/schreibt assets_gen/requests.json eines Spiele-Repos
  batch.py                Wunsch -> Job (gemeinsam für one und batch), batch-Ablauf
  metadata.py             strip_metadata, Prüfung auf Metadaten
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
- `IN_IMAGE` in einem Workflow mit `IN_PROMPT` heißt: Er zeichnet eine Bildvorlage neu (img2img). Dann muss der
  Node `IN_SEED` den Eingang `denoise` haben; dorthin geht die Stärke (`strength`).
- Werte setzen: Prompt-Text, Seed, Breite/Höhe. Referenzbild vorher per `POST /upload/image` hochladen.
- Die Bildvorlage wird vor dem Hochladen auf Weiß gelegt (`on_white`): Der VAE kennt keine Transparenz.
- `POST /prompt` mit `{"prompt": workflow, "client_id": uuid}` -> `prompt_id`.
- `GET /history/{prompt_id}` pollen (1 s Abstand, Timeout aus der Config), dann
  Bilder des `OUT_IMAGE`-Nodes per `GET /view?filename=…&subfolder=…&type=output` laden.
- `check`: `GET /system_stats` (erreichbar? GPU?), `GET /object_info` (fehlende Node-Typen erkennen).
- Varianten: gleicher Prompt, Seeds `seed, seed+1, …`. Ohne `--seed` zufälligen Start-Seed wählen und loggen.

## Gemini-Backend (`pipeline/gemini.py`)

- Bestehenden Gemini-Bildcode aus dem Comic-Kitchen-Repo übernehmen (dort liegt der Schlüssel als
  GitHub-Secret; lokal kommt er aus `GEMINI_API_KEY`).
- Referenzbilder unterstützen (für Figuren-Konsistenz): `--ref <png>` mehrfach erlaubt.
- Gemini liefert keinen sauberen Alpha-Kanal: Prompt um „auf einfarbig weißem Hintergrund“ ergänzen,
  danach durch `workflows/remove_bg.json` schicken, falls ComfyUI läuft. Läuft es nicht: Bild als
  `needs_bg_removal` loggen und Kandidat trotzdem speichern; `accept` stellt dann nachträglich frei.
- Gemini kennt keine Seeds: `redo` lehnt Gemini-Assets ab (nicht reproduzierbar, jeder Versuch kostet).

## Nachbearbeitung (`pipeline/post.py`)

Reihenfolge für Assets mit `transparent: true`:
1. RGBA erzwingen. Löcher schließen: transparent bleibt nur, was fast weiß (oder schon transparent)
   ist und mit dem Bildrand zusammenhängt. Freistell-Modelle stanzen sonst Löcher in Münzen und Ringe.
2. Fast transparente Randpixel (Alpha < 8) auf 0 setzen, gegen Halos.
3. Auf den sichtbaren Inhalt zuschneiden, dann mit `padding_pct` aus dem Stil gleichmäßig auffüllen.
4. Auf Zielgröße skalieren (LANCZOS), Seitenverhältnis halten, zentrieren.
5. Als PNG speichern, dann `strip_metadata` (speichert mit `optimize=True` neu und prüft).

Hintergründe (`transparent: false`): nur auf Zielgröße skalieren/zuschneiden (Mitte), danach ebenfalls `strip_metadata`.
Generiert wird in der nativen Modellgröße (Z-Image/SDXL/Flux: 1024 px Kante), erst danach skaliert.
Ein Wunsch kann mit `gen_size` eine andere Zeichengröße verlangen (Bilder über den ganzen Bildschirm).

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

- Pflicht: `id`, `prompt`. Alles andere hat Standardwerte: `size` und `workflow` aus dem Stil,
  `variants` 4, `backend` local, `transparent` aus dem Workflow. `refs` sind relativ zum Spiele-Repo.
  Optional `seed` (nur lokal) und `kind` (Asset-Art, z. B. `character`).
- `refs` lokal: genau ein Bild als Vorlage, gezeichnet mit `zimage_ref_transparent` oder (bei
  `"transparent": false`) `zimage_ref_opaque`. Mehrere Bilder setzt das Spiele-Repo vorher zu einem zusammen.
  Optional `strength` (über 0 bis 1): Anteil, der neu gezeichnet wird; Standard ist `denoise` im Workflow.
  Optional `gen_size` (nur lokal, z. B. `"1008x2240"`): Größe, in der ComfyUI zeichnet; durch 16 teilbar.
  Die Vorlage liegt im Spiele-Repo unter `assets_gen/refs/` und wird committet, `redo` braucht sie.
  Der Referenz-Satz des Stils gilt nur für Gemini: Der Text-Encoder von Z-Image sieht das Bild nicht.
- `status`: `open` -> `generated` (Kandidaten liegen bereit) -> `accepted` / `rejected`.
- `backend`: `local` (Standard) oder `gemini`. Regeln, wann was, stehen im Stil des Spiels.
  Steht `kind` in `gemini_for` des Stils, der Wunsch sagt aber `local`, gibt `batch` nur einen
  Hinweis aus und bleibt lokal (kein stiller Wechsel).
- Ein Wunsch verhält sich genau wie derselbe `one`-Aufruf (gemeinsame Prüfung in `pipeline/batch.py`).
- `batch` prüft zuerst alle offenen Wünsche. Ungültige landen als Fehler in der Zusammenfassung,
  die anderen laufen weiter. ComfyUI nicht erreichbar und lokale Wünsche offen: Abbruch mit Exit 3,
  bevor irgendetwas erzeugt wird. Reine Gemini-Läufe brauchen ComfyUI nur zum Freistellen.
- Gemini: Anzahl Bilder ausgeben, dann fragen (`--yes` überspringt; ohne Konsole = Nein).
  `--max-gemini N` nimmt ganze Wünsche in Listenreihenfolge, der Rest bleibt `open`.
- `requests.json` wird nach jedem Wunsch neu gelesen und atomar geschrieben, damit gleichzeitige
  Änderungen an anderen Wünschen erhalten bleiben.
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

`redo` liest diese Zeile und erzeugt dasselbe Bild erneut (gleicher Workflow, Seed, Prompt, Vorlage und Stärke).

## Stile (`styles/<spiel>.json`)

Felder: `prompt_prefix`, `prompt_suffix`, `negative`, `padding_pct`, `default_size`,
`default_workflow`, `gemini_for` (Liste von Asset-Arten, die immer Gemini nutzen), `notes`, optional:
- `kinds`: Asset-Art -> Baustein, z. B. `flat` (2D von vorne/der Seite), `counter` (2,5D von schräg oben),
  `icon`, `background`. Ausgewählt über `"kind"` im Wunsch oder `one --kind`.
- `transparent_suffix`: Hintergrund-Baustein für freigestellte Assets (Standard: reines Weiß, kein Schatten).
  Weiß statt Grün, weil BiRefNet freistellt und „Löcher schließen“ weißen Rand-Hintergrund erwartet.
- `reference_suffix`: Satz für Gemini-Aufträge mit Referenzbild.

Der finale Prompt ist `prompt_prefix + prompt + prompt_suffix`, danach je nach Fall der Art-Baustein,
der Referenz-Satz (nur Gemini mit `refs`) und `transparent_suffix` (nur freigestellte Assets).
Der Prompt beschreibt nur das Motiv, auf Englisch. Die Stile leiten sich aus den Prompt-Bausteinen in
`docs/Asset_Auftraege.md` der Spiele ab; ändert sich dort der Stil-Baustein, den Stil hier nachziehen.
Z-Image Turbo nutzt keinen Negativ-Prompt (`negative` wirkt nur bei Workflows mit `IN_NEGATIVE`).
Stil-Dateien pflegt Marcus; Änderungen daran nur auf Wunsch.

## CLI-Verhalten

| Befehl | Exit 0 | Fehler |
|---|---|---|
| `check` | alles bereit | 3 = ComfyUI nicht erreichbar, 4 = Workflow/Node-Titel fehlen, 5 = kein Gemini-Schlüssel (nur Warnung, wenn kein Gemini gebraucht) |
| `one` | Kandidaten gespeichert, Pfade ausgegeben | 2 = falsche Argumente |
| `batch` | Zusammenfassung: erzeugt / übersprungen / Fehler | 1 = mindestens ein Wunsch fehlerhaft (sammelt, bricht nicht ab), 2 = Wunschliste fehlt/kaputt, 3 = ComfyUI nicht erreichbar |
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

## Prüfen vor jedem PR

- `pytest` grün.
- Neue oder geänderte Bilder im Spiele-Repo: `python -m pipeline.metadata <spiele-repo>` meldet 0 mit Metadaten.
- `python gen_asset.py check` gegen das echte ComfyUI, wenn es läuft (sonst im PR vermerken).
- Ab Meilenstein 2: ein echtes Testbild erzeugen und den Pfad im PR nennen.
