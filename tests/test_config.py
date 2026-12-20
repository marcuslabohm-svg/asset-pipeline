import json

import pytest

from pipeline.config import ConfigError, load_config


def test_defaults_without_config_file(tmp_path, monkeypatch):
    monkeypatch.delenv("COMFYUI_URL")
    config = load_config(tmp_path)
    assert config.source is None
    assert config.comfyui_url == "http://127.0.0.1:8188"
    assert config.default_workflow == "zimage_transparent"
    assert config.workflows_dir == tmp_path / "workflows"


def test_config_file_and_env_override(tmp_path, monkeypatch):
    monkeypatch.delenv("COMFYUI_URL")
    (tmp_path / "config.json").write_text(
        json.dumps({"comfyui_url": "http://pc:9000/", "comfyui_timeout_s": 30}), encoding="utf-8"
    )
    assert load_config(tmp_path).comfyui_url == "http://pc:9000"
    monkeypatch.setenv("COMFYUI_URL", "http://other:1234")
    config = load_config(tmp_path)
    assert config.comfyui_url == "http://other:1234"
    assert config.comfyui_timeout_s == 30


@pytest.mark.parametrize(
    "content, message",
    [
        ("{kaputt", "kein gültiges JSON"),
        ('{"comfyui_port": 1}', "Unbekannte Schlüssel"),
        ('{"comfyui_timeout_s": "bald"}', "muss eine Zahl sein"),
        ('{"comfyui_timeout_s": 0}', "größer als 0"),
    ],
)
def test_bad_config(tmp_path, content, message):
    (tmp_path / "config.json").write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_config(tmp_path)


def test_example_config_is_valid(tmp_path):
    from pipeline.config import REPO_ROOT

    (tmp_path / "config.json").write_text((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"), encoding="utf-8")
    assert load_config(tmp_path).source is not None


def test_gemini_key_only_from_env(tmp_path, monkeypatch):
    assert not load_config(tmp_path).gemini_key_set
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert load_config(tmp_path).gemini_key_set
