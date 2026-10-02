"""Generated report names remain usable without changing source identifiers."""
import hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest

from tof_sims_studio.pipeline.auto_analyze import _reserve_next_package_root
from tof_sims_studio.results.naming import report_package_name


@pytest.mark.parametrize("prefix", ["analysis", "manual", "reviewed"])
def test_short_existing_package_names_are_preserved(prefix):
    assert report_package_name("008_TOF_Pos_Sample_led-Sapphire", prefix=prefix) == (
        f"{prefix}_008_TOF_Pos_Sample_led-Sapphire")


@pytest.mark.parametrize("stem", ["a" * 251, "蓝宝石" * 83, "🧪" * 120,
                                 "analysis. " * 30, "x/y\\z:*?<>|\"\x01", "", ".."])
@pytest.mark.parametrize("prefix", ["analysis", "manual", "reviewed"])
def test_long_unicode_or_unsafe_names_are_bounded_and_deterministic(stem, prefix):
    name = report_package_name(stem, prefix=prefix)
    assert name == report_package_name(stem, prefix=prefix)
    assert name.startswith(prefix + "_")
    assert name.endswith("_" + hashlib.sha256(stem.encode("utf-8")).hexdigest()[:12])
    assert len(name.encode("utf-8")) <= 120
    assert len(name.encode("utf-16-le")) // 2 <= 120
    assert not any(char in name for char in '<>:"/\\|?*')
    assert not any(ord(char) < 32 for char in name)
    assert not name.endswith((".", " ")) and Path(name).name == name


def test_truncation_and_character_replacement_keep_distinct_source_identities():
    common = "same-prefix-" * 30
    stems = [common + "a", common + "b", "a/b", "a\\b", "a_b"]
    assert len({report_package_name(stem, prefix="analysis") for stem in stems}) == len(stems)


def test_repeated_concurrent_packages_do_not_overwrite_existing_results(tmp_path):
    name = report_package_name("x" * 251, prefix="analysis")
    existing = _reserve_next_package_root(tmp_path / name)
    sentinel = existing / "evidence.json"
    sentinel.write_text("original evidence", encoding="utf-8")
    with ThreadPoolExecutor(max_workers=4) as executor:
        paths = list(executor.map(lambda _: _reserve_next_package_root(tmp_path / name), range(8)))
    assert len(set(paths)) == 8 and existing not in paths
    assert all(path.is_dir() for path in paths)
    assert all(len(path.name.encode("utf-8")) <= 124 for path in paths)
    assert sentinel.read_text(encoding="utf-8") == "original evidence"


@pytest.mark.parametrize("prefix", ["", "../report", "C:\\reports", "🧪", "x" * 33])
def test_report_prefix_cannot_introduce_paths(prefix):
    with pytest.raises(ValueError, match="report prefix"):
        report_package_name("sample", prefix=prefix)
