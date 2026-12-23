import io
import json

import pytest
from PIL import Image

import gen_asset
from pipeline import log, requests_file
from pipeline.batch import PlanError, build_plan, describe, gemini_budget, run_batch
from pipeline.comfy import ComfyClient
from pipeline.config import load_config
from pipeline.gemini import GeminiClient
from pipeline.styles import load_style
from test_gemini import ComfyWithUpload, GeminiSession
from test_generate import FakeSession


@pytest.fixture
def config():
    return load_config()


@pytest.fixture
def style(config):
    return load_style(config.styles_dir, "comic-kitchen")


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")


def wish(asset_id, **extra):
    return {"id": asset_id, "out": f"assets/{asset_id}.png", "prompt": f"a {asset_id}", "variants": 1,
            "status": "open", **extra}


def game(tmp_path, *wishes):
    (tmp_path / "assets_gen").mkdir()
    requests_file.requests_path(tmp_path).write_text(json.dumps(list(wishes)), encoding="utf-8")
    return tmp_path


def statuses(repo):
    return {w["id"]: w["status"] for w in requests_file.load(repo)}


class Runner:
    """run_batch with fake ComfyUI and Gemini; records confirm questions and Gemini calls."""

    def __init__(self, repo, style, config, comfy=None, answer=True):
        self.repo, self.style, self.config = repo, style, config
        self.comfy_session = comfy if comfy is not None else ComfyWithUpload()
        self.gemini_session = GeminiSession()
        self.questions = []
        self.answer = answer
        self.output = []

    def confirm(self, question):
        self.questions.append(question)
        return self.answer

    def __call__(self, comfy_url="http://c", **kwargs):
        comfy = ComfyClient(comfy_url, session=self.comfy_session) if comfy_url == "http://c" else ComfyClient(comfy_url)
        gemini = GeminiClient("https://gemini.test", "gemini-test", session=self.gemini_session, sleep=lambda _: None)
        return run_batch(self.repo, self.style, self.config, comfy, gemini, self.confirm,
                         progress=self.output.append, **kwargs)


# --- build_plan -------------------------------------------------------------

def test_plan_defaults_come_from_style(style, config):
    plan = build_plan({"id": "pear", "prompt": "a pear"}, style, config)
    job = plan.job
    assert (job.backend, job.workflow, job.variants, job.size, job.transparent) == \
        ("local", style.default_workflow, 4, style.default_size, True)
    assert job.prompt_full == style.full_prompt("a pear", transparent=True) and job.seed is not None
    assert job.prompt_full.endswith("pure white background, no shadow on the ground.")


def test_plan_opaque_picks_opaque_workflow(style, config):
    plan = build_plan({"id": "bg", "prompt": "a kitchen", "transparent": False, "size": "1920x1080"}, style, config)
    assert plan.job.workflow == "zimage_opaque" and plan.job.transparent is False


def test_plan_gemini_resolves_refs_against_repo(tmp_path, style, config):
    (tmp_path / "refs").mkdir()
    (tmp_path / "refs" / "a.png").write_bytes(b"x")
    plan = build_plan({"id": "hero", "prompt": "a hero", "backend": "gemini", "refs": ["refs/a.png"]},
                      style, config, ref_base=tmp_path)
    assert plan.is_gemini and plan.refs == [tmp_path / "refs" / "a.png"]
    assert plan.job.seed is None and plan.job.refs == ["refs/a.png"]
    assert plan.job.prompt_full.endswith("no shadow on the ground.")


@pytest.fixture
def template(tmp_path):
    """A game repo with one template picture: a red square on a transparent ground."""
    (tmp_path / "refs").mkdir()
    image = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    image.paste((200, 30, 30, 255), (10, 10, 30, 30))
    image.save(tmp_path / "refs" / "a.png")
    return "refs/a.png"


