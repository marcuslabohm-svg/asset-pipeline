import copy
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from pipeline.comfy import ComfyUnreachable  # noqa: E402


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Tests never reach the real ComfyUI or Gemini: nothing listens on port 9, and no key."""
    monkeypatch.setenv("COMFYUI_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture
def real_workflow():
    """The workflow Marcus exported from ComfyUI."""
    path = REPO_ROOT / "workflows" / "zimage_transparent.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def make_repo(tmp_path, real_workflow):
    """A throwaway pipeline repo: workflows/<name>.json and optional config.json."""

    def build(workflows=None, config=None):
        (tmp_path / "workflows").mkdir(exist_ok=True)
        for name, data in (workflows if workflows is not None else {"zimage_transparent": real_workflow}).items():
            text = data if isinstance(data, str) else json.dumps(data)
            (tmp_path / "workflows" / f"{name}.json").write_text(text, encoding="utf-8")
        if config is not None:
            (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
        return tmp_path

    return build


def object_info_for(workflow, model_files=None):
    """A minimal /object_info answer that knows every node type of the workflow."""
    info = {}
    for node in workflow.values():
        entry = info.setdefault(node["class_type"], {"input": {"required": {}}})
        for key, value in node["inputs"].items():
            if isinstance(value, str) and value.endswith(".safetensors"):
                choices = model_files if model_files is not None else [value]
                entry["input"]["required"][key] = [list(choices), {}]
    return info


class FakeClient:
    def __init__(self, stats=None, object_info=None, unreachable=False):
        self.stats = stats or {
            "system": {"comfyui_version": "0.4.0"},
            "devices": [{"name": "AMD Radeon RX 9070", "vram_total": 16 * 1024**3}],
        }
        self.info = object_info or {}
        self.unreachable = unreachable

    def system_stats(self):
        if self.unreachable:
            raise ComfyUnreachable("ComfyUI unter http://127.0.0.1:8188 antwortet nicht (ConnectionError).")
        return self.stats

    def object_info(self):
        return self.info


@pytest.fixture
def fake_client():
    return FakeClient


@pytest.fixture
def deep_copy():
    return copy.deepcopy


@pytest.fixture
def info_for():
    return object_info_for
