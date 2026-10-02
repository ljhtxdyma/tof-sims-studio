"""Check a built wheel against the current product sources and resources.

This reads the archive without extracting it or importing product code. Build
first with ``python -m pip wheel --no-deps --wheel-dir dist .``, then pass the
wheel path. No vendor data, generated validation artifacts or runtime is read.
The project uses static PEP 621 metadata; dynamic metadata is rejected. The
checker requires the project's development dependencies, including tomli on
Python 3.10, and compares PEP 508 requirements using packaging's normalization.
"""
from __future__ import annotations

import argparse
import base64
import configparser
import csv
from email import policy
from email.parser import BytesParser
import hashlib
from importlib.metadata import EntryPoint
import io
import json
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import parse_tag
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: declared in the dev extra.
    import tomli as tomllib


PACKAGE = "tof_sims_studio"
RESOURCE_SUFFIXES = {".csv", ".ico", ".png", ".html", ".css", ".js", ".webmanifest"}
METADATA_FILES = {"METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD"}
RECORD_HASHES = {"sha256", "sha384", "sha512", "sha3_256", "sha3_384", "sha3_512", "blake2b", "blake2s"}


def _one_header(headers, name: str) -> str:
    values = headers.get_all(name, [])
    if len(values) != 1:
        raise ValueError(f"Wheel metadata requires exactly one {name}")
    return str(values[0])


def _entry_points(groups: dict[str, dict[str, str]]) -> dict:
    normalized = {}
    for group, entries in groups.items():
        for name, value in entries.items():
            try:
                entry = EntryPoint(name=name, value=value, group=group)
                target = (entry.module, entry.attr, tuple(sorted(entry.extras)))
            except (AttributeError, ValueError) as exc:
                raise ValueError(f"Invalid entry point {group}/{name}: {value}") from exc
            normalized[group, name] = target
    return normalized


def _marker_key(marker: Marker | None) -> tuple | None:
    """Normalize commutative/associative Boolean groups, preserving precedence.

    Parse only packaging's validated public string representation. Quoted
    values stay opaque, including any parentheses or Boolean words they hold.
    This proves reorderings of AND/OR groups, not arbitrary logical equivalence.
    """
    if marker is None:
        return None
    tokens, atom = [], []
    for match in re.finditer(r'''("[^"]*"|'[^']*')|([()]|\band\b|\bor\b)|(.)''', str(marker)):
        if match.group(2):
            if atom:
                value = "".join(atom).strip()
                if value:
                    tokens.append(value)
                atom = []
            tokens.append(match.group(2))
        else:
            atom.append(match.group())
    if "".join(atom).strip():
        tokens.append("".join(atom).strip())
    position = 0

    def group(operator, children):
        flattened = set()
        for child in children:
            flattened.update(child[1:] if child[0] == operator else (child,))
        ordered = tuple(sorted(flattened))
        return ordered[0] if len(ordered) == 1 else (operator, *ordered)

    def expression(operator):
        nonlocal position
        child = (lambda: expression("and")) if operator == "or" else term
        children = [child()]
        while position < len(tokens) and tokens[position] == operator:
            position += 1
            children.append(child())
        return group(operator, children)

    def term():
        nonlocal position
        token = tokens[position]
        position += 1
        if token == "(":
            value = expression("or")
            if position >= len(tokens) or tokens[position] != ")":
                raise ValueError("Unbalanced normalized dependency marker")
            position += 1
            return value
        return ("atom", token)

    result = expression("or")
    if position != len(tokens):
        raise ValueError("Unexpected normalized dependency marker tokens")
    return result


def _requirement_key(requirement: Requirement) -> tuple:
    # Use normalized public components. Requirement hashes have differed for
    # equivalent mixed-case names in supported packaging versions.
    return (canonicalize_name(requirement.name),
            frozenset(canonicalize_name(extra) for extra in requirement.extras),
            requirement.specifier, requirement.url, _marker_key(requirement.marker))


