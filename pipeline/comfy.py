"""ComfyUI: loading API-format workflows and talking to the HTTP server."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from .licenses import is_model_file

TITLE_PROMPT = "IN_PROMPT"
TITLE_NEGATIVE = "IN_NEGATIVE"
TITLE_SEED = "IN_SEED"
TITLE_SIZE = "IN_SIZE"
TITLE_IMAGE = "IN_IMAGE"
TITLE_OUT = "OUT_IMAGE"

GENERATION_TITLES = (TITLE_PROMPT, TITLE_SEED, TITLE_SIZE, TITLE_OUT)
# Workflows that only process an existing image (no prompt, no seed).
IMAGE_ONLY_WORKFLOWS = {"remove_bg": (TITLE_IMAGE, TITLE_OUT)}

# Workflow names the README promises. Only the default workflow is mandatory.
KNOWN_WORKFLOWS = ("zimage_transparent", "zimage_opaque", "sdxl_icon", "flux_schnell", "remove_bg")

RENAME_HINT = (
    "In ComfyUI: Rechtsklick auf den Node -> Title, den Namen eintragen, "
    "dann Workflow -> Export (API) und die Datei in workflows/ ersetzen."
)

# Which input of a titled node the script fills in.
SEED_INPUTS = ("seed", "noise_seed")
SIZE_INPUTS = ("width", "height")
PROMPT_INPUTS = ("text", "prompt")


class WorkflowError(Exception):
    """The workflow file cannot be used."""


class ComfyUnreachable(Exception):
    """ComfyUI does not answer."""


@dataclass
class Workflow:
    name: str
    path: Path
    nodes: dict[str, dict[str, Any]]
    titles: dict[str, list[str]] = field(default_factory=dict)  # title -> node ids

    @property
    def required_titles(self) -> tuple[str, ...]:
        return IMAGE_ONLY_WORKFLOWS.get(self.name, GENERATION_TITLES)

    def node_by_title(self, title: str) -> dict[str, Any]:
        ids = self.titles.get(title, [])
        if not ids:
            raise WorkflowError(f"{self.path.name}: Node mit Titel {title} fehlt. {RENAME_HINT}")
        return self.nodes[ids[0]]

    def class_types(self) -> set[str]:
        return {node["class_type"] for node in self.nodes.values()}

    def model_files(self) -> list[tuple[str, str, str]]:
        """(class_type, input name, file name) for every model file the workflow loads."""
        found = []
        for node in self.nodes.values():
            for key, value in node.get("inputs", {}).items():
                if is_model_file(value):
                    found.append((node["class_type"], key, value))
        return found

    def problems(self) -> list[str]:
        """Missing or duplicate titles and titled nodes without the expected inputs."""
        issues = []
        for title in self.required_titles:
            ids = self.titles.get(title, [])
            if not ids:
                issues.append(f"Titel {title} fehlt.")
            elif len(ids) > 1:
                issues.append(f"Titel {title} kommt {len(ids)}-mal vor (Nodes {', '.join(ids)}), erlaubt ist einer.")
        checks = (
            (TITLE_PROMPT, PROMPT_INPUTS, "einen Text-Eingang (text)"),
            (TITLE_NEGATIVE, PROMPT_INPUTS, "einen Text-Eingang (text)"),
            (TITLE_SEED, SEED_INPUTS, "einen Seed-Eingang (seed oder noise_seed)"),
            (TITLE_IMAGE, ("image",), "einen Bild-Eingang (image), z. B. Load Image"),
        )
        for title, inputs, what in checks:
            for node_id in self.titles.get(title, []):
                if not any(name in self.nodes[node_id].get("inputs", {}) for name in inputs):
                    issues.append(f"{title} (Node {node_id}, {self.nodes[node_id]['class_type']}) hat nicht {what}.")
        for node_id in self.titles.get(TITLE_SIZE, []):
            node_inputs = self.nodes[node_id].get("inputs", {})
            if not all(name in node_inputs for name in SIZE_INPUTS):
                issues.append(f"{TITLE_SIZE} (Node {node_id}) hat nicht width und height.")
        for node_id in self.titles.get(TITLE_OUT, []):
            if self.nodes[node_id]["class_type"] not in ("SaveImage", "PreviewImage"):
                issues.append(f"{TITLE_OUT} (Node {node_id}) muss ein Save Image-Node sein.")
        return issues


def load_workflow(path: Path) -> Workflow:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise WorkflowError(f"{path.name} kann nicht gelesen werden: {error}") from None
    except json.JSONDecodeError as error:
        raise WorkflowError(f"{path.name} ist kein gültiges JSON: {error}") from None

    if isinstance(data, dict) and "nodes" in data and "links" in data:
        raise WorkflowError(
            f"{path.name} ist im normalen Speicherformat, nicht im API-Format. "
            "In ComfyUI: Workflow -> Export (API)."
        )
    if not isinstance(data, dict) or not data:
        raise WorkflowError(f"{path.name}: erwartet wird ein Objekt {{node_id: {{class_type, inputs}}}}.")

    titles: dict[str, list[str]] = {}
    for node_id, node in data.items():
        if not isinstance(node, dict) or "class_type" not in node:
            raise WorkflowError(f"{path.name}: Node {node_id} hat kein class_type (kein API-Format?).")
        title = node.get("_meta", {}).get("title", "")
        if title:
            titles.setdefault(title, []).append(node_id)
    return Workflow(name=path.stem, path=path, nodes=data, titles=titles)


def object_info_choices(object_info: dict[str, Any], class_type: str, input_name: str) -> list[str] | None:
    """Allowed values of a combo input, or None if ComfyUI does not list any."""
    spec = object_info.get(class_type, {}).get("input", {})
    for group in ("required", "optional"):
        entry = spec.get(group, {}).get(input_name)
        if not entry:
            continue
        kind = entry[0]
        if isinstance(kind, list):  # old format: [[choices], {...}]
            return [str(choice) for choice in kind]
        if kind == "COMBO" and len(entry) > 1 and isinstance(entry[1], dict):  # new format
            return [str(choice) for choice in entry[1].get("options", [])]
    return None


class ComfyClient:
    def __init__(self, base_url: str, timeout_s: int = 600, session: requests.Session | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.session = session or requests.Session()

    def _get_json(self, path: str, timeout: float) -> Any:
        try:
            response = self.session.get(f"{self.base_url}{path}", timeout=timeout)
        except requests.RequestException as error:
            raise ComfyUnreachable(
                f"ComfyUI unter {self.base_url} antwortet nicht ({error.__class__.__name__}). "
                "Bitte ComfyUI starten."
            ) from None
        if response.status_code != 200:
            raise ComfyUnreachable(f"ComfyUI {path}: HTTP {response.status_code}")
        return response.json()

    def system_stats(self) -> dict[str, Any]:
        return self._get_json("/system_stats", timeout=5)

    def object_info(self) -> dict[str, Any]:
        return self._get_json("/object_info", timeout=60)
