import base64
import io
import json

import pytest
import requests
from PIL import Image

import gen_asset
from pipeline import generate, log
from pipeline.adopt import AdoptError, accept, redo
from pipeline.comfy import ComfyClient, load_workflow, remove_background
from pipeline.config import REPO_ROOT
from pipeline.gemini import GeminiClient, GeminiError, aspect_ratio, find_blocks
from test_generate import FakeSession, Response


def jpeg_b64(color=(250, 250, 250)):
    image = Image.new("RGB", (64, 64), color)
    image.paste((200, 30, 30), (16, 16, 48, 48))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    return base64.b64encode(buffer.getvalue()).decode()


class GeminiSession:
    """Plays the Gemini interactions endpoint."""

    def __init__(self, statuses=(200,), answer=None):
        self.statuses = list(statuses)
        self.answer = answer
        self.bodies = []
        self.headers = []

    def post(self, url, json, timeout, headers):
        self.bodies.append(json)
        self.headers.append(headers)
        status = self.statuses.pop(0) if self.statuses else 200
        if status != 200:
            return type("R", (), {"status_code": status, "text": "busy key=secret-key"})()
        answer = self.answer if self.answer is not None else {"outputs": [{"type": "image", "data": jpeg_b64()}]}
        return Response(200, answer)


class ComfyWithUpload(FakeSession):
    """ComfyUI that accepts uploads and returns an RGBA image for remove_bg."""

    def __init__(self):
        super().__init__()
        self.uploads = []
        self.pictures = []

    def post(self, url, json=None, timeout=None, files=None, data=None):
        if url.endswith("/upload/image"):
            self.uploads.append(files["image"][0])
            self.pictures.append(files["image"][1])
            return Response(200, {"name": files["image"][0]})
        return super().post(url, json, timeout)


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")


def gemini_client(session, sleeps=None):
    return GeminiClient("https://gemini.test/interactions", "gemini-test", session=session,
                        sleep=(sleeps.append if sleeps is not None else lambda _: None))


def test_aspect_ratio():
    assert aspect_ratio(512, 512) == "1:1"
    assert aspect_ratio(1920, 1080) == "16:9"
    assert aspect_ratio(261, 400) == "2:3"
    assert aspect_ratio(300, 450) == "2:3"


def test_find_blocks_nested_and_inline():
    answer = {"a": [{"b": {"type": "image", "data": "x"}}, {"inlineData": {"mimeType": "image/png", "data": "y"}}]}
    assert [b["data"] for b in find_blocks(answer, "image")] == ["x", "y"]


def test_generate_sends_prompt_refs_and_key_header(key, tmp_path):
    ref = tmp_path / "ref.png"
    Image.new("RGB", (8, 8)).save(ref)
    session = GeminiSession()
    png = gemini_client(session).generate("a banana", [ref], "2:3")
    body = session.bodies[0]
    assert body["model"] == "gemini-test"
    assert body["input"][0] == {"type": "text", "text": "a banana"}
    assert body["input"][1]["mime_type"] == "image/png"
    assert body["response_format"]["aspect_ratio"] == "2:3"
    assert session.headers[0] == {"x-goog-api-key": "secret-key"}
    assert png.startswith(b"\x89PNG")


def test_retry_on_overload_then_error_hides_key(key):
    sleeps = []
    session = GeminiSession(statuses=(503, 429, 200))
    gemini_client(session, sleeps).generate("p", [])
    assert sleeps == [30, 60]
    with pytest.raises(GeminiError) as error:
        gemini_client(GeminiSession(statuses=(400,))).generate("p", [])
    assert "secret-key" not in str(error.value) and "***" in str(error.value)


def test_no_image_in_answer(key):
    with pytest.raises(GeminiError, match="Kein Bild"):
        gemini_client(GeminiSession(answer={"outputs": [{"type": "text", "text": "no"}]})).generate("p", [])


def test_missing_key_raises(monkeypatch):
    with pytest.raises(GeminiError, match="GEMINI_API_KEY"):
        gemini_client(GeminiSession()).generate("p", [])


def gemini_job(**overrides):
    values = dict(id="hero", game="idle-space-cowboy", prompt="a hero", prompt_full="STYLE a hero WHITE", negative="",
                  size="384x512", gen_width=384, gen_height=512, workflow="remove_bg", variants=2, seed=None,
                  transparent=True, padding_pct=6, backend="gemini", refs=["ref.png"])
    values.update(overrides)
    return generate.Job(**values)


