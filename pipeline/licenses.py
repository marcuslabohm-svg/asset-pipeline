"""Which model files may be used for commercial game assets.

Matched by file name (lower case, without folder). A file counts as allowed when its name starts
with one of the prefixes below. Forbidden prefixes are checked first.
"""
from __future__ import annotations

from dataclasses import dataclass

MODEL_EXTENSIONS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft")

# prefix -> (model name for the log, license)
ALLOWED_MODELS: dict[str, tuple[str, str]] = {
    "z_image_turbo": ("z_image_turbo", "Apache-2.0"),
    "z_image": ("z_image", "Apache-2.0"),
    "qwen_3_4b": ("qwen_3_4b (Text-Encoder Z-Image)", "Apache-2.0"),
    "ae.": ("ae (VAE von Flux.1 Schnell / Z-Image)", "Apache-2.0"),
    "sd_xl_base_1.0": ("sdxl_base_1.0", "CreativeML-OpenRAIL++-M"),
    "sdxl_vae": ("sdxl_vae", "MIT"),
    "flux1-schnell": ("flux1_schnell", "Apache-2.0"),
    "flux1_schnell": ("flux1_schnell", "Apache-2.0"),
    "birefnet": ("birefnet", "MIT"),
    "qwen_image": ("qwen_image", "Apache-2.0"),
    "qwen_2.5_vl_7b": ("qwen_2.5_vl_7b (Text-Encoder Qwen-Image)", "Apache-2.0"),
    "t5xxl": ("t5xxl (Text-Encoder Flux)", "Apache-2.0"),
    "clip_l": ("clip_l (Text-Encoder)", "MIT"),
    # Bild zu 3D (ComfyUI ab 0.42, Comfy-Org-Pakete), geprüft 2026-12-21
    "trellis_2": ("trellis_2 (Microsoft TRELLIS.2)", "MIT"),
    "pixal3d": ("pixal3d", "MIT"),
    "dino_v3": ("dino_v3 (Bild-Encoder für TRELLIS.2/Pixal3D)", "DINOv3-License"),
}

# prefix -> reason
FORBIDDEN_MODELS: dict[str, str] = {
    "flux1-dev": "Flux.1 Dev ist nur nicht-kommerziell lizenziert",
    "flux1_dev": "Flux.1 Dev ist nur nicht-kommerziell lizenziert",
    "rmbg": "RMBG-2.0 ist nur nicht-kommerziell lizenziert",
}


@dataclass(frozen=True)
class LicenseVerdict:
    filename: str
    status: str  # "allowed" | "forbidden" | "unknown"
    model: str = ""
    license: str = ""
    reason: str = ""


def is_model_file(value: object) -> bool:
    return isinstance(value, str) and value.lower().endswith(MODEL_EXTENSIONS)


def classify(filename: str) -> LicenseVerdict:
    name = filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for prefix, reason in FORBIDDEN_MODELS.items():
        if name.startswith(prefix):
            return LicenseVerdict(filename, "forbidden", reason=reason)
    # Longest prefix first, so "z_image_turbo" wins over "z_image".
    for prefix in sorted(ALLOWED_MODELS, key=len, reverse=True):
        if name.startswith(prefix):
            model, license_id = ALLOWED_MODELS[prefix]
            return LicenseVerdict(filename, "allowed", model=model, license=license_id)
    return LicenseVerdict(filename, "unknown", reason="Lizenz nicht geprüft (nicht in ALLOWED_MODELS)")
