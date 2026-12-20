import io
import json

import pytest
import requests
from PIL import Image

import gen_asset
from pipeline import generate
from pipeline.comfy import ComfyClient, ComfyRunError, apply_inputs, load_workflow
from pipeline.config import REPO_ROOT
from pipeline.styles import generation_size, load_style, parse_size


def png_bytes(color=(255, 0, 0, 255)):
    buffer = io.BytesIO()
    Image.new("RGBA", (8, 8), color).save(buffer, format="PNG")
    return buffer.getvalue()


class Response:
    def __init__(self, status=200, data=None, content=b""):
        self.status_code = status
        self._data = data
        self.content = content

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    """Plays a ComfyUI server: accepts prompts, answers history after `polls` calls."""

    def __init__(self, polls=1, run_error=None, reject=None):
        self.polls = polls
        self.run_error = run_error
        self.reject = reject
        self.prompts = []
        self.history_calls = 0

    def post(self, url, json, timeout):
        assert url.endswith("/prompt")
        if self.reject:
            return Response(400, self.reject)
        self.prompts.append(json["prompt"])
        return Response(200, {"prompt_id": f"p{len(self.prompts)}"})

    def get(self, url, timeout, params=None):
        if url.endswith("/system_stats"):
            return Response(200, {"system": {}, "devices": []})
        if "/history/" in url:
            self.history_calls += 1
            prompt_id = url.rsplit("/", 1)[1]
            if self.history_calls < self.polls:
                return Response(200, {})
            if self.run_error:
                return Response(200, {prompt_id: {"status": {"status_str": "error", "completed": False,
                                                             "messages": [["execution_error", self.run_error]]}}})
            return Response(200, {prompt_id: {"status": {"status_str": "success", "completed": True},
                                              "outputs": {"9": {"images": [{"filename": f"{prompt_id}.png", "subfolder": "", "type": "output"}]}}}})
        if url.endswith("/view"):
            seed_index = int(params["filename"][1:-4])
            return Response(200, content=png_bytes((seed_index * 40, 0, 0, 255)))
        raise AssertionError(url)


def client(session, timeout=600):
    return ComfyClient("http://comfy", timeout_s=timeout, session=session)


@pytest.fixture
def workflow():
    return load_workflow(REPO_ROOT / "workflows" / "zimage_transparent.json")


def test_apply_inputs_fills_titled_nodes_and_keeps_original(workflow):
    filled = apply_inputs(workflow, "a banana", 42, 1024, 576, filename_prefix="asset-pipeline/x")
    assert filled["69"]["inputs"]["text"] == "a banana"
    assert filled["72"]["inputs"]["seed"] == 42
    assert (filled["70"]["inputs"]["width"], filled["70"]["inputs"]["height"]) == (1024, 576)
    assert filled["9"]["inputs"]["filename_prefix"] == "asset-pipeline/x"
    assert workflow.nodes["72"]["inputs"]["seed"] != 42  # original untouched


def test_run_polls_until_done():
    session = FakeSession(polls=3)
    sleeps = []
    c = client(session)
    entry = c.wait_for(c.queue_prompt({}), sleep=sleeps.append)
    assert sleeps == [1, 1]
    assert entry["status"]["completed"]


def test_run_timeout():
    session = FakeSession(polls=10**6)
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    c = client(session, timeout=5)
    with pytest.raises(ComfyRunError, match="Zeitüberschreitung nach 5 s"):
        c.wait_for(c.queue_prompt({}), sleep=sleep, clock=lambda: now[0])


def test_run_error_is_reported():
    session = FakeSession(run_error={"node_id": "68", "node_type": "UNETLoader", "exception_message": "out of memory"})
    with pytest.raises(ComfyRunError, match="Node 68 \\(UNETLoader\\): out of memory"):
        client(session).run({}, "9")


def test_rejected_workflow():
    session = FakeSession(reject={"error": {"message": "Prompt outputs failed validation"},
                                  "node_errors": {"68": {"class_type": "UNETLoader",
                                                         "errors": [{"message": "Value not in list", "details": "unet_name"}]}}})
    with pytest.raises(ComfyRunError, match="Node 68 \\(UNETLoader\\): Value not in list unet_name"):
        client(session).run({}, "9")


def test_generate_local_writes_variants_and_meta(tmp_path, workflow):
    session = FakeSession()
    job = generate.Job(id="fruit_banana", game="comic-kitchen", prompt="a banana", prompt_full="STYLE a banana",
                       negative="", size="512x512", gen_width=1024, gen_height=1024, workflow="zimage_transparent",
                       variants=3, seed=100, transparent=True)
    folder = tmp_path / "cand"
    folder.mkdir()
    (folder / "v9.png").write_bytes(b"old")
    result = generate.generate_local(job, workflow, client(session), folder, progress=lambda _: None)

    assert [p["72"]["inputs"]["seed"] for p in session.prompts] == [100, 101, 102]
    assert all(p["69"]["inputs"]["text"] == "STYLE a banana" for p in session.prompts)
    assert sorted(p.name for p in folder.glob("v*.png")) == ["v1.png", "v2.png", "v3.png"]
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert meta["model"] == "z_image_turbo"
    assert meta["license"] == "Apache-2.0, MIT"
    assert [c["seed"] for c in meta["candidates"]] == [100, 101, 102]
    assert meta["candidates"][0]["path"] == "v1.png"
    assert result.license_unchecked is False