def _check_distribution_metadata(archive, metadata_root: str, source_root: Path,
                                 wheel_path: Path) -> None:
    with (source_root / "pyproject.toml").open("rb") as stream:
        project = tomllib.load(stream)["project"]
    if project.get("dynamic"):
        raise ValueError("Wheel checker requires static project metadata; dynamic fields unsupported")
    metadata = BytesParser(policy=policy.default).parsebytes(archive.read(f"{metadata_root}/METADATA"))
    name = canonicalize_name(_one_header(metadata, "Name"))
    version = Version(_one_header(metadata, "Version"))
    if name != canonicalize_name(project["name"]) or version != Version(project["version"]):
        raise ValueError("Wheel Name/Version differ from pyproject.toml")
    metadata_version = Version(_one_header(metadata, "Metadata-Version"))
    if metadata_version.major != 2 or metadata_version < Version("2.1"):
        raise ValueError("Expected Metadata-Version 2.1 or later in the 2.x format")
    expected_python = SpecifierSet(project.get("requires-python", ""))
    actual_python = SpecifierSet(_one_header(metadata, "Requires-Python"))
    if actual_python != expected_python:
        raise ValueError("Wheel Requires-Python differs from pyproject.toml")
    if "description" in project and _one_header(metadata, "Summary") != project["description"]:
        raise ValueError("Wheel Summary differs from pyproject.toml")

    extras = project.get("optional-dependencies", {})
    declared_extras = {canonicalize_name(extra) for extra in extras}
    if {canonicalize_name(str(extra)) for extra in metadata.get_all("Provides-Extra", [])} != declared_extras:
        raise ValueError("Wheel Provides-Extra differs from pyproject.toml")
    requirements = [Requirement(value) for value in project.get("dependencies", [])]
    for extra, dependencies in extras.items():
        for value in dependencies:
            requirement = Requirement(value)
            marker = f'extra == "{canonicalize_name(extra)}"'
            if requirement.marker is not None:
                marker = f"({requirement.marker}) and {marker}"
            requirement.marker = Marker(marker)
            requirements.append(requirement)
    expected = {_requirement_key(value): str(value) for value in requirements}
    actual = {_requirement_key(value): str(value) for value in
              (Requirement(str(text)) for text in metadata.get_all("Requires-Dist", []))}
    if actual.keys() != expected.keys():
        raise ValueError("Wheel Requires-Dist differs from pyproject.toml: "
                         f"missing={sorted(expected[key] for key in expected.keys() - actual.keys())}, "
                         f"unexpected={sorted(actual[key] for key in actual.keys() - expected.keys())}")

    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    try:
        parser.read_string(archive.read(f"{metadata_root}/entry_points.txt").decode("utf-8"))
    except configparser.Error as exc:
        raise ValueError(f"Invalid wheel entry_points.txt: {exc}") from exc
    if parser.defaults():
        raise ValueError("Wheel entry points must not inherit DEFAULT values")
    groups = {name: dict(values) for name, values in project.get("entry-points", {}).items()}
    for field, group in (("scripts", "console_scripts"), ("gui-scripts", "gui_scripts")):
        if project.get(field):
            groups[group] = project[field]
    actual_groups = {section: dict(parser[section]) for section in parser.sections()}
    if _entry_points(actual_groups) != _entry_points(groups):
        raise ValueError("Wheel entry points differ from pyproject.toml")
    top_level = archive.read(f"{metadata_root}/top_level.txt").decode("utf-8").split()
    if top_level != [PACKAGE]:
        raise ValueError("Unexpected wheel top_level.txt")

    wheel_name, wheel_version, _, filename_tags = parse_wheel_filename(wheel_path.name)
    directory_name, directory_version = metadata_root.removesuffix(".dist-info").rsplit("-", 1)
    if (wheel_name != name or wheel_version != version
            or canonicalize_name(directory_name) != name or Version(directory_version) != version):
        raise ValueError("Wheel filename/dist-info identity differs from project metadata")
    wheel = BytesParser(policy=policy.default).parsebytes(archive.read(f"{metadata_root}/WHEEL"))
    if _one_header(wheel, "Wheel-Version") != "1.0" or _one_header(wheel, "Root-Is-Purelib").lower() != "true":
        raise ValueError("Expected a version 1.0 pure-Python wheel")
    metadata_tags = set().union(*(parse_tag(str(tag)) for tag in wheel.get_all("Tag", [])))
    if filename_tags != metadata_tags:
        raise ValueError("Wheel tags differ from its filename")
    if filename_tags != parse_tag("py3-none-any"):
        raise ValueError("This project requires the universal Python 3 wheel tag py3-none-any")


