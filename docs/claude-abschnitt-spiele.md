# Abschnitt für die CLAUDE.md der Spiele-Repos

Diesen Abschnitt in die `CLAUDE.md` von **Comic Kitchen** und **Idle Space Cowboy** einfügen
(Meilenstein 7). Den Teil „Spielspezifisch“ je Spiel anpassen.

---

## Bild-Assets: asset-pipeline

Bilder für dieses Spiel entstehen nicht mehr mit eigenem Code in diesem Repo, sondern mit dem
Werkzeug im Repo **asset-pipeline** (liegt auf Marcus' PC unter `%ASSET_PIPELINE_DIR%`).
Die vollständige Beschreibung steht dort in `README.md` und `CLAUDE.md`.

### Wo du gerade arbeitest, entscheidet, was du tust

- **Auf Marcus' PC** (ComfyUI läuft unter `http://127.0.0.1:8188`, `ASSET_PIPELINE_DIR` ist gesetzt):
  Bilder direkt erzeugen:
  ```powershell
  & "$env:ASSET_PIPELINE_DIR\.venv\Scripts\python" "$env:ASSET_PIPELINE_DIR\gen_asset.py" batch --game <spiel> --repo .
  ```
  Vorher `gen_asset.py check` ausführen. Schlägt es fehl: Marcus bitten, ComfyUI zu starten.
- **In einer Cloud-Sitzung oder ohne PC**: keine Bilder erzeugen. Stattdessen den Wunsch in
  `assets_gen/requests.json` eintragen (Format siehe asset-pipeline/CLAUDE.md), committen und
  Marcus sagen, dass Wünsche auf dem PC warten.

### Lokal oder Gemini

- Standard ist **lokal** (kostenlos).
- **Gemini** (kostet pro Bild) nur für die Asset-Arten unter „Spielspezifisch“ oder wenn Marcus es
  ausdrücklich sagt. Nie als Ersatz, wenn ComfyUI nicht läuft.
- Gemini-Wünsche im Eintrag mit `"backend": "gemini"` markieren und in der Rückmeldung an Marcus
  die Anzahl nennen.

### Auswahl und Übernahme

1. Nach `batch` liegen Varianten in `assets_gen/candidates/<id>/` (nicht im Git).
2. Marcus wählt aus, oder du schlägst eine Variante mit kurzer Begründung vor und wartest auf sein Ja.
3. Übernehmen mit `gen_asset.py accept --repo . --id <id> --variant <n>`.
   Das kopiert an den finalen Pfad und schreibt `assets_gen/log.jsonl`.
4. Übernommene Assets, `requests.json` und `log.jsonl` gemeinsam committen, als eigener PR.

### Regeln

- Keine Bilder mit Metadaten im Spiel. ComfyUI schreibt Prompt und Workflow in jede PNG; `accept`
  entfernt das automatisch. Bilder, die anders ins Repo kommen, vorher prüfen:
  `python -m pipeline.metadata <ordner> --fix` (im asset-pipeline-Ordner ausführen).
- `assets_gen/candidates/` (Rohbilder mit Metadaten) nie committen; steht in `.gitignore`.
- Kein Bild ohne Eintrag in `assets_gen/log.jsonl` in `assets/`. So bleibt jedes Bild reproduzierbar
  und die Modell-Lizenz ist nachweisbar.
- Prompts beschreiben nur den Inhalt, auf Englisch. Stil, Linien, Farben und Hintergrund kommen aus
  `asset-pipeline/styles/<spiel>.json`; nicht in jeden Prompt kopieren. Die Ansicht wählt `"kind"`
  im Wunsch (Bausteine unter `kinds` im Stil, z. B. `flat`, `counter`, `icon`, `background`).
- Funktion und Grafik getrennt halten: Szenen referenzieren Bilder über feste Pfade, damit ein
  Bild ausgetauscht werden kann, ohne Code anzufassen.
- Bestehende, von Marcus gelieferte Bilder nicht ersetzen, außer er bittet darum.

### Spielspezifisch

**Comic Kitchen** (`--game comic-kitchen`)
- Kinderspiel, nur Querformat, freundlich, ohne Gewalt.
- Lokal: Obst, Gläser, Tüten, Mixer, Deko-Gegenstände, Knöpfe, Icons, einfache Hintergründe.
- Gemini: Kunden- und eigene Figuren, Titelbild, App-Icon, alles mit Referenzbild.

**Idle Space Cowboy** (`--game idle-space-cowboy`)
- 2D-Comic mit Outlines, Space Western, nicht zu brutal, nur Querformat.
- Lokal: Shop-Gegenstände, Skill-, Upgrade- und Material-Icons, Steine, Biom-Hintergründe, Weltall.
- Gemini: Held, Familie, Bösewicht, Bosse und Monster mit wiederkehrendem Aussehen, Cutscene-Bilder.
