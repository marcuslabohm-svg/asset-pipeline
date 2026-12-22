import io
import json

import pytest
from PIL import Image

import gen_asset
from pipeline import generate, log
from pipeline.adopt import AdoptError, accept, redo
from pipeline.comfy import ComfyClient, load_workflow
from pipeline.config import REPO_ROOT
from test_generate import FakeSession, Response


def raw_png(color=(200, 50, 50, 255)):
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    image.paste(color, (16, 8, 48, 56))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class StableSession(FakeSession):
    """ComfyUI that returns the same image for the same seed (like the real, deterministic one)."""

    def get(self, url, timeout, params=None):
        if url.endswith("/view"):
            seed = self.prompts[int(params["filename"][1:-4]) - 1]["72"]["inputs"]["seed"]
            return type("R", (), {"status_code": 200, "content": raw_png((seed % 256, 50, 50, 255))})()
        return super().get(url, timeout, params)


@pytest.fixture
def workflow():
    return load_workflow(REPO_ROOT / "workflows" / "zimage_transparent.json")


@pytest.fixture
def game_repo(tmp_path, workflow):
    """A game repo with two generated candidates for fruit_banana."""
    job = generate.Job(id="fruit_banana", game="comic-kitchen", prompt="a banana", prompt_full="STYLE a banana",
                       negative="", size="32x32", gen_width=1024, gen_height=1024, workflow="zimage_transparent",
                       variants=2, seed=100, transparent=True, padding_pct=6)
    folder = generate.candidates_dir(job.id, job.game, tmp_path)
    generate.generate_local(job, workflow, ComfyClient("http://c", session=StableSession()), folder, progress=lambda _: None)
    return tmp_path


def test_accept_copies_processes_and_logs(game_repo):
    result = accept(game_repo, "fruit_banana", 2, "assets/fruits/banana.png")
    assert result.target == (game_repo / "assets/fruits/banana.png").resolve()
    with Image.open(result.target) as image:
        assert image.size == (32, 32) and image.mode == "RGBA"
    entry = log.latest(game_repo, "fruit_banana")
    assert entry["seed"] == 101 and entry["variant"] == 2
    assert entry["out"] == "assets/fruits/banana.png"
    assert entry["model"] == "z_image_turbo" and entry["license"] == "Apache-2.0, MIT"
    assert entry["prompt_full"] == "STYLE a banana"
    assert set(entry) == set(log.LOG_FIELDS)


def test_accept_takes_out_from_requests_and_marks_it(game_repo):
    requests_file = game_repo / "assets_gen" / "requests.json"
    requests_file.write_text(json.dumps([{"id": "fruit_banana", "out": "assets/b.png", "status": "generated"}]), encoding="utf-8")
    accept(game_repo, "fruit_banana", 1)
    assert (game_repo / "assets/b.png").exists()
    assert json.loads(requests_file.read_text(encoding="utf-8"))[0]["status"] == "accepted"


def test_accept_missing_variant_is_exit_6(game_repo):
    with pytest.raises(AdoptError) as error:
        accept(game_repo, "fruit_banana", 5, "assets/b.png")
    assert error.value.exit_code == 6
    assert "vorhanden: 1, 2" in str(error.value)


def test_accept_without_candidates_is_exit_6(tmp_path):
    with pytest.raises(AdoptError) as error:
        accept(tmp_path, "nothing", 1, "assets/x.png")
    assert error.value.exit_code == 6


@pytest.mark.parametrize("out", ["../outside.png", "assets/x.jpg"])
def test_accept_refuses_bad_out(game_repo, out):
    with pytest.raises(AdoptError) as error:
        accept(game_repo, "fruit_banana", 1, out)
    assert error.value.exit_code == 2


def test_accept_without_out_is_exit_2(game_repo):
    with pytest.raises(AdoptError, match="--out angeben") as error:
        accept(game_repo, "fruit_banana", 1)
    assert error.value.exit_code == 2


