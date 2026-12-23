# asset-pipeline

Erzeugt Bild-Assets für die Godot-Spiele **Comic Kitchen** und **Idle Space Cowboy**.
Einfache Assets entstehen kostenlos lokal auf dem eigenen PC (ComfyUI, AMD RX 9070, 16 GB VRAM),
auch nach einer Bildvorlage; komplexe Assets wie Figuren mit mehreren Referenzbildern über die Gemini-API.

Ein Werkzeug für beide Spiele: die Spiele-Repos rufen `gen_asset.py` auf, statt eigenen
Generierungscode zu haben.

## So arbeitet die Pipeline

```
Spiele-Repo                     asset-pipeline                     Backend
assets_gen/requests.json  --->  gen_asset.py  --- local  --->  ComfyUI (127.0.0.1:8188)
(Wunschliste der Assets)        styles/<spiel>.json            Z-Image / SDXL / Flux Schnell
                                workflows/*.json               + BiRefNet (Freistellen)
                                     |        --- gemini --->  Gemini-API (kostet pro Bild)
                                     v
                    assets_gen/candidates/  (Varianten, nicht im Git)
                    -> Auswahl -> finaler Pfad im Spiel, z. B. assets/ui/button_start.png
                    -> assets_gen/log.jsonl (Prompt, Seed, Modell, Backend je Asset)
```

## Einmalige Einrichtung (Windows)

Voraussetzungen, alle kostenlos:

| Software | Zweck |
|---|---|
| AMD Adrenalin-Treiber (aktuell) | ROCm für die RX 9070 |
| ComfyUI Desktop, AMD/ROCm-Variante | lokale Bild-Engine mit HTTP-API |
| BiRefNet-Modell in ComfyUI | Freistellen mit den eingebauten Nodes *Load Background Removal Model* und *Remove Background*, keine Erweiterung nötig |
| Python 3.12 (`winget install Python.Python.3.12`) | für `gen_asset.py` |
| Git für Windows | Repo, Bash für Claude Code |

Modelle (nur Lizenzen mit erlaubter kommerzieller Nutzung, siehe `CLAUDE.md`):
Z-Image Turbo, SDXL Base 1.0 (plus geprüfte LoRAs), Flux.1 Schnell, BiRefNet.

Schritte:

1. Repo klonen, z. B. nach `C:\Users\<du>\source\asset-pipeline`.
2. Python-Umgebung anlegen (ohne `py`-Launcher: `& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv`):
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
3. `config.example.json` nach `config.json` kopieren und Pfade prüfen (`config.json` ist nicht im Git).
4. Umgebungsvariablen setzen (einmalig, danach neues Terminal öffnen):
   ```powershell
   setx ASSET_PIPELINE_DIR "C:\Users\<du>\source\asset-pipeline"
   setx GEMINI_API_KEY "<dein Schlüssel>"
   ```
5. ComfyUI starten, dann prüfen:
   ```powershell
   .\.venv\Scripts\python gen_asset.py check
   ```
   `check` meldet: ComfyUI erreichbar (mit GPU), Workflows im API-Format, Node-Titel korrekt,
   Node-Typen und Modelldateien in ComfyUI vorhanden, Modell-Lizenzen erlaubt, Gemini-Schlüssel gesetzt.
   Exit-Codes: 0 bereit, 3 ComfyUI nicht erreichbar, 4 Workflow-Problem, 5 kein Gemini-Schlüssel
   (nur mit `check --gemini`, sonst Warnung).

### AMD RX 9070: Absturz 0xC0000005

Stürzt ComfyUI beim Generieren mit „memory access violation (0xC0000005)“ ab, liegt das an
`libhipblaslt.dll` in ROCm 7.x. Abhilfe (einmalig, danach ComfyUI komplett neu starten):

```powershell
setx ROCBLAS_USE_HIPBLASLT 0
setx TORCH_BLAS_PREFER_HIPBLASLT 0
```

## Workflows aus ComfyUI exportieren

