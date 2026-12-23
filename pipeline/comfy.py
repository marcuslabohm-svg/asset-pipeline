"""ComfyUI: loading API-format workflows and talking to the HTTP server."""
from __future__ import annotations

import copy
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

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
KNOWN_WORKFLOWS = ("zimage_transparent", "zimage_opaque", "zimage_ref_transparent", "zimage_ref_opaque",
                   "sdxl_icon", "flux_schnell", "remove_bg")

RENAME_HINT = (
    "In ComfyUI: Rechtsklick auf den Node -> Title, den Namen eintragen, "
    "dann Workflow -> Export (API) und die Datei in workflows/ ersetzen."
)

# Which input of a titled node the script fills in.
SEED_INPUTS = ("seed", "noise_seed")
SIZE_INPUTS = ("width", "height")
PROMPT_INPUTS = ("text", "prompt")
STRENGTH_INPUT = "denoise"  # of the sampler (IN_SEED): share of the template picture that is redrawn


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

    @property
    def takes_image(self) -> bool:
        """The picture starts from a template (img2img) instead of from noise alone."""
        return bool(self.titles.get(TITLE_IMAGE))

    @property
    def strength(self) -> float:
        """Strength as saved in the workflow: 0 keeps the template picture, 1 ignores it."""
        return float(self.node_by_title(TITLE_SEED)["inputs"][STRENGTH_INPUT])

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
        if self.takes_image:
            for node_id in self.titles.get(TITLE_SEED, []):
                if STRENGTH_INPUT not in self.nodes[node_id].get("inputs", {}):
                    issues.append(f"{TITLE_SEED} (Node {node_id}) hat nicht {STRENGTH_INPUT}: "
                                  "ohne ihn lässt sich nicht einstellen, wie stark die Vorlage verändert wird.")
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
        self.client_id = uuid.uuid4().hex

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

    def queue_prompt(self, prompt: dict[str, Any]) -> str:
        """POST /prompt, returns the prompt_id."""
        body = {"prompt": prompt, "client_id": self.client_id}
        try:
            response = self.session.post(f"{self.base_url}/prompt", json=body, timeout=30)
        except requests.RequestException as error:
            raise ComfyUnreachable(f"ComfyUI unter {self.base_url} antwortet nicht ({error.__class__.__name__}).") from None
        if response.status_code != 200:
            raise ComfyRunError(f"ComfyUI lehnt den Workflow ab: {_describe_rejection(response)}")
        return response.json()["prompt_id"]

    def wait_for(self, prompt_id: str, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
        """Poll GET /history/{id} every second until the run is done; returns its history entry."""
        deadline = clock() + self.timeout_s
        while True:
            entry = self._get_json(f"/history/{prompt_id}", timeout=30).get(prompt_id)
            if entry:
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    raise ComfyRunError(f"ComfyUI-Fehler: {_describe_error(status)}")
                if status.get("completed", True):
                    return entry
            if clock() >= deadline:
                raise ComfyRunError(f"Zeitüberschreitung nach {self.timeout_s} s (comfyui_timeout_s in config.json).")
            sleep(1)

    def fetch_image(self, image: dict[str, str]) -> bytes:
        params = {"filename": image["filename"], "subfolder": image.get("subfolder", ""), "type": image.get("type", "output")}
        try:
            response = self.session.get(f"{self.base_url}/view", params=params, timeout=60)
        except requests.RequestException as error:
            raise ComfyUnreachable(f"ComfyUI unter {self.base_url} antwortet nicht ({error.__class__.__name__}).") from None
        if response.status_code != 200:
            raise ComfyRunError(f"Bild {image['filename']} nicht abrufbar: HTTP {response.status_code}")
        return response.content

    def upload_image(self, data: bytes, name: str) -> str:
        """POST /upload/image into ComfyUI's input folder; returns the stored file name."""
        try:
            response = self.session.post(f"{self.base_url}/upload/image", files={"image": (name, data, "image/png")},
                                         data={"type": "input", "overwrite": "true"}, timeout=60)
        except requests.RequestException as error:
            raise ComfyUnreachable(f"ComfyUI unter {self.base_url} antwortet nicht ({error.__class__.__name__}).") from None
        if response.status_code != 200:
            raise ComfyRunError(f"Bild-Upload abgelehnt: HTTP {response.status_code}")
        return response.json()["name"]

    def run(self, prompt: dict[str, Any], output_node: str) -> list[bytes]:
        """Queue a workflow, wait for it and return the PNG bytes of the output node."""
        entry = self.wait_for(self.queue_prompt(prompt))
        images = entry.get("outputs", {}).get(output_node, {}).get("images", [])
        if not images:
            raise ComfyRunError(f"ComfyUI hat am Node {output_node} (OUT_IMAGE) kein Bild geliefert.")
        return [self.fetch_image(image) for image in images]


class ComfyRunError(Exception):
    """ComfyUI answered, but the run failed."""


def _describe_rejection(response: requests.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    parts = [data.get("error", {}).get("message", f"HTTP {response.status_code}")]
    for node_id, node_error in (data.get("node_errors") or {}).items():
        for error in node_error.get("errors", []):
            parts.append(f"Node {node_id} ({node_error.get('class_type', '?')}): {error.get('message')} {error.get('details', '')}".strip())
    return "; ".join(parts)


def _describe_error(status: dict[str, Any]) -> str:
    for kind, data in status.get("messages", []):
        if kind == "execution_error":
            return f"Node {data.get('node_id')} ({data.get('node_type')}): {data.get('exception_message', '').strip()}"
    return "unbekannter Fehler"


def apply_inputs(workflow: Workflow, prompt: str, seed: int, width: int, height: int,
                 negative: str = "", filename_prefix: str = "", image: str = "",
                 strength: float | None = None) -> dict[str, Any]:
    """A copy of the workflow with prompt, seed and size filled into the titled nodes; for a workflow
    with a template picture also its uploaded name and the strength (None = as in the workflow)."""
    nodes = copy.deepcopy(workflow.nodes)

    def set_first(title: str, names: tuple[str, ...], value: Any) -> None:
        node_inputs = nodes[workflow.titles[title][0]]["inputs"]
        name = next(n for n in names if n in node_inputs)
        node_inputs[name] = value

    set_first(TITLE_PROMPT, PROMPT_INPUTS, prompt)
    set_first(TITLE_SEED, SEED_INPUTS, seed)
    size_inputs = nodes[workflow.titles[TITLE_SIZE][0]]["inputs"]
    size_inputs["width"], size_inputs["height"] = width, height
    if negative and workflow.titles.get(TITLE_NEGATIVE):
        set_first(TITLE_NEGATIVE, PROMPT_INPUTS, negative)
    if image:
        set_first(TITLE_IMAGE, ("image",), image)
    if strength is not None:
        set_first(TITLE_SEED, (STRENGTH_INPUT,), strength)
    if filename_prefix:
        out = nodes[workflow.titles[TITLE_OUT][0]]["inputs"]
        if "filename_prefix" in out:
            out["filename_prefix"] = filename_prefix
    return nodes


def remove_background(client: ComfyClient, workflow: Workflow, image: bytes, name: str) -> bytes:
    """Run an image-only workflow (remove_bg) on PNG bytes; returns the PNG with alpha."""
    stored = client.upload_image(image, name)
    nodes = copy.deepcopy(workflow.nodes)
    nodes[workflow.titles[TITLE_IMAGE][0]]["inputs"]["image"] = stored
    return client.run(nodes, workflow.titles[TITLE_OUT][0])[0]
