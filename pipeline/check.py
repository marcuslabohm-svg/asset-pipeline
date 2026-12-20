"""`gen_asset.py check`: is everything ready to generate?"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .comfy import (
    KNOWN_WORKFLOWS,
    RENAME_HINT,
    ComfyClient,
    ComfyUnreachable,
    Workflow,
    WorkflowError,
    load_workflow,
    object_info_choices,
)
from .config import Config
from .licenses import classify

EXIT_OK = 0
EXIT_COMFY_UNREACHABLE = 3
EXIT_WORKFLOW = 4
EXIT_NO_GEMINI_KEY = 5


@dataclass
class CheckReport:
    lines: list[str] = field(default_factory=list)
    comfy_ok: bool = False
    workflow_errors: int = 0
    gemini_missing: bool = False

    def ok(self, text: str) -> None:
        self.lines.append(f"  OK      {text}")

    def warn(self, text: str) -> None:
        self.lines.append(f"  WARNUNG {text}")

    def error(self, text: str) -> None:
        self.lines.append(f"  FEHLER  {text}")

    def head(self, text: str) -> None:
        self.lines.append(text)

    def exit_code(self, need_gemini: bool) -> int:
        if not self.comfy_ok:
            return EXIT_COMFY_UNREACHABLE
        if self.workflow_errors:
            return EXIT_WORKFLOW
        if self.gemini_missing and need_gemini:
            return EXIT_NO_GEMINI_KEY
        return EXIT_OK


def _gpu_summary(stats: dict[str, Any]) -> str:
    devices = stats.get("devices") or []
    if not devices:
        return "keine GPU gemeldet"
    device = devices[0]
    name = device.get("name", "?")
    vram = device.get("vram_total")
    return f"{name}, {vram / 1024**3:.1f} GB VRAM" if isinstance(vram, (int, float)) else name


def _check_workflow(report: CheckReport, workflow: Workflow, object_info: dict[str, Any] | None) -> None:
    issues = workflow.problems()
    for issue in issues:
        report.error(f"{workflow.path.name}: {issue}")
    if any("fehlt" in issue or "kommt" in issue for issue in issues):
        report.lines.append(f"          {RENAME_HINT}")

    for class_type, key, filename in workflow.model_files():
        verdict = classify(filename)
        if verdict.status == "forbidden":
            issues.append(filename)
            report.error(f"{workflow.path.name}: {filename} ist nicht erlaubt: {verdict.reason}")
        elif verdict.status == "unknown":
            report.warn(f"{workflow.path.name}: {filename}: {verdict.reason}. Assets werden als license_unchecked geloggt.")
        if object_info is not None:
            choices = object_info_choices(object_info, class_type, key)
            if choices is not None and filename not in choices:
                issues.append(filename)
                report.error(f"{workflow.path.name}: Modelldatei {filename} ({class_type}) fehlt in ComfyUI.")

    if object_info is not None:
        missing = sorted(workflow.class_types() - set(object_info))
        for class_type in missing:
            issues.append(class_type)
            report.error(f"{workflow.path.name}: Node-Typ {class_type} kennt ComfyUI nicht (Erweiterung fehlt?).")

    if issues:
        report.workflow_errors += 1
    else:
        models = ", ".join(sorted({classify(f).model or f for _, _, f in workflow.model_files()}))
        report.ok(f"{workflow.path.name} ({models})")


def run_check(config: Config, client_factory: Callable[[Config], ComfyClient] | None = None) -> CheckReport:
    report = CheckReport()
    client = (client_factory or (lambda c: ComfyClient(c.comfyui_url, c.comfyui_timeout_s)))(config)

    report.head("Konfiguration")
    if config.source:
        report.ok(f"{config.source.name} gelesen")
    else:
        report.warn("config.json fehlt, nutze Standardwerte (Vorlage: config.example.json)")
    report.ok(f"ComfyUI-Adresse {config.comfyui_url}")

    report.head("ComfyUI")
    object_info = None
    try:
        stats = client.system_stats()
        report.comfy_ok = True
        version = stats.get("system", {}).get("comfyui_version", "?")
        report.ok(f"erreichbar, Version {version}, {_gpu_summary(stats)}")
        object_info = client.object_info()
        report.ok(f"{len(object_info)} Node-Typen bekannt")
    except ComfyUnreachable as error:
        report.error(str(error))

    report.head("Workflows")
    workflows_dir = config.workflows_dir
    files = sorted(workflows_dir.glob("*.json"))
    names = {path.stem for path in files}
    if config.default_workflow not in names:
        report.workflow_errors += 1
        report.error(f"Standard-Workflow {config.default_workflow}.json fehlt in {workflows_dir}")
    for path in files:
        try:
            workflow = load_workflow(path)
        except WorkflowError as error:
            report.workflow_errors += 1
            report.error(str(error))
            continue
        _check_workflow(report, workflow, object_info)
    if object_info is None and files:
        report.warn("Node-Typen und Modelldateien nicht geprüft, weil ComfyUI nicht läuft")
    not_exported = [name for name in KNOWN_WORKFLOWS if name not in names and name != config.default_workflow]
    if not_exported:
        report.head(f"  Noch nicht exportiert (optional): {', '.join(not_exported)}")

    report.head("Gemini")
    if config.gemini_key_set:
        report.ok("GEMINI_API_KEY gesetzt")
    else:
        report.gemini_missing = True
        report.warn("GEMINI_API_KEY nicht gesetzt (nur nötig für --backend gemini)")
    return report
