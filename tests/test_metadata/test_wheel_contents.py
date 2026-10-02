"""Exercise wheel verification with intentionally broken archive artifacts."""
from __future__ import annotations

import importlib.util
import base64
import csv
import hashlib
import io
from pathlib import Path
import stat
import warnings
import zipfile

import pytest


SPEC = importlib.util.spec_from_file_location(
    "check_wheel", Path(__file__).resolve().parents[2] / "scripts/check_wheel.py")
wheel_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wheel_module)


@pytest.fixture
def product(tmp_path):
    (tmp_path / "pyproject.toml").write_text('''
[project]
name = "tof-sims-studio"
version = "0.1.0"
requires-python = ">=3.10"
dependencies = ["numpy>=1.24", "demo_pkg>=1.0,<2; python_version < '3.11'"]
[project.optional-dependencies]
plugins = ["plugin-extra>=1; sys_platform == 'win32'"]
[project.scripts]
tof-sims-studio = "tof_sims_studio:main"
[project.gui-scripts]
tof-sims-studio-gui = "tof_sims_studio:main"
''', encoding="utf-8")
    files = {
        "tof_sims_studio/__init__.py": b'__version__ = "0.1.0"\n',
        "tof_sims_studio/core/model.py": b"class Model: pass\n",
        "tof_sims_studio/web/js/components/dialog.js": b"export const label = 'test';\n",
        "tof_sims_studio/resources/tofdr/fallback.csv": b"mass,label\n1,H\n",
        "tof_sims_studio/resources/icons/app.png": b"test-icon",
    }
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # These are outside the deliverable and must never become expected files.
    for name in ("Examples/secret.raw", ".venv/environment.py", ".validation/report.json",
                 "tof_sims_studio/__pycache__/model.pyc"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a wheel asset")
    return tmp_path, files


DEFAULT_METADATA = '''Metadata-Version: 2.4
Name: tof-sims-studio
Version: 0.1.0
Requires-Python: >=3.10
Requires-Dist: numpy>=1.24
Requires-Dist: demo_pkg>=1.0,<2; python_version < "3.11"
Provides-Extra: plugins
Requires-Dist: plugin-extra>=1; sys_platform == "win32" and extra == "plugins"

'''


def make_wheel(root, files, *, extra=(), symlink=None, metadata_overrides=None, record_edit=None):
    wheel = root / "tof_sims_studio-0.1.0-py3-none-any.whl"
    metadata = {
        "METADATA": DEFAULT_METADATA,
        "WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        "entry_points.txt": "[console_scripts]\ntof-sims-studio = tof_sims_studio:main\n"
                            "[gui_scripts]\ntof-sims-studio-gui = tof_sims_studio:main\n",
        "top_level.txt": "tof_sims_studio\n",
    }
    metadata.update(metadata_overrides or {})
    content = dict(files)
    for name, value in metadata.items():
        content[f"tof_sims_studio-0.1.0.dist-info/{name}"] = value.encode("utf-8")
    record_name = "tof_sims_studio-0.1.0.dist-info/RECORD"
    rows = [[name, "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode(), str(len(data))]
            for name, data in content.items()]
    rows.append([record_name, "", ""])
    if record_edit:
        rows = record_edit(rows)
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    content[record_name] = stream.getvalue().encode("utf-8")
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in content.items():
            archive.writestr(name, data)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            for name, data in extra:
                # ZipInfo(name) normalizes backslashes on Windows. Preserve the
                # deliberately malformed archive name to test the checker.
                member = zipfile.ZipInfo()
                member.filename = name
                archive.writestr(member, data)
        if symlink:
            member = zipfile.ZipInfo(symlink)
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(member, "outside")
    return wheel


def test_accepts_current_modules_and_nested_assets_without_reading_workspace_data(product):
    root, files = product
    result = wheel_module.check_wheel(make_wheel(root, files), root)
    assert result["status"] == "passed"
    assert result["python_files"] == 2
    assert result["resource_files"] == 3
    assert len(result["sha256"]) == 64


@pytest.mark.parametrize("missing", ["tof_sims_studio/core/model.py",
                                    "tof_sims_studio/web/js/components/dialog.js",
                                    "tof_sims_studio/resources/icons/app.png"])
def test_rejects_missing_source_or_resource(product, missing):
    root, files = product
    with pytest.raises(ValueError, match="missing="):
        wheel_module.check_wheel(make_wheel(root, {k: v for k, v in files.items() if k != missing}), root)


def test_rejects_stale_built_bytes(product):
    root, files = product
    changed = {**files, "tof_sims_studio/core/model.py": b"stale version"}
    with pytest.raises(ValueError, match="bytes differ"):
        wheel_module.check_wheel(make_wheel(root, changed), root)


@pytest.mark.parametrize("unexpected", ["Examples/sample.raw", ".venv/environment.py",
                                       ".validation/report.json", "tests/test_example.py",
                                       "tof_sims_studio/__pycache__/model.pyc",
                                       "tof_sims_studio/retired.py"])
def test_rejects_data_runtime_caches_and_stale_modules(product, unexpected):
    root, files = product
    with pytest.raises(ValueError, match="unexpected="):
        wheel_module.check_wheel(make_wheel(root, files, extra=[(unexpected, b"bad")]), root)


@pytest.mark.parametrize("unsafe", ["../escape.py", "/absolute.py", "C:/escape.py",
                                   "tof_sims_studio/./extra.py", "tof_sims_studio\\extra.py"])
def test_rejects_unsafe_archive_paths(product, unsafe):
    root, files = product
    with pytest.raises(ValueError, match="Unsafe wheel member"):
        wheel_module.check_wheel(make_wheel(root, files, extra=[(unsafe, b"bad")]), root)


def test_rejects_duplicate_names(product):
    root, files = product
    with pytest.raises(ValueError, match="Duplicate"):
        wheel_module.check_wheel(make_wheel(root, files, extra=[next(iter(files.items()))]), root)


def test_rejects_archive_symlinks(product):
    root, files = product
    with pytest.raises(ValueError, match="Symlink"):
        wheel_module.check_wheel(make_wheel(root, files, symlink="tof_sims_studio/link.py"), root)


def test_rejects_unapproved_product_data(product):
    root, files = product
    (root / "tof_sims_studio/patient.raw").write_bytes(b"data")
    with pytest.raises(ValueError, match="Unexpected product asset"):
        wheel_module.check_wheel(make_wheel(root, files), root)


@pytest.mark.parametrize("before, after", [
    ("Name: tof-sims-studio", "Name: different-distribution"),
    ("Version: 0.1.0", "Version: 9.9.9"),
    ("Requires-Python: >=3.10", "Requires-Python: >=3.8"),
    ("Requires-Dist: numpy>=1.24\n", ""),
    ("Requires-Dist: numpy>=1.24", "Requires-Dist: numpy>=99"),
    ('python_version < "3.11"', 'python_version > "3.11"'),
    ('extra == "plugins"', 'extra == "other"'),
    ("Provides-Extra: plugins", "Provides-Extra: unexpected"),
    ("Name: tof-sims-studio", "Name: tof-sims-studio\nName: tof-sims-studio"),
    ("Metadata-Version: 2.4", "Metadata-Version: broken"),
])
def test_rejects_distribution_metadata_drift(product, before, after):
    root, files = product
    wheel = make_wheel(root, files, metadata_overrides={"METADATA": DEFAULT_METADATA.replace(before, after)})
    with pytest.raises(ValueError):
        wheel_module.check_wheel(wheel, root)


def test_accepts_normalized_dependency_names_specifiers_and_marker_quotes(product):
    root, files = product
    normalized = DEFAULT_METADATA.replace('demo_pkg>=1.0,<2; python_version < "3.11"',
                                           "DEMO.PKG < 2, >= 1; python_version < '3.11'")
    wheel = make_wheel(root, files, metadata_overrides={"METADATA": normalized})
    assert wheel_module.check_wheel(wheel, root)["status"] == "passed"


@pytest.mark.parametrize("source_marker, wheel_marker, equivalent", [
    ("sys_platform == 'win32'", "extra == 'plugins' and sys_platform == 'win32'", True),
    ("sys_platform == 'win32' and python_version >= '3.10'",
     "python_version >= '3.10' and (extra == 'plugins' and sys_platform == 'win32')", True),
    ("sys_platform == 'win32' or sys_platform == 'linux'",
     "extra == 'plugins' and (sys_platform == 'linux' or sys_platform == 'win32')", True),
    ("sys_platform == 'win32' or sys_platform == 'linux'",
     "extra == 'plugins' and sys_platform == 'linux' or sys_platform == 'win32'", False),
    ("platform_release == '(and or)'",
     "extra == 'plugins' and platform_release == '(and or)'", True),
    ("platform_release == '(and or)'",
     "extra == 'plugins' and platform_release == '(or and)'", False),
])
def test_marker_reordering_preserves_group_precedence_and_quoted_values(
        product, source_marker, wheel_marker, equivalent):
    root, files = product
    pyproject = root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text("utf-8").replace("sys_platform == 'win32'", source_marker), "utf-8")
    metadata = DEFAULT_METADATA.replace('sys_platform == "win32" and extra == "plugins"', wheel_marker)
    wheel = make_wheel(root, files, metadata_overrides={"METADATA": metadata})
    if equivalent:
        assert wheel_module.check_wheel(wheel, root)["status"] == "passed"
    else:
        with pytest.raises(ValueError, match="Requires-Dist"):
            wheel_module.check_wheel(wheel, root)


@pytest.mark.parametrize("entry_points", [
    "[console_scripts]\ntof-sims-studio = nonexistent.module:main\n",
    "[console_scripts]\ntof-sims-studio = tof_sims_studio:main\n",
    "[console_scripts]\ntof-sims-studio = tof_sims_studio:main\ntof-sims-studio = wrong:main\n",
    "[DEFAULT]\ntof-sims-studio = tof_sims_studio:main\n[console_scripts]\n"
    "[gui_scripts]\ntof-sims-studio-gui = tof_sims_studio:main\n",
])
def test_rejects_wrong_missing_or_duplicate_entrypoints(product, entry_points):
    root, files = product
    wheel = make_wheel(root, files, metadata_overrides={"entry_points.txt": entry_points})
    with pytest.raises(ValueError, match="entry"):
        wheel_module.check_wheel(wheel, root)


def test_accepts_entrypoint_target_whitespace(product):
    root, files = product
    entries = "[console_scripts]\ntof-sims-studio = tof_sims_studio : main\n" \
              "[gui_scripts]\ntof-sims-studio-gui = tof_sims_studio : main\n"
    wheel = make_wheel(root, files, metadata_overrides={"entry_points.txt": entries})
    assert wheel_module.check_wheel(wheel, root)["status"] == "passed"


@pytest.mark.parametrize("damage", ["missing", "duplicate", "hash", "size", "own_hash", "weak", "columns"])
def test_rejects_record_damage_even_with_matching_product_bytes(product, damage):
    root, files = product

    def corrupt(rows):
        if damage == "missing":
            return rows[1:]
        if damage == "duplicate":
            return [*rows, rows[0]]
        if damage == "hash":
            rows[0][1] = "sha256=incorrect"
        elif damage == "size":
            rows[0][2] = "999999"
        elif damage == "own_hash":
            rows[-1][1] = rows[0][1]
        elif damage == "weak":
            rows[0][1] = "sha1=incorrect"
        elif damage == "columns":
            rows[0].pop()
        return rows

    wheel = make_wheel(root, files, record_edit=corrupt)
    with pytest.raises(ValueError, match="RECORD"):
        wheel_module.check_wheel(wheel, root)


@pytest.mark.parametrize("algorithm, permitted", [
    ("md5-sha1", False), ("sha224", False), ("sha512", True), ("blake2s", True),
])
def test_record_hash_algorithm_allowlist_rejects_composite_weak_hash(product, algorithm, permitted):
    root, files = product

    def change_hash(rows):
        content = files[rows[0][0]]
        try:
            digest = hashlib.new(algorithm, content).digest()
        except ValueError:
            # An unavailable forbidden algorithm must still be rejected by name.
            assert not permitted
            digest = b"unsupported"
        rows[0][1] = algorithm + "=" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        return rows

    wheel = make_wheel(root, files, record_edit=change_hash)
    if permitted:
        assert wheel_module.check_wheel(wheel, root)["status"] == "passed"
    else:
        with pytest.raises(ValueError, match="weak RECORD hash"):
            wheel_module.check_wheel(wheel, root)


def test_pyproject_only_change_invalidates_otherwise_current_wheel(product):
    root, files = product
    wheel = make_wheel(root, files)
    pyproject = root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text("utf-8").replace('"numpy>=1.24"', '"numpy>=2"'), "utf-8")
    with pytest.raises(ValueError, match="Requires-Dist"):
        wheel_module.check_wheel(wheel, root)


