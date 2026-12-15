"""AGENTS.md requires every user-visible Qt string to be registered in both
languages. A missing zh_CN entry is invisible at runtime (translate falls back
to the English source) and to the existing UI tests, which compare a rendered
message against ``window._tr(<same key>)`` and therefore pass either way.
"""
from __future__ import annotations

import ast
from pathlib import Path

from tof_sims_studio.ui.i18n import _ZH_CN

PRODUCT = Path(__file__).resolve().parents[2] / "tof_sims_studio"
_TRANSLATORS = {"_tr", "translate"}


def _literal_arguments():
    for path in sorted(PRODUCT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name not in _TRANSLATORS:
                continue
            argument = node.args[0]
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                if argument.value:
                    yield path, node.lineno, argument.value


def test_every_translated_literal_is_registered_in_both_languages():
    missing = [
        f"{path.name}:{lineno}: {key!r}"
        for path, lineno, key in _literal_arguments()
        if key not in _ZH_CN
    ]
    assert not missing, "Register these strings in tof_sims_studio/ui/i18n.py:\n" + "\n".join(missing)
