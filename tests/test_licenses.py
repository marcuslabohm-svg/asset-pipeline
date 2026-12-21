import pytest

from pipeline.licenses import classify, is_model_file


@pytest.mark.parametrize(
    "filename, model, license_id",
    [
        ("z_image_turbo_bf16.safetensors", "z_image_turbo", "Apache-2.0"),
        ("z_image_bf16.safetensors", "z_image", "Apache-2.0"),
        ("sd_xl_base_1.0.safetensors", "sdxl_base_1.0", "CreativeML-OpenRAIL++-M"),
        ("flux1-schnell-fp8.safetensors", "flux1_schnell", "Apache-2.0"),
        ("birefnet_v2_dis5k_bf16.safetensors", "birefnet", "MIT"),
        ("subfolder\\qwen_3_4b.safetensors", "qwen_3_4b (Text-Encoder Z-Image)", "Apache-2.0"),
        ("trellis_2_shape_vae_bf16.safetensors", "trellis_2 (Microsoft TRELLIS.2)", "MIT"),
        ("pixal3d_multiview_int8_convrot.safetensors", "pixal3d", "MIT"),
        ("dino_v3_L_naf_fp32.safetensors", "dino_v3 (Bild-Encoder für TRELLIS.2/Pixal3D)", "DINOv3-License"),
    ],
)
def test_allowed(filename, model, license_id):
    verdict = classify(filename)
    assert (verdict.status, verdict.model, verdict.license) == ("allowed", model, license_id)


@pytest.mark.parametrize("filename", ["flux1-dev-fp8.safetensors", "RMBG-2.0.safetensors"])
def test_forbidden(filename):
    assert classify(filename).status == "forbidden"


def test_unknown_lora_is_unchecked():
    verdict = classify("cartoon_style_lora.safetensors")
    assert verdict.status == "unknown"
    assert "nicht geprüft" in verdict.reason


def test_is_model_file():
    assert is_model_file("x.safetensors")
    assert not is_model_file("a banana")
    assert not is_model_file(1024)
