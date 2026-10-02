from __future__ import annotations

from pathlib import Path
import sys

import pytest

import tof_sims_studio


EXPECTED_AUTHOR = "苏州国家实验室/刘嘉辉"


def test_package_exposes_release_author_metadata():
    assert tof_sims_studio.APP_AUTHOR == EXPECTED_AUTHOR
    assert tof_sims_studio.__author__ == EXPECTED_AUTHOR
    assert EXPECTED_AUTHOR in tof_sims_studio.APP_COPYRIGHT
    assert EXPECTED_AUTHOR in tof_sims_studio.__copyright__


def test_pyproject_declares_release_author():
    if sys.version_info < (3, 11):
        pytest.skip("tomllib is available in the release test environment on Python 3.11+")

    import tomllib

    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))

    assert pyproject["project"]["authors"] == [{"name": EXPECTED_AUTHOR}]
