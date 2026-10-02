"""Keep UI/web frameworks and orchestration out of reusable scientific layers."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest


PRODUCT = Path(__file__).resolve().parents[2] / "tof_sims_studio"
RULES = {
    "core": ("tof_sims_studio.pipeline", "tof_sims_studio.reporting",),
    "pipeline": (),
    "results": (),
    "validation": (),
}
PRESENTATION = (
    "tof_sims_studio.ui", "tof_sims_studio.server", "tof_sims_studio.workers",
    "tof_sims_studio.app_controller", "qtpy", "PySide6", "PyQt6", "PyQt5",
    "napari", "fastapi",
)
# Existing compatibility edge, documented in MAINTENANCE.md. Moving the RAW
# summary builder also moves vendor filtering shared with depth_profile; do it
# only with numerical parity evidence. This exception cannot spread to new files.
LEGACY_IMPORTS = {
    "core/analysis/peak_integration.py": "tof_sims_studio.pipeline.peak_annotation",
}


@pytest.mark.parametrize("layer", RULES)
def test_scientific_layers_have_no_presentation_dependencies(layer):
    violations = []
    for path in sorted((PRODUCT / layer).rglob("*.py")):
        relative = path.relative_to(PRODUCT)
        package = ["tof_sims_studio", *relative.parts[:-1]]
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                prefix = node.module or ""
                if node.level:
                    parents = package[:len(package) - node.level + 1]
                    prefix = ".".join([*parents, *([prefix] if prefix else [])])
                names = [prefix, *(f"{prefix}.{alias.name}" for alias in node.names)]
            for name in names:
                legacy = LEGACY_IMPORTS.get(relative.as_posix())
                if legacy and (name == legacy or name.startswith(legacy + ".")):
                    continue
                if any(name == banned or name.startswith(banned + ".")
                       for banned in (*PRESENTATION, *RULES[layer])):
                    violations.append(f"{relative.as_posix()}:{node.lineno}: {name}")
    assert not violations, "Move presentation/orchestration out of scientific layers:\n" + "\n".join(violations)