1. In ComfyUI den Workflow bauen (z. B. Prompt -> Z-Image -> Remove Background -> Save Image).
2. Die Nodes, die das Skript befüllt, **umbenennen** (Rechtsklick -> Title):
   `IN_PROMPT`, `IN_NEGATIVE` (falls vorhanden), `IN_SEED`, `IN_SIZE`, `OUT_IMAGE`.
   Für Workflows mit Bildvorlage zusätzlich `IN_IMAGE` (*Load Image*); `IN_SIZE` ist dort der Node
   *Upscale Image*, und der Sampler `IN_SEED` braucht den Eingang `denoise` (Stärke).
3. Menü -> Workflow -> **Export (API)** und als `workflows/<name>.json` speichern.

Workflow-Namen (die vier `zimage_*` liegen schon bei, die übrigen exportierst du bei Bedarf):

| Datei | Inhalt |
|---|---|
| `zimage_transparent.json` | Z-Image Turbo + BiRefNet, PNG mit Alpha. Standard für Icons, Items, Knöpfe |
| `zimage_opaque.json` | Z-Image Turbo ohne Freistellen. Hintergründe (abgeleitet aus `zimage_transparent.json`) |
| `zimage_ref_opaque.json` | Wie `zimage_opaque`, zeichnet aber eine Bildvorlage neu (img2img) statt bei Null anzufangen |
| `zimage_ref_transparent.json` | Dasselbe mit Freistellen |
| `sdxl_icon.json` | SDXL + Stil-LoRA + BiRefNet. Schnelle Massenware |
| `flux_schnell.json` | Flux.1 Schnell + BiRefNet. Wenn der Prompt genau eingehalten werden muss |
| `remove_bg.json` | Nur BiRefNet. Stellt fertige Bilder frei, auch Gemini-Ergebnisse |

## Benutzung

```powershell
# Ein Asset, 4 Varianten, lokal
python gen_asset.py one --game comic-kitchen --name fruit_banana `
  --prompt "eine einzelne Banane" --size 512x512 --variants 4 --backend local

# Ohne --repo landen die Kandidaten in output/<spiel>/<name>/ (nicht im Git),
# mit --repo im Spiele-Repo unter assets_gen/candidates/<name>/. Daneben liegt meta.json
# mit Prompt, Seeds, Workflow, Modell und Lizenz.

# Wunschliste eines Spiels abarbeiten: alle Wünsche mit "status": "open" aus assets_gen/requests.json.
# Erst ansehen, was passieren würde (erzeugt nichts, kostet nichts):
python gen_asset.py batch --game comic-kitchen --repo C:\Users\<du>\source\comic-kitchen --dry-run
python gen_asset.py batch --game comic-kitchen --repo C:\Users\<du>\source\comic-kitchen
# --only <id> (mehrfach) nur bestimmte Wünsche, --max-gemini N höchstens N Gemini-Bilder,
# --yes ohne Rückfrage (nur für Läufe ohne Mensch). Erfolgreiche Wünsche stehen danach auf
# "generated", accept setzt "accepted". Fehlerhafte Wünsche bleiben "open" und stehen in der
# Zusammenfassung; die anderen laufen weiter.

# Variante übernehmen: freistellen/zuschneiden, auf Zielgröße skalieren, an den finalen Pfad
# schreiben und eine Zeile in assets_gen/log.jsonl anhängen. --out entfällt, wenn der Wunsch
# in assets_gen/requests.json steht.
python gen_asset.py accept --repo C:\Users\<du>\source\comic-kitchen --id fruit_banana --variant 2 `
  --out game-client/assets/art/fruits/banana.png

# Ein Asset exakt neu erzeugen (aus dem Log). Ergebnis nach assets_gen/candidates/<id>/redo.png
# mit Hinweis, ob es pixelgleich ist; --replace schreibt es an den finalen Pfad.
python gen_asset.py redo --repo C:\Users\<du>\source\comic-kitchen --id fruit_banana
```

