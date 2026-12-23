import json

import pytest

from pipeline.comfy import WorkflowError, load_workflow, object_info_choices


def write(tmp_path, data, name="zimage_transparent"):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_real_workflow_is_complete(tmp_path, real_workflow):
    workflow = load_workflow(write(tmp_path, real_workflow))
    assert workflow.problems() == []
    assert workflow.node_by_title("IN_PROMPT")["class_type"] == "CLIPTextEncode"
    files = {filename for _, _, filename in workflow.model_files()}
    assert "z_image_turbo_bf16.safetensors" in files
    assert "birefnet_v2_dis5k_bf16.safetensors" in files


def test_shipped_opaque_workflow_has_no_bg_removal():
    from pipeline.config import REPO_ROOT

    workflow = load_workflow(REPO_ROOT / "workflows" / "zimage_opaque.json")
    assert workflow.problems() == []
    assert "RemoveBackground" not in workflow.class_types()


@pytest.mark.parametrize("name, transparent", [("zimage_ref_opaque", False), ("zimage_ref_transparent", True)])
def test_shipped_template_workflows_start_from_the_picture(name, transparent):
    from pipeline.config import REPO_ROOT

    workflow = load_workflow(REPO_ROOT / "workflows" / f"{name}.json")
    assert workflow.problems() == [] and workflow.takes_image and 0 < workflow.strength < 1
    assert ("RemoveBackground" in workflow.class_types()) is transparent
    # picture -> scaled to the wanted size -> latent of the sampler, no empty latent left
    ids = {node["class_type"]: node_id for node_id, node in workflow.nodes.items()}
    assert workflow.node_by_title("IN_SEED")["inputs"]["latent_image"] == [ids["VAEEncode"], 0]
    assert workflow.nodes[ids["VAEEncode"]]["inputs"]["pixels"] == [ids["ImageScale"], 0]
    assert workflow.node_by_title("IN_SIZE")["inputs"]["image"] == [ids["LoadImage"], 0]
    assert "EmptySD3LatentImage" not in ids
    # every link points to a node that exists
    links = [value for node in workflow.nodes.values() for value in node["inputs"].values() if isinstance(value, list)]
    assert all(link[0] in workflow.nodes for link in links)


def test_template_workflow_needs_a_strength(tmp_path):
    from pipeline.config import REPO_ROOT

    data = json.loads((REPO_ROOT / "workflows" / "zimage_ref_opaque.json").read_text(encoding="utf-8"))
    del data["72"]["inputs"]["denoise"]
    assert any("hat nicht denoise" in p for p in load_workflow(write(tmp_path, data, "zimage_ref_opaque")).problems())


def test_missing_title_is_reported_with_hint(tmp_path, real_workflow, deep_copy):
    data = deep_copy(real_workflow)
    data["72"]["_meta"]["title"] = "KSampler"
    workflow = load_workflow(write(tmp_path, data))
    assert "Titel IN_SEED fehlt." in workflow.problems()
    with pytest.raises(WorkflowError, match="Rechtsklick"):
        workflow.node_by_title("IN_SEED")


def test_duplicate_title(tmp_path, real_workflow, deep_copy):
    data = deep_copy(real_workflow)
    data["67"]["_meta"]["title"] = "OUT_IMAGE"
    problems = load_workflow(write(tmp_path, data)).problems()
    assert any("OUT_IMAGE kommt 2-mal" in p for p in problems)


def test_title_on_wrong_node(tmp_path, real_workflow, deep_copy):
    data = deep_copy(real_workflow)
    data["72"]["_meta"]["title"] = "KSampler"
    data["70"]["_meta"]["title"] = "IN_SEED"  # latent node has no seed input
    data["71"]["_meta"]["title"] = "IN_SIZE"
    problems = load_workflow(write(tmp_path, data)).problems()
    assert any("IN_SEED (Node 70" in p for p in problems)
    assert any("IN_SIZE (Node 71)" in p for p in problems)


def test_remove_bg_needs_only_image_and_output(tmp_path):
    data = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "x.png"}, "_meta": {"title": "IN_IMAGE"}},
        "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}, "_meta": {"title": "OUT_IMAGE"}},
    }
    assert load_workflow(write(tmp_path, data, "remove_bg")).problems() == []
    assert "Titel IN_PROMPT fehlt." in load_workflow(write(tmp_path, data, "other")).problems()


def test_ui_format_is_rejected(tmp_path):
    with pytest.raises(WorkflowError, match="Export \\(API\\)"):
        load_workflow(write(tmp_path, {"nodes": [], "links": []}))


def test_broken_json(tmp_path):
    path = tmp_path / "x.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(WorkflowError, match="kein gültiges JSON"):
        load_workflow(path)


def test_object_info_choices_both_formats():
    info = {
        "Old": {"input": {"required": {"name": [["a.safetensors", "b.safetensors"], {}]}}},
        "New": {"input": {"optional": {"name": ["COMBO", {"options": ["c.safetensors"]}]}}},
        "Text": {"input": {"required": {"text": ["STRING", {}]}}},
    }
    assert object_info_choices(info, "Old", "name") == ["a.safetensors", "b.safetensors"]
    assert object_info_choices(info, "New", "name") == ["c.safetensors"]
    assert object_info_choices(info, "Text", "text") is None
    assert object_info_choices(info, "Missing", "name") is None
