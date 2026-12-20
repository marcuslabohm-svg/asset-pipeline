import pytest
import requests

import gen_asset
from pipeline.check import run_check
from pipeline.comfy import ComfyClient, ComfyUnreachable
from pipeline.config import load_config


def check(repo, client):
    return run_check(load_config(repo), client_factory=lambda _config: client)


def text(report):
    return "\n".join(report.lines)


def test_all_ready(make_repo, fake_client, real_workflow, info_for, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-value")
    report = check(make_repo(), fake_client(object_info=info_for(real_workflow)))
    assert report.exit_code(need_gemini=True) == 0
    assert "RX 9070, 16.0 GB VRAM" in text(report)
    assert "secret-value" not in text(report)


def test_comfy_unreachable_is_exit_3(make_repo, fake_client):
    report = check(make_repo(), fake_client(unreachable=True))
    assert report.exit_code(need_gemini=False) == 3
    assert "antwortet nicht" in text(report)
    assert "nicht geprüft, weil ComfyUI nicht läuft" in text(report)


def test_missing_default_workflow_is_exit_4(make_repo, fake_client):
    report = check(make_repo(workflows={}), fake_client())
    assert report.exit_code(need_gemini=False) == 4
    assert "zimage_transparent.json fehlt" in text(report)


def test_missing_title_is_exit_4(make_repo, fake_client, real_workflow, deep_copy, info_for):
    data = deep_copy(real_workflow)
    data["69"]["_meta"]["title"] = "Prompt"
    report = check(make_repo(workflows={"zimage_transparent": data}), fake_client(object_info=info_for(data)))
    assert report.exit_code(need_gemini=False) == 4
    assert "Titel IN_PROMPT fehlt" in text(report)
    assert "Rechtsklick" in text(report)


def test_missing_node_type_and_model_file(make_repo, fake_client, real_workflow, info_for):
    info = info_for(real_workflow, model_files=["other.safetensors"])
    del info["RemoveBackground"]
    report = check(make_repo(), fake_client(object_info=info))
    assert report.exit_code(need_gemini=False) == 4
    assert "Node-Typ RemoveBackground kennt ComfyUI nicht" in text(report)
    assert "Modelldatei z_image_turbo_bf16.safetensors (UNETLoader) fehlt" in text(report)


def test_forbidden_model_is_error(make_repo, fake_client, real_workflow, deep_copy, info_for):
    data = deep_copy(real_workflow)
    data["68"]["inputs"]["unet_name"] = "flux1-dev.safetensors"
    report = check(make_repo(workflows={"zimage_transparent": data}), fake_client(object_info=info_for(data)))
    assert report.exit_code(need_gemini=False) == 4
    assert "nicht-kommerziell" in text(report)


def test_unknown_model_is_only_warning(make_repo, fake_client, real_workflow, deep_copy, info_for):
    data = deep_copy(real_workflow)
    data["68"]["inputs"]["unet_name"] = "some_new_model.safetensors"
    report = check(make_repo(workflows={"zimage_transparent": data}), fake_client(object_info=info_for(data)))
    assert report.exit_code(need_gemini=False) == 0
    assert "license_unchecked" in text(report)


def test_ui_format_workflow_is_exit_4(make_repo, fake_client, real_workflow):
    repo = make_repo(workflows={"zimage_transparent": real_workflow, "sdxl_icon": '{"nodes": [], "links": []}'})
    report = check(repo, fake_client(object_info={}))
    assert report.exit_code(need_gemini=False) == 4
    assert "Export (API)" in text(report)


def test_gemini_key_missing(make_repo, fake_client, real_workflow, info_for):
    report = check(make_repo(), fake_client(object_info=info_for(real_workflow)))
    assert report.exit_code(need_gemini=False) == 0
    assert report.exit_code(need_gemini=True) == 5
    assert "GEMINI_API_KEY nicht gesetzt" in text(report)


def test_comfy_client_connection_error():
    class Session:
        def get(self, url, timeout):
            raise requests.ConnectionError("refused")

    with pytest.raises(ComfyUnreachable, match="Bitte ComfyUI starten"):
        ComfyClient("http://127.0.0.1:8188", session=Session()).system_stats()


def test_cli_check_exit_code(monkeypatch, capsys):
    monkeypatch.setenv("COMFYUI_URL", "http://127.0.0.1:9")  # nothing listens here
    assert gen_asset.main(["check"]) == 3
    assert "Nicht bereit (Exit 3)" in capsys.readouterr().out


def test_cli_batch_needs_game_and_repo(capsys):
    with pytest.raises(SystemExit) as exit_info:  # --game and --repo are required
        gen_asset.main(["batch"])
    assert exit_info.value.code == 2
    assert "--game, --repo" in capsys.readouterr().err