def test_plan_local_with_template_picture(tmp_path, template, style, config):
    def plan(**extra):
        return build_plan({"id": "x", "prompt": "a hero", "refs": [template], **extra}, style, config, ref_base=tmp_path)

    default = plan()
    assert default.job.backend == "local" and default.refs == [tmp_path / template]
    assert default.job.workflow == "zimage_ref_transparent" and default.job.refs == [template]
    assert default.job.strength == default.workflow.strength  # the workflow's own value ends up in the log
    assert style.reference_suffix not in default.job.prompt_full
    scene = plan(transparent=False, strength=0.4)
    assert scene.job.workflow == "zimage_ref_opaque" and scene.job.strength == 0.4
    assert "Vorlage a.png (Stärke 0.4)" in describe(scene)


def test_plan_takes_a_drawing_size(tmp_path, template, style, config):
    wish = {"id": "x", "prompt": "a street", "refs": [template], "size": "1080x2400", "transparent": False}
    usual = build_plan(wish, style, config, ref_base=tmp_path).job
    assert max(usual.gen_width, usual.gen_height) == 1024
    big = build_plan({**wish, "gen_size": "1008x2240"}, style, config, ref_base=tmp_path)
    assert (big.job.gen_width, big.job.gen_height, big.job.size) == (1008, 2240, "1080x2400")
    assert "1008x2240 -> Ziel 1080x2400" in describe(big)


@pytest.mark.parametrize("extra, message", [
    ({"gen_size": "1000x2240"}, "durch 16 teilbar"),
    ({"gen_size": "2048x2048"}, "zu groß"),
    ({"gen_size": "viel"}, "ungültig"),
    ({"gen_size": 1024}, "ungültig"),
    ({"gen_size": "1024x1024", "backend": "gemini"}, "nur lokal"),
    ({"refs": ["refs/a.png", "refs/a.png"]}, "genau eine Bildvorlage"),
    ({"workflow": "zimage_opaque"}, "nimmt keine Bildvorlage"),
    ({"workflow": "remove_bg"}, "erzeugt kein neues Bild"),
    ({"workflow": "zimage_ref_opaque", "refs": []}, "braucht eine Bildvorlage"),
    ({"strength": 0}, "über 0 und höchstens 1"),
    ({"strength": 1.5}, "über 0 und höchstens 1"),
    ({"strength": "viel"}, "über 0 und höchstens 1"),
    ({"strength": 0.5, "refs": []}, "nur lokal mit Bildvorlage"),
    ({"strength": 0.5, "backend": "gemini"}, "nur lokal mit Bildvorlage"),
])
def test_plan_rejects_bad_template_wishes(tmp_path, template, style, config, extra, message):
    with pytest.raises(PlanError, match=message):
        build_plan({"id": "x", "prompt": "p", "refs": [template], **extra}, style, config, ref_base=tmp_path)


def test_plan_kind_hint_never_switches_backend(style, config):
    plan = build_plan({"id": "chef", "prompt": "a chef", "kind": "character"}, style, config)
    assert plan.job.backend == "local" and "für Gemini gedacht" in plan.hint


@pytest.mark.parametrize("extra, message", [
    ({"variants": 0}, "zwischen 1 und 16"),
    ({"variants": True}, "zwischen 1 und 16"),
    ({"backend": "dalle"}, "backend 'dalle' unbekannt"),
    ({"transparent": "yes"}, "true oder false"),
    ({"transparent": False, "workflow": "zimage_transparent"}, "passt nicht zu Workflow"),
    ({"refs": ["missing.png"], "backend": "gemini"}, "Referenzbild missing.png fehlt"),
    ({"seed": 5, "backend": "gemini"}, "gilt nur lokal"),
    ({"prompt": " "}, "prompt fehlt"),
    ({"id": "Bad Id"}, "ungültig"),
    ({"size": "big"}, "ungültig"),
    ({"workflow": "nope"}, "nope.json fehlt"),
])
def test_plan_rejects_bad_wishes(style, config, extra, message):
    with pytest.raises(PlanError, match=message):
        build_plan({"id": "x", "prompt": "p", **extra}, style, config)