```powershell
# Lokal nach einer Bildvorlage: Motiv, Aufbau und Farben kommen aus dem Bild, der Prompt beschreibt dasselbe Motiv.
# --strength 0.3 bleibt nah an der Vorlage, 0.7 zeichnet frei nach (ohne Angabe: Wert aus dem Workflow, 0.55).
python gen_asset.py one --game comic-kitchen-runner --name app_icon --prompt "a beaver running with a slice of cake" `
  --ref assets_gen\refs\app_icon.png --strength 0.4 --opaque --repo .
```

In der Wunschliste heißt das `"refs": ["assets_gen/refs/app_icon.png"], "strength": 0.4`. Lokal geht genau eine
Vorlage; mehrere Bilder vorher zu einem zusammensetzen. Transparente Stellen der Vorlage werden weiß.
Ist die Vorlage schon eine fertige Zeichnung, passen 0.35 bis 0.4: Ab 0.5 ändern sich Muster und Fell
(Vergleich am App-Icon des Runners). Sind mehrere Figuren im Bild, eher 0.3: Mit 0.35 bekam eine davon andere
Beine (Startbild des Runners). Kleinteile, die in der Vorlage nur halb zu sehen sind, werden zu Unsinn; besser
ganz verdecken oder weglassen.
Die Vorlage gehört ins Spiele-Repo, sonst kann `redo` das Bild nicht wiederholen.

Bilder über den ganzen Bildschirm brauchen eine größere Zeichenfläche: Ohne Angabe zeichnet ComfyUI mit 1024 px an
der langen Kante, dabei verlieren kleine Figuren ihr Gesicht. `--gen-size 1008x2240` (in der Wunschliste
`"gen_size": "1008x2240"`) zeichnet größer, mit denselben Seitenverhältnissen wie `--size`. Beide Zahlen müssen durch
16 teilbar sein, zusammen höchstens 2,4 Millionen Pixel. Das dauert etwa zweieinhalb Minuten je Bild (RX 9070).

```powershell
# Gemini (kostet pro Bild), mit Stil-Referenz; freigestellt wird in ComfyUI
python gen_asset.py one --game comic-kitchen --name obst_birne --prompt "one single ripe green pear" `
  --backend gemini --ref C:\...\strawberry.png --variants 2 --repo C:\Users\<du>\source\comic-kitchen
```

Gemini wird nie automatisch genutzt: nur mit `--backend gemini` oder `"backend": "gemini"` im Wunsch.
Läuft ComfyUI dabei nicht, bleibt das Bild mit weißem Hintergrund liegen und `accept` stellt es später frei.
`--opaque` schaltet das Freistellen ab (Hintergründe).
Ist ComfyUI nicht erreichbar, bricht das Skript ab, statt auf Gemini auszuweichen.

## Metadaten

ComfyUI schreibt Prompt und Workflow in jede PNG. Ins Spiel kommt davon nichts: `accept` und
`redo --replace` bauen jedes Bild zuletzt nur aus den Pixeldaten neu auf und prüfen danach, dass
keine Metadaten übrig sind (sonst Abbruch). Die Rohbilder mit Prompt bleiben zum Nachvollziehen in
`assets_gen/candidates/` (nicht im Git, Godot ignoriert den Ordner per `.gdignore`).

Bilder prüfen oder bereinigen, die nicht über die Pipeline kamen (aus dem asset-pipeline-Ordner):

```powershell
.\.venv\Scripts\python -m pipeline.metadata C:\...\comic-kitchen          # nur prüfen, Exit 1 bei Treffern
.\.venv\Scripts\python -m pipeline.metadata C:\...\comic-kitchen --fix    # an Ort und Stelle bereinigen
```

## Kosten

Lokal: nur Strom. Gemini: pro Bild laut aktueller Google-Preisliste.
`gen_asset.py batch` zeigt vor dem Start, wie viele Gemini-Bilder anstehen, und fragt nach.
Ohne Konsole (Cloud, CI) gilt die Antwort als Nein: Gemini-Wünsche bleiben offen, lokale laufen.
`--max-gemini N` ist eine harte Grenze: ganze Wünsche in Listenreihenfolge, bis die nächste sie überschreiten würde.