def test_dynamic_metadata_is_explicitly_outside_supported_contract(product):
    root, files = product
    pyproject = root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text("utf-8").replace('[project]', '[project]\ndynamic = ["version"]'), "utf-8")
    with pytest.raises(ValueError, match="dynamic"):
        wheel_module.check_wheel(make_wheel(root, files), root)


@pytest.mark.parametrize("field, value", [
    ("WHEEL", "Wheel-Version: 9.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"),
    ("WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: py3-none-any\n"),
    ("WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: cp312-none-any\n"),
    ("top_level.txt", "different_package\n"),
])
def test_rejects_install_layout_and_tag_metadata_drift(product, field, value):
    root, files = product
    with pytest.raises(ValueError):
        wheel_module.check_wheel(make_wheel(root, files, metadata_overrides={field: value}), root)


@pytest.mark.parametrize("tag", ["py2-none-any", "cp312-none-any"])
def test_rejects_self_consistent_tags_outside_project_python3_contract(product, tag):
    root, files = product
    wheel = make_wheel(root, files, metadata_overrides={
        "WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n",
    })
    wheel = wheel.rename(root / f"tof_sims_studio-0.1.0-{tag}.whl")
    with pytest.raises(ValueError, match="universal Python 3 wheel tag"):
        wheel_module.check_wheel(wheel, root)