def test_gemini_budget_takes_whole_wishes_in_order(style, config):
    plans = [build_plan({"id": f"g{i}", "prompt": "p", "backend": "gemini", "variants": n}, style, config)
             for i, n in enumerate((2, 2, 1))]
    allowed, over = gemini_budget(plans, 3)
    assert [p.job.id for p in allowed] == ["g0", "g2"] and [p.job.id for p in over] == ["g1"]
    assert gemini_budget(plans, None) == (plans, [])


# --- run_batch --------------------------------------------------------------

def test_batch_generates_open_local_wishes_only(tmp_path, style, config):
    repo = game(tmp_path, wish("apple"), wish("pear", variants=2), wish("old", status="accepted"))
    runner = Runner(repo, style, config, comfy=FakeSession())
    summary = runner()
    assert [asset_id for asset_id, _ in summary.generated] == ["apple", "pear"]
    assert statuses(repo) == {"apple": "generated", "pear": "generated", "old": "accepted"}
    assert len(runner.comfy_session.prompts) == 3
    assert (repo / "assets_gen/candidates/pear/v2.png").exists()
    assert (repo / "assets_gen/candidates/.gdignore").exists()
    assert runner.questions == [] and summary.exit_code == 0


def test_batch_sends_the_template_once_and_starts_from_it(tmp_path, template, style, config):
    repo = game(tmp_path, wish("scene", refs=[template], transparent=False, strength=0.4, variants=2))
    runner = Runner(repo, style, config)
    assert runner().exit_code == 0
    session = runner.comfy_session
    assert session.uploads == ["scene_ref.png"] and len(session.prompts) == 2
    for prompt in session.prompts:
        by_title = {node["_meta"]["title"]: node["inputs"] for node in prompt.values()}
        assert by_title["IN_IMAGE"]["image"] == "scene_ref.png" and by_title["IN_SEED"]["denoise"] == 0.4
    with Image.open(io.BytesIO(session.pictures[0])) as sent:  # the VAE sees no transparency: white, not black
        assert sent.mode == "RGB" and sent.getpixel((0, 0)) == (255, 255, 255) and sent.getpixel((20, 20)) == (200, 30, 30)
    assert gen_asset.main(["accept", "--repo", str(repo), "--id", "scene", "--variant", "2"]) == 0
    entry = log.latest(repo, "scene")
    assert entry["refs"] == [template] and entry["strength"] == 0.4 and entry["workflow"] == "zimage_ref_opaque"


def test_batch_unreadable_template_fails_only_its_wish(tmp_path, style, config):
    repo = game(tmp_path, wish("scene", refs=["broken.png"]), wish("apple"))
    (repo / "broken.png").write_bytes(b"x")
    summary = Runner(repo, style, config)()
    assert summary.failed == [("scene", "Bildvorlage broken.png ist kein lesbares Bild.")]
    assert statuses(repo) == {"scene": "open", "apple": "generated"}


def test_batch_comfy_down_aborts_without_gemini(tmp_path, style, config, key):
    repo = game(tmp_path, wish("apple"), wish("hero", backend="gemini"))
    runner = Runner(repo, style, config)
    summary = runner(comfy_url="http://127.0.0.1:9")
    assert summary.aborted and summary.exit_code == 3
    assert runner.gemini_session.bodies == [] and runner.questions == []
    assert statuses(repo) == {"apple": "open", "hero": "open"}


def test_batch_gemini_only_runs_without_comfy(tmp_path, style, config, key):
    repo = game(tmp_path, wish("hero", backend="gemini"))
    runner = Runner(repo, style, config)
    summary = runner(comfy_url="http://127.0.0.1:9")
    assert summary.gemini_images == 1 and statuses(repo) == {"hero": "generated"}
    meta = json.loads((repo / "assets_gen/candidates/hero/meta.json").read_text(encoding="utf-8"))
    assert meta["candidates"][0]["needs_bg_removal"] is True


