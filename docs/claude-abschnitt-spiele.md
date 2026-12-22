# Abschnitt für die CLAUDE.md der Spiele-Repos

Diesen Abschnitt in die `CLAUDE.md` von **Comic Kitchen** und **Idle Space Cowboy** einfügen
(Meilenstein 7). Unter „Spielspezifisch“ nur den Teil des jeweiligen Spiels übernehmen.
Entscheidung (Meilenstein 7): Beide Wege bleiben. Lokal läuft über die asset-pipeline, Gemini wie
bisher über die Aufträge und die Action im Spiel. Der Gemini-Weg funktioniert auch aus der Cloud.

---

## Bild-Assets: lokal mit asset-pipeline, Gemini über asset-orders

Es gibt zwei Wege zu neuen Bildern:
- **Lokal (kostenlos)** mit dem Werkzeug **asset-pipeline** (eigenes Repo; auf Marcus' PC unter
  `%ASSET_PIPELINE_DIR%`, Beschreibung dort in `README.md` und `CLAUDE.md`). Für einfache,
  wiederkehrende Assets, siehe „Spielspezifisch“.
- **Gemini (kostet pro Bild)** wie bisher über `asset-orders/` und die Action `assets`
  (Ablauf: `docs/Asset_Auftraege.md`). Für Figuren und alles, was ein Referenzbild braucht.
  Funktioniert auch in Cloud-Sitzungen.

Gemini ist nie Ersatz, wenn ComfyUI nicht läuft. Ein Asset, das laut „Spielspezifisch“ zu Gemini
gehört, nur lokal erzeugen, wenn Marcus es sagt.

### Lokal: Wo du gerade arbeitest, entscheidet, was du tust

- **Auf Marcus' PC** (ComfyUI läuft unter `http://127.0.0.1:8188`, `ASSET_PIPELINE_DIR` ist gesetzt):
  ```powershell
  & "$env:ASSET_PIPELINE_DIR\.venv\Scripts\python" "$env:ASSET_PIPELINE_DIR\gen_asset.py" check
  & "$env:ASSET_PIPELINE_DIR\.venv\Scripts\python" "$env:ASSET_PIPELINE_DIR\gen_asset.py" batch --game <spiel> --repo .
  ```
  Schlägt `check` fehl: Marcus bitten, ComfyUI zu starten.
- **In einer Cloud-Sitzung oder ohne PC**: keine Bilder erzeugen. Den Wunsch in
  `assets_gen/requests.json` eintragen, committen und Marcus sagen, dass Wünsche auf dem PC warten.

Ein Wunsch in `assets_gen/requests.json` (Format: asset-pipeline/CLAUDE.md, „Wunschliste“):

```json
{"id": "fruit_pear", "out": "game-client/assets/art/fruits/pear.png", "prompt": "One single ripe green pear, seen from the side. No face",
 "kind": "flat", "size": "256x256", "variants": 4, "status": "open", "notes": "Obstschale, neben Apfel und Banane"}
```

- `prompt` nur das Motiv, auf Englisch. Stil, Linien, Farben und Hintergrund kommen aus
  `asset-pipeline/styles/<spiel>.json`; nicht in den Prompt kopieren.
- `kind` wählt die Ansicht (Bausteine unter `kinds` im Stil, siehe „Spielspezifisch“).
- `out` ist der Pfad im Spiel, relativ zum Repo.
- `refs` mit genau einem Bild: Das Modell zeichnet diese Vorlage neu, `strength` (0 bis 1) sagt, wie stark.
  Die Vorlage liegt unter `assets_gen/refs/` und wird committet.

### Auswahl und Übernahme

1. Nach `batch` liegen Varianten in `assets_gen/candidates/<id>/` (nicht im Git).
2. Marcus wählt aus, oder du schlägst eine Variante mit kurzer Begründung vor und wartest auf sein Ja.
3. Übernehmen mit `gen_asset.py accept --repo . --id <id> --variant <n>`. Das bearbeitet das Bild nach,
   entfernt die Metadaten, kopiert an `out` und schreibt `assets_gen/log.jsonl`.
4. Herkunft eintragen: eine Zeile in `LICENSES-AND-ORIGIN.md` mit Datei, „lokal erzeugt mit asset-pipeline,
   `assets_gen/log.jsonl`“, Modell und Lizenz aus der Log-Zeile, Datum.
5. Übernommene Assets, `requests.json`, `log.jsonl` und `LICENSES-AND-ORIGIN.md` gemeinsam committen,
   als eigener PR.

### Regeln

- Keine Bilder mit Metadaten im Spiel. ComfyUI schreibt Prompt und Workflow in jede PNG; `accept`
  entfernt das automatisch. Bilder, die anders ins Repo kommen, vorher prüfen:
  `python -m pipeline.metadata <ordner> --fix` (im asset-pipeline-Ordner ausführen).
- `assets_gen/candidates/` (Rohbilder mit Metadaten) nie committen; steht in `.gitignore`.
- Kein lokal erzeugtes Bild ohne Eintrag in `assets_gen/log.jsonl`. So bleibt jedes Bild
  reproduzierbar (`gen_asset.py redo`) und die Modell-Lizenz ist nachweisbar.
- Funktion und Grafik getrennt halten: Szenen referenzieren Bilder über feste Pfade, damit ein
  Bild ausgetauscht werden kann, ohne Code anzufassen.
- Bestehende, von Marcus gelieferte Bilder nicht ersetzen, außer er bittet darum.

### Spielspezifisch

**Comic Kitchen** (`--game comic-kitchen`)
- Kinderspiel, nur Querformat, freundlich, ohne Gewalt.
- Lokal: Obst, Gläser, Tüten, Mixer, Deko-Gegenstände, Knöpfe, Icons, einfache Hintergründe.
- Gemini: Kunden- und eigene Figuren, Titelbild, App-Icon, alles mit Referenzbild.
- `kind`: `flat` (Obst, Symbole, Münze: 2D von vorne oder der Seite), `counter` (Dinge auf der Theke:
  2,5D von schräg oben), `background` (mit `"transparent": false`).

**Idle Space Cowboy** (`--game idle-space-cowboy`)
- 2D-Comic mit Outlines, Space Western, nicht zu brutal, nur Querformat.
- Lokal: Shop-Gegenstände, Skill-, Upgrade- und Material-Icons, Steine, Biom-Hintergründe, Weltall.
- Gemini: Held, Familie, Bösewicht, Bosse und Monster mit wiederkehrendem Aussehen, Cutscene-Bilder.
- `kind`: `flat` (Welt-Objekte von der Seite), `icon` (Shop und Menü), `background` (mit `"transparent": false`).
- Jedes Asset hat einen Auftrag in `asset-orders/` mit Platzhalter am Ziel. Lokal: `out` = `target`
  des Auftrags, nach `accept` den Auftrag auf `"status": "eingebaut"` setzen und
  `python3 tools/asset-pipeline/check_assets.py --write` ausführen.