def test_unknown_model_marks_license_unchecked(tmp_path, workflow):
    workflow.nodes["68"]["inputs"]["unet_name"] = "mystery.safetensors"
    job = generate.Job(id="x", game="g", prompt="p", prompt_full="p", negative="", size="64x64", gen_width=64,
                       gen_height=64, workflow="w", variants=1, seed=1, transparent=True)
    result = generate.generate_local(job, workflow, client(FakeSession()), tmp_path, progress=lambda _: None)
    assert result.license_unchecked
    assert json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))["license"] == "license_unchecked"


@pytest.mark.parametrize(
    "target, expected",
    [((512, 512), (1024, 1024)), ((1920, 1080), (1024, 576)), ((384, 512), (768, 1024)), ((256, 4096), (64, 1024))],
)
def test_generation_size(target, expected):
    assert generation_size(*target) == expected


def test_parse_size():
    assert parse_size("512x256") == (512, 256)
    for bad in ("512", "axb", "0x10", "9000x10"):
        with pytest.raises(ValueError):
            parse_size(bad)


def test_styles_load_and_compose():
    style = load_style(REPO_ROOT / "styles", "comic-kitchen")
    assert style.full_prompt(" a banana ").startswith(style.prompt_prefix + "a banana")
    assert style.default_size == "512x512"


def test_check_id():
    generate.check_id("fruit_banana-2")
    for bad in ("Fruit", "a b", "../x", ""):
        with pytest.raises(ValueError):
            generate.check_id(bad)


def test_candidates_dir(tmp_path):
    assert generate.candidates_dir("x", "g", tmp_path) == tmp_path / "assets_gen" / "candidates" / "x"
    assert generate.candidates_dir("x", "g", None) == REPO_ROOT / "output" / "g" / "x"


# --- CLI ---------------------------------------------------------------------------------------

@pytest.fixture
def fake_comfy(monkeypatch):
    session = FakeSession()
    original = ComfyClient.__init__

    def init(self, base_url, timeout_s=600, session_arg=None):
        original(self, base_url, timeout_s, session=session)

    monkeypatch.setattr(ComfyClient, "__init__", init)
    return session


def test_cli_one_into_game_repo(tmp_path, fake_comfy, capsys):
    code = gen_asset.main(["one", "--game", "comic-kitchen", "--name", "fruit_banana", "--prompt", "a banana",
                           "--variants", "2", "--seed", "7", "--repo", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    folder = tmp_path / "assets_gen" / "candidates" / "fruit_banana"
    assert (folder / "v1.png").exists() and (folder / "v2.png").exists()
    assert (tmp_path / "assets_gen" / "candidates" / ".gdignore").exists()  # Godot skips raw candidates
    assert str(folder / "v2.png") in out
    assert fake_comfy.prompts[0]["69"]["inputs"]["text"].startswith("A children's picture book illustration")


@pytest.mark.parametrize(
    "extra, message",
    [
        (["--game", "unknown"], "Kein Stil für 'unknown'"),
        (["--name", "Bad Name"], "ungültig"),
        (["--size", "12"], "Größe '12' ungültig"),
        (["--variants", "0"], "zwischen 1 und 16"),
        (["--workflow", "nope"], "nope.json fehlt"),
        (["--ref", "nope.png"], "Referenzbild nope.png fehlt"),
    ],
)
def test_cli_one_bad_args(extra, message, capsys):
    args = {"--game": "comic-kitchen", "--name": "x", "--prompt": "p"}
    for flag, value in zip(extra[::2], extra[1::2]):
        args[flag] = value
    argv = ["one"] + [item for pair in args.items() for item in pair]
    assert gen_asset.main(argv) == 2
    assert message in capsys.readouterr().out


def test_cli_one_comfy_down(monkeypatch, capsys):
    monkeypatch.setenv("COMFYUI_URL", "http://127.0.0.1:9")
    assert gen_asset.main(["one", "--game", "comic-kitchen", "--name", "x", "--prompt", "p", "--variants", "1"]) == 3
    assert "antwortet nicht" in capsys.readouterr().out


def test_cli_one_never_falls_back_to_gemini(monkeypatch, capsys):
    monkeypatch.setenv("COMFYUI_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("GEMINI_API_KEY", "x")

    def no_network(*args, **kwargs):
        raise AssertionError("no other host may be called")

    real_get = requests.Session.get

    def guarded_get(self, url, *args, **kwargs):
        if "127.0.0.1:9" not in url:
            no_network()
        return real_get(self, url, *args, **kwargs)

    monkeypatch.setattr(requests.Session, "get", guarded_get)
    monkeypatch.setattr(requests.Session, "post", no_network)
    assert gen_asset.main(["one", "--game", "comic-kitchen", "--name", "x", "--prompt", "p"]) == 3