def test_batch_asks_before_gemini_and_counts_images(tmp_path, style, config, key):
    repo = game(tmp_path, wish("apple"), wish("hero", backend="gemini", variants=2), wish("boss", backend="gemini"))
    runner = Runner(repo, style, config)
    summary = runner()
    assert runner.questions == ["3 Gemini-Bild(er) erzeugen?"]
    assert any("Gemini: 3 Bild(er) für 2" in line for line in runner.output)
    assert summary.gemini_images == 3 and len(runner.gemini_session.bodies) == 3
    assert runner.comfy_session.uploads == ["hero_v1.png", "hero_v2.png", "boss_v1.png"]  # freigestellt
    assert set(statuses(repo).values()) == {"generated"}


def test_batch_gemini_declined_runs_local_and_leaves_gemini_open(tmp_path, style, config, key):
    repo = game(tmp_path, wish("apple"), wish("hero", backend="gemini"))
    runner = Runner(repo, style, config, answer=False)
    summary = runner()
    assert runner.gemini_session.bodies == []
    assert summary.skipped == [("hero", "Gemini nicht bestätigt")]
    assert statuses(repo) == {"apple": "generated", "hero": "open"}


def test_batch_yes_skips_question_and_max_gemini_is_hard(tmp_path, style, config, key):
    repo = game(tmp_path, wish("a", backend="gemini", variants=2), wish("b", backend="gemini", variants=2))
    runner = Runner(repo, style, config)
    summary = runner(yes=True, max_gemini=3)
    assert runner.questions == [] and len(runner.gemini_session.bodies) == 2
    assert summary.skipped == [("b", "über --max-gemini 3")]
    assert statuses(repo) == {"a": "generated", "b": "open"}


def test_batch_max_gemini_zero_means_no_gemini(tmp_path, style, config, key):
    repo = game(tmp_path, wish("a", backend="gemini"))
    runner = Runner(repo, style, config)
    runner(yes=True, max_gemini=0)
    assert runner.gemini_session.bodies == [] and statuses(repo) == {"a": "open"}


def test_batch_without_key_fails_gemini_but_runs_local(tmp_path, style, config):
    repo = game(tmp_path, wish("apple"), wish("hero", backend="gemini"))
    summary = Runner(repo, style, config)()
    assert summary.failed == [("hero", "GEMINI_API_KEY ist nicht gesetzt")]
    assert statuses(repo) == {"apple": "generated", "hero": "open"} and summary.exit_code == 1


def test_batch_collects_bad_wishes_and_goes_on(tmp_path, style, config):
    repo = game(tmp_path, wish("Bad Id"), wish("apple"), wish("apple"), wish("pear", workflow="nope"))
    summary = Runner(repo, style, config, comfy=FakeSession())()
    reasons = dict(summary.failed)
    assert "ungültig" in reasons["Bad Id"] and "mehrfach" in reasons["apple"] and "nope.json" in reasons["pear"]
    assert summary.generated[0][0] == "apple" and summary.exit_code == 1


def test_batch_only_and_unknown_id(tmp_path, style, config):
    repo = game(tmp_path, wish("apple"), wish("pear"))
    summary = Runner(repo, style, config, comfy=FakeSession())(only=["pear", "kiwi"])
    assert [a for a, _ in summary.generated] == ["pear"]
    assert summary.failed == [("kiwi", "steht nicht in der Wunschliste")]
    assert statuses(repo) == {"apple": "open", "pear": "generated"}


def test_batch_dry_run_changes_nothing(tmp_path, style, config, key):
    repo = game(tmp_path, wish("apple"), wish("hero", backend="gemini"))
    runner = Runner(repo, style, config)
    runner(dry_run=True)
    assert runner.comfy_session.prompts == [] and runner.gemini_session.bodies == [] and runner.questions == []
    assert statuses(repo) == {"apple": "open", "hero": "open"}
    assert "Probelauf: nichts erzeugt." in runner.output