def test_generate_gemini_removes_background_in_comfy(key, tmp_path):
    comfy = ComfyWithUpload()
    remove_bg = load_workflow(REPO_ROOT / "workflows" / "remove_bg.json")
    result = generate.generate_gemini(gemini_job(), gemini_client(GeminiSession()), [], tmp_path,
                                      ComfyClient("http://c", session=comfy), remove_bg, progress=lambda _: None)
    assert comfy.uploads == ["hero_v1.png", "hero_v2.png"]
    assert comfy.prompts[0]["1"]["inputs"]["image"] == "hero_v1.png"
    assert (tmp_path / "v1_raw.png").exists() and (tmp_path / "v2.png").exists()
    meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    assert meta["backend"] == "gemini" and meta["model"] == "gemini-test"
    assert meta["seed"] is None and meta["refs"] == ["ref.png"]
    assert not any(c["needs_bg_removal"] for c in meta["candidates"])
    assert result.license == generate.GEMINI_LICENSE


def test_generate_gemini_without_comfy_marks_needs_bg_removal(key, tmp_path):
    generate.generate_gemini(gemini_job(variants=1), gemini_client(GeminiSession()), [], tmp_path, None, None,
                             progress=lambda _: None)
    meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    assert meta["candidates"][0]["needs_bg_removal"] is True
    with Image.open(tmp_path / "v1.png") as image:
        assert image.mode == "RGB"  # still white background


def test_accept_gemini_removes_background_late_and_logs(key, tmp_path):
    folder = generate.candidates_dir("hero", "", tmp_path)
    generate.generate_gemini(gemini_job(variants=1), gemini_client(GeminiSession()), [], folder, None, None,
                             progress=lambda _: None)
    with pytest.raises(AdoptError) as error:
        accept(tmp_path, "hero", 1, "assets/hero.png")
    assert error.value.exit_code == 3

    comfy = ComfyWithUpload()
    remove_bg = load_workflow(REPO_ROOT / "workflows" / "remove_bg.json")
    client = ComfyClient("http://c", session=comfy)
    accept(tmp_path, "hero", 1, "assets/hero.png", remove_bg=lambda data, name: remove_background(client, remove_bg, data, name))
    assert comfy.uploads == ["hero_v1.png"]
    entry = log.latest(tmp_path, "hero")
    assert entry["backend"] == "gemini" and entry["seed"] is None and entry["refs"] == ["ref.png"]
    with Image.open(tmp_path / "assets/hero.png") as image:
        assert image.size == (384, 512) and image.mode == "RGBA"


def test_redo_refuses_gemini(key, tmp_path):
    folder = generate.candidates_dir("hero", "", tmp_path)
    generate.generate_gemini(gemini_job(variants=1, transparent=False), gemini_client(GeminiSession()), [], folder,
                             None, None, progress=lambda _: None)
    accept(tmp_path, "hero", 1, "assets/hero.png")
    with pytest.raises(AdoptError, match="nicht exakt reproduzieren") as error:
        redo(tmp_path, "hero", REPO_ROOT / "workflows", ComfyClient("http://c", session=FakeSession()))
    assert error.value.exit_code == 2


def test_cli_gemini_needs_key(capsys):
    assert gen_asset.main(["one", "--game", "comic-kitchen", "--name", "x", "--prompt", "p", "--backend", "gemini"]) == 5
    assert "GEMINI_API_KEY" in capsys.readouterr().out


def test_cli_ref_without_backend_stays_local(tmp_path, capsys, key):
    """One picture is the local template, several are for Gemini, which nobody asked for here."""
    ref = tmp_path / "r.png"
    ref.write_bytes(b"x")
    call = ["one", "--game", "comic-kitchen", "--name", "x", "--prompt", "p", "--ref", str(ref)]
    assert gen_asset.main(call) == 3
    assert "Vorlage r.png" in capsys.readouterr().out
    assert gen_asset.main(call + ["--ref", str(ref)]) == 2
    assert "genau eine Bildvorlage" in capsys.readouterr().out


def test_cli_local_never_calls_gemini(monkeypatch, key):
    """ComfyUI down + key set: local run stops with exit 3 and never touches Gemini."""
    monkeypatch.setenv("COMFYUI_URL", "http://127.0.0.1:9")

    def forbidden(*args, **kwargs):
        raise AssertionError("Gemini must not be called")

    monkeypatch.setattr(GeminiClient, "generate", forbidden)
    assert gen_asset.main(["one", "--game", "comic-kitchen", "--name", "x", "--prompt", "p"]) == 3


def test_cli_gemini_with_comfy_down_keeps_white_background(monkeypatch, key, tmp_path, capsys):
    monkeypatch.setenv("COMFYUI_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(GeminiClient, "generate", lambda self, prompt, refs, ratio="1:1", image_size="1K": base64.b64decode(jpeg_b64()))
    code = gen_asset.main(["one", "--game", "idle-space-cowboy", "--name", "hero", "--prompt", "a hero",
                           "--backend", "gemini", "--variants", "1", "--repo", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "kostenpflichtig" in out and "noch freistellen" in out
    meta = json.loads((tmp_path / "assets_gen/candidates/hero/meta.json").read_text(encoding="utf-8"))
    assert meta["prompt_full"].endswith("pure white background, no shadow on the ground.")