def test_redo_rebuilds_identical_image(game_repo):
    accept(game_repo, "fruit_banana", 2, "assets/b.png")
    session = StableSession()
    result = redo(game_repo, "fruit_banana", REPO_ROOT / "workflows", ComfyClient("http://c", session=session),
                  progress=lambda _: None)
    assert session.prompts[0]["72"]["inputs"]["seed"] == 101
    assert session.prompts[0]["69"]["inputs"]["text"] == "STYLE a banana"
    assert result.identical is True
    assert result.path.name == "redo.png"


def test_redo_reports_difference_and_replaces(game_repo):
    accept(game_repo, "fruit_banana", 2, "assets/b.png")
    target = game_repo / "assets/b.png"
    Image.new("RGBA", (32, 32), (0, 255, 0, 255)).save(target)  # someone changed the asset
    result = redo(game_repo, "fruit_banana", REPO_ROOT / "workflows", ComfyClient("http://c", session=StableSession()),
                  replace=True, progress=lambda _: None)
    assert result.identical is False
    assert result.path == target.resolve()
    with Image.open(target) as image:
        assert image.getpixel((0, 0))[3] == 0  # restored from the log, transparent corner


def test_redo_with_template_picture(tmp_path):
    """The template lies in the game repo; without it the picture cannot be made again."""
    class Session(StableSession):
        uploads: list = []

        def post(self, url, json=None, timeout=None, files=None, data=None):
            if url.endswith("/upload/image"):
                self.uploads.append(files["image"][0])
                return Response(200, {"name": "stored.png"})
            return super().post(url, json, timeout)

    template = tmp_path / "assets_gen" / "refs" / "scene.png"
    template.parent.mkdir(parents=True)
    Image.new("RGB", (32, 32), (10, 200, 10)).save(template)
    flow = load_workflow(REPO_ROOT / "workflows" / "zimage_ref_opaque.json")
    job = generate.Job(id="scene", game="g", prompt="p", prompt_full="p", negative="", size="32x32", gen_width=1024,
                       gen_height=1024, workflow="zimage_ref_opaque", variants=1, seed=7, transparent=False,
                       refs=["assets_gen/refs/scene.png"], strength=0.4)
    generate.generate_local(job, flow, ComfyClient("http://c", session=Session()),
                            generate.candidates_dir(job.id, job.game, tmp_path), progress=lambda _: None, template=template)
    accept(tmp_path, "scene", 1, "assets/scene.png")

    session = Session()
    comfy = ComfyClient("http://c", session=session)
    assert redo(tmp_path, "scene", REPO_ROOT / "workflows", comfy, progress=lambda _: None).identical is True
    assert session.prompts[0]["80"]["inputs"]["image"] == "stored.png"
    assert session.prompts[0]["72"]["inputs"]["denoise"] == 0.4
    template.unlink()
    with pytest.raises(AdoptError, match="Bildvorlage .* fehlt") as error:
        redo(tmp_path, "scene", REPO_ROOT / "workflows", comfy, progress=lambda _: None)
    assert error.value.exit_code == 2


def test_redo_unknown_id_is_exit_7(tmp_path):
    with pytest.raises(AdoptError) as error:
        redo(tmp_path, "nothing", REPO_ROOT / "workflows", ComfyClient("http://c", session=StableSession()))
    assert error.value.exit_code == 7


def test_cli_accept_and_redo(game_repo, capsys, monkeypatch):
    assert gen_asset.main(["accept", "--repo", str(game_repo), "--id", "fruit_banana", "--variant", "1",
                           "--out", "assets/b.png"]) == 0
    assert "übernommen" in capsys.readouterr().out
    assert gen_asset.main(["accept", "--repo", str(game_repo), "--id", "fruit_banana", "--variant", "9",
                           "--out", "assets/b.png"]) == 6
    assert gen_asset.main(["redo", "--repo", str(game_repo), "--id", "unknown"]) == 7
    monkeypatch.setenv("COMFYUI_URL", "http://127.0.0.1:9")
    assert gen_asset.main(["redo", "--repo", str(game_repo), "--id", "fruit_banana"]) == 3