def test_set_status_keeps_other_fields_and_wishes(tmp_path):
    repo = game(tmp_path, wish("apple", notes="Obstschale ä"), wish("pear"))
    assert requests_file.set_status(repo, "apple", "generated")
    wishes = requests_file.load(repo)
    assert wishes[0] == {**wish("apple", notes="Obstschale ä"), "status": "generated"} and wishes[1] == wish("pear")
    assert not requests_file.set_status(repo, "kiwi", "generated")
    with pytest.raises(ValueError):
        requests_file.set_status(repo, "apple", "done")


# --- CLI --------------------------------------------------------------------

def test_cli_batch_needs_wish_list(tmp_path, capsys):
    assert gen_asset.main(["batch", "--game", "comic-kitchen", "--repo", str(tmp_path)]) == 2
    assert "Keine Wunschliste" in capsys.readouterr().out


def test_cli_batch_broken_wish_list(tmp_path, capsys):
    (tmp_path / "assets_gen").mkdir()
    requests_file.requests_path(tmp_path).write_text("{}", encoding="utf-8")
    assert gen_asset.main(["batch", "--game", "comic-kitchen", "--repo", str(tmp_path)]) == 2
    assert "Liste von Wünschen" in capsys.readouterr().out


def test_cli_batch_comfy_down(tmp_path, capsys):
    repo = game(tmp_path, wish("apple"))
    assert gen_asset.main(["batch", "--game", "comic-kitchen", "--repo", str(repo)]) == 3
    out = capsys.readouterr().out
    assert "nichts auf Gemini umgestellt" in out


def test_ask_without_console_says_no(monkeypatch, capsys):
    def no_console(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_console)
    assert gen_asset.ask("2 Gemini-Bild(er) erzeugen?") is False
    monkeypatch.setattr("builtins.input", lambda prompt: "j")
    assert gen_asset.ask("?") is True


def test_accept_marks_wish_accepted(tmp_path, style, config):
    repo = game(tmp_path, wish("apple"))
    Runner(repo, style, config, comfy=FakeSession())()
    assert gen_asset.main(["accept", "--repo", str(repo), "--id", "apple", "--variant", "1"]) == 0
    assert statuses(repo) == {"apple": "accepted"}
    assert (repo / "assets/apple.png").exists()


def test_full_prompt_blocks_in_order():
    from pipeline.styles import Style

    style = Style(game="g", prompt_prefix="Prefix: ", prompt_suffix=". Suffix", negative="", padding_pct=0,
                  default_size="64x64", default_workflow="w", gemini_for=(), kinds={"icon": "Icon block."},
                  transparent_suffix="White.", reference_suffix="Ref.")
    assert style.full_prompt(" a coin. ") == "Prefix: a coin. Suffix"
    assert style.full_prompt("a coin", transparent=True, kind="icon", with_refs=True) == \
        "Prefix: a coin. Suffix. Icon block. Ref. White."
    assert style.full_prompt("a coin", kind="unknown") == "Prefix: a coin. Suffix"


def test_plan_kind_block_and_unknown_kind_hint(style, config):
    from dataclasses import replace

    with_kinds = replace(style, kinds={"flat": "Flat 2D drawing."})
    assert "Flat 2D drawing." in build_plan({"id": "x", "prompt": "p", "kind": "flat"}, with_kinds, config).job.prompt_full
    assert "keinen Baustein" in build_plan({"id": "x", "prompt": "p", "kind": "odd"}, with_kinds, config).hint


def test_wish_list_with_bom_from_powershell(tmp_path):
    (tmp_path / "assets_gen").mkdir()
    requests_file.requests_path(tmp_path).write_bytes(b"\xef\xbb\xbf" + json.dumps([wish("apple")]).encode())
    assert requests_file.load(tmp_path)[0]["id"] == "apple"
    assert requests_file.set_status(tmp_path, "apple", "generated")
    assert not requests_file.requests_path(tmp_path).read_bytes().startswith(b"\xef\xbb\xbf")
