# asset-pipeline

Erzeugt Bild-Assets für die Godot-Spiele **Comic Kitchen** und **Idle Space Cowboy**.
Einfache Assets entstehen kostenlos lokal auf dem eigenen PC (ComfyUI, AMD RX 9070, 16 GB VRAM),
komplexe Assets wie Figuren und Bearbeitungen mit Referenzbild über die Gemini-API.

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
| ComfyUI-RMBG (über den ComfyUI-Manager) | Freistellen mit **BiRefNet** |
| Python 3.12 | für `gen_asset.py` |
| Git für Windows | Repo, Bash für Claude Code |

Modelle (nur Lizenzen mit erlaubter kommerzieller Nutzung, siehe `CLAUDE.md`):
Z-Image Turbo, SDXL Base 1.0 (plus geprüfte LoRAs), Flux.1 Schnell, BiRefNet.

### Pflicht bei AMD unter Windows: zwei Umgebungsvariablen

Ohne diese beiden Variablen stürzt ComfyUI auf der RX 9070 beim ersten Bild mit
`0xC0000005` (Access Violation in `libhipblaslt.dll` bzw. `rocblas.dll`) ab. Sie schalten die
instabile hipBLASLt-Bibliothek ab:

```powershell
setx ROCBLAS_USE_HIPBLASLT 0
setx TORCH_BLAS_PREFER_HIPBLASLT 0
```

Danach ComfyUI **komplett** beenden (auch im Infobereich der Taskleiste) und neu starten.
`gen_asset.py check` warnt, wenn eine der beiden fehlt.

### Schritte

1. Repo klonen, z. B. nach `C:\Users\<du>\source\asset-pipeline`.
2. Python-Umgebung anlegen:
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
3. `config.example.json` nach `config.json` kopieren und Pfade prüfen (`config.json` ist nicht im Git).
   **Port prüfen:** Die ComfyUI-Desktop-App lauscht oft auf Port `8000`, nicht `8188`. Die richtige
   Adresse steht in ComfyUI unter Settings → Server-Config bzw. in der Adresszeile der App.
4. Umgebungsvariablen setzen (einmalig, danach neues Terminal öffnen):
   ```powershell
   setx ASSET_PIPELINE_DIR "C:\Users\<du>\source\asset-pipeline"
   setx GEMINI_API_KEY "<dein Schlüssel>"
   ```
5. ComfyUI starten, dann prüfen:
   ```powershell
   .\.venv\Scripts\python gen_asset.py check
   ```
   `check` meldet: ComfyUI erreichbar, Workflows vorhanden, Node-Titel korrekt, Gemini-Schlüssel gesetzt.

## Workflows aus ComfyUI exportieren

1. In ComfyUI den Workflow bauen (z. B. Prompt -> Z-Image -> BiRefNet -> Save Image).
   **Subgraphs vorher auflösen** (Rechtsklick -> Unpack Subgraph): Beim API-Export gehen die Titel
   eines zusammengefassten Bausteins verloren, nur die inneren Bausteine behalten ihre Titel.
2. Die Nodes, die das Skript befüllt, **umbenennen** (Rechtsklick -> Title), in Großbuchstaben:
   `IN_PROMPT`, `IN_NEGATIVE` (falls vorhanden), `IN_SEED`, `IN_SIZE`, `OUT_IMAGE`.
   Für Workflows mit Referenzbild zusätzlich `IN_IMAGE`.
3. Menü -> Workflow -> **Export (API)** und als `workflows/<name>.json` speichern.

Mitgelieferte Workflow-Namen (die Dateien exportierst du selbst):

| Datei | Inhalt |
|---|---|
| `zimage_transparent.json` | **vorhanden.** Z-Image Turbo (8 Schritte) + BiRefNet v2 (`RemoveBackground`), PNG mit Alpha. Standard für Icons, Items, Knöpfe |
| `zimage_opaque.json` | Z-Image Turbo ohne Freistellen. Hintergründe |
| `sdxl_icon.json` | SDXL + Stil-LoRA + BiRefNet. Schnelle Massenware |
| `flux_schnell.json` | Flux.1 Schnell + BiRefNet. Wenn der Prompt genau eingehalten werden muss |
| `remove_bg.json` | Nur BiRefNet. Stellt fertige Bilder frei, auch Gemini-Ergebnisse |

## Benutzung

```powershell
# Ein Asset, 4 Varianten, lokal
python gen_asset.py one --game comic-kitchen --name fruit_banana `
  --prompt "eine einzelne Banane" --size 512x512 --variants 4 --backend local

# Wunschliste eines Spiels abarbeiten
python gen_asset.py batch --game comic-kitchen --repo C:\Users\<du>\source\comic-kitchen

# Variante übernehmen (kopiert an den finalen Pfad und schreibt das Log)
python gen_asset.py accept --repo C:\Users\<du>\source\comic-kitchen --id fruit_banana --variant 2

# Ein Asset exakt neu erzeugen (aus dem Log)
python gen_asset.py redo --repo C:\Users\<du>\source\comic-kitchen --id fruit_banana
```

Gemini wird nie automatisch genutzt: nur mit `--backend gemini` oder `"backend": "gemini"` im Wunsch.
Ist ComfyUI nicht erreichbar, bricht das Skript ab, statt auf Gemini auszuweichen.

## Kosten

Lokal: nur Strom. Gemini: pro Bild laut aktueller Google-Preisliste.
`gen_asset.py batch` zeigt vor dem Start, wie viele Gemini-Bilder anstehen, und fragt nach.