def _check_record(archive, metadata_root: str, files: set[str]) -> None:
    record_name = f"{metadata_root}/RECORD"
    rows = list(csv.reader(io.StringIO(archive.read(record_name).decode("utf-8"), newline="")))
    if any(len(row) != 3 for row in rows):
        raise ValueError("Invalid RECORD row: expected path, hash and size")
    if len({row[0] for row in rows}) != len(rows) or {row[0] for row in rows} != files:
        raise ValueError("RECORD file set differs from wheel members or contains duplicates")
    for name, digest, size in rows:
        if name == record_name:
            if digest or size:
                raise ValueError("RECORD must leave its own hash and size empty")
            continue
        method, separator, expected = digest.partition("=")
        if not separator or method not in RECORD_HASHES:
            raise ValueError(f"Missing or weak RECORD hash for {name}")
        try:
            hasher = hashlib.new(method)
        except ValueError as exc:
            raise ValueError(f"Unsupported RECORD hash for {name}") from exc
        content = archive.read(name)
        hasher.update(content)
        actual = base64.urlsafe_b64encode(hasher.digest()).rstrip(b"=").decode("ascii")
        if expected != actual or not size.isdecimal() or int(size) != len(content):
            raise ValueError(f"RECORD hash/size mismatch for {name}")


def expected_files(source_root: Path) -> dict[str, Path]:
    """Inventory product files only; reject unexpected assets in this boundary."""
    package_root = source_root / PACKAGE
    if not (package_root / "__init__.py").is_file():
        raise ValueError(f"Product package missing under {source_root}")
    expected = {}
    for path in sorted(package_root.rglob("*")):
        relative = path.relative_to(source_root)
        if "__pycache__" in relative.parts or path.suffix in {".pyc", ".pyo"}:
            continue
        if path.is_symlink():
            raise ValueError(f"Symlink in product tree: {relative.as_posix()}")
        if not path.is_file():
            continue
        resource = len(relative.parts) > 2 and relative.parts[1] in {"resources", "web"}
        if path.suffix != ".py" and not (resource and path.suffix in RESOURCE_SUFFIXES):
            raise ValueError(f"Unexpected product asset: {relative.as_posix()}")
        expected[relative.as_posix()] = path
    return expected


def check_wheel(wheel_path: Path, source_root: Path) -> dict[str, object]:
    """Reject missing, stale, duplicate, unsafe and out-of-product wheel files."""
    expected = expected_files(source_root)
    with zipfile.ZipFile(wheel_path) as archive:
        members = archive.infolist()
        names = [member.filename for member in members]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate wheel member names")
        for member in members:
            # ZipInfo normalizes platform separators and truncates at NUL in
            # filename. Validate the original ZIP spelling before using it.
            original = member.orig_filename
            name = original.rstrip("/")
            parts = name.split("/")
            if (not name or "\\" in name or "\x00" in name or PurePosixPath(name).is_absolute()
                    or any(part in {"", ".", ".."} or ":" in part for part in parts)):
                raise ValueError(f"Unsafe wheel member: {member.filename}")
            if stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError(f"Symlink in wheel: {member.filename}")
        files = {member.filename for member in members if not member.is_dir()}
        metadata_roots = {name.split("/", 1)[0] for name in files
                          if name.split("/", 1)[0].endswith(".dist-info")}
        if len(metadata_roots) != 1:
            raise ValueError("Wheel must contain exactly one dist-info directory")
        metadata_root = metadata_roots.pop()
        if not metadata_root.startswith(PACKAGE + "-"):
            raise ValueError(f"Unexpected distribution metadata: {metadata_root}")
        metadata = {f"{metadata_root}/{name}" for name in METADATA_FILES}
        missing_metadata = metadata - files
        if missing_metadata:
            raise ValueError(f"Missing wheel metadata: {sorted(missing_metadata)}")
        missing = set(expected) - files
        unexpected = files - set(expected) - metadata
        if missing or unexpected:
            raise ValueError(f"Wheel file set differs: missing={sorted(missing)}, unexpected={sorted(unexpected)}")
        _check_distribution_metadata(archive, metadata_root, source_root, wheel_path)
        _check_record(archive, metadata_root, files)
        mismatched = [name for name, path in expected.items()
                      if archive.read(name) != path.read_bytes()]
        if mismatched:
            raise ValueError(f"Wheel bytes differ from source: {mismatched}")
    return {
        "wheel": str(wheel_path.resolve()),
        "sha256": hashlib.sha256(wheel_path.read_bytes()).hexdigest(),
        "product_files": len(expected),
        "python_files": sum(name.endswith(".py") for name in expected),
        "resource_files": sum(not name.endswith(".py") for name in expected),
        "status": "passed",
        "metadata": "static pyproject identity, Python, dependencies, extras and entry points matched",
        "record": "complete file set, strong hashes and sizes verified",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    try:
        result = check_wheel(args.wheel, args.source_root)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Wheel check failed: {exc}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
