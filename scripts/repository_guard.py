"""Read-only guard for the files Git would commit, using index blobs only.

The default checks the complete index; --staged checks changed destinations and
their collisions with the complete index. This is a repository-boundary check,
not a comprehensive secret scanner or a review of historical Git objects.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import unicodedata


MAX_FILE_BYTES = 10 * 1024 * 1024
OWNED_ROOTS = {"tof_sims_studio", "tests", "scripts", "docs", ".github", "RAWHeaderViewer"}
ROOT_FILES = {
    "README.md", "PROJECT_INDEX.md", "CONTRIBUTING.md", "AGENTS.md", "CLAUDE.md",
    "pyproject.toml", "package.json", "package-lock.json", ".gitignore",
    ".gitattributes", ".editorconfig", "launch_tof_sims_studio.vbs", "launch_tof_sims_web.vbs",
}
# These are method/ownership notes, not permission to add adjacent data or tools.
REFERENCE_FILES = {
    "reference/README.md", "reference_exports/README.md",
    "cross-section/CROSS_SECTION_METHOD.md",
    "cross-section/phi_cross_section_reference.py", "cross-section/测试预期.txt",
}
FORBIDDEN_PARTS = {
    ".git", ".venv", "venv", "env", "node_modules", ".validation", ".logs",
    "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis",
    "build", "dist", ".serena", ".tox", ".nox", ".cache", ".idea", ".vscode",
}
DATA_SUFFIXES = {
    ".raw", ".imzml", ".ibd", ".h5", ".hdf5", ".npz", ".npy", ".zarr",
    ".pyc", ".pyo", ".pkl", ".pickle", ".exe", ".dll", ".so", ".dylib",
    ".pyz", ".mar", ".whl", ".zip", ".7z", ".rar", ".tar", ".gz", ".tgz",
    ".pdf", ".pptx", ".docx", ".xlsx", ".mp4", ".webm", ".log",
}
SECRET_NAMES = {".env", ".npmrc", ".pypirc", ".netrc", "credentials.json", "id_rsa", "id_ed25519"}
SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
RESERVED_NAMES = {"con", "prn", "aux", "nul", "conin$", "conout$"} | {
    f"{prefix}{digit}" for prefix in ("com", "lpt") for digit in "123456789¹²³"
}
# Whole-line PEM markers avoid matching documentation and source string literals.
PRIVATE_KEY = re.compile(
    rb"(?m)^[ \t]*-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----[ \t]*\r?$"
)
# Deliberately narrow: only recognizable token formats, not arbitrary passwords.
TOKEN = re.compile(rb"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36}|AKIA[A-Z0-9]{16})(?![A-Za-z0-9_])")


class GuardError(Exception):
    """Safe diagnostic that never includes Git stderr or file content."""


def git(root: Path, *args: str, input_data: bytes | None = None) -> bytes:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args], input=input_data,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=60, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GuardError("Git could not run or exceeded the 60-second timeout") from exc
    if result.returncode:
        raise GuardError(f"Git {' '.join(args[:2])} failed (exit {result.returncode}); no contents printed")
    return result.stdout


def read_index(root: Path) -> tuple[bytes, dict[str, list[tuple[str, str, str]]]]:
    raw = git(root, "ls-files", "--stage", "-z")
    entries: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    try:
        for record in raw.split(b"\0"):
            if not record:
                continue
            metadata, raw_path = record.split(b"\t", 1)
            mode, oid, stage = metadata.decode("ascii").split()
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
                raise ValueError("invalid object ID")
            entries[raw_path.decode("utf-8", errors="surrogateescape")].append((mode, oid, stage))
    except (ValueError, UnicodeError) as exc:
        raise GuardError("Git returned an invalid index listing") from exc
    return raw, dict(entries)


def staged_paths(root: Path) -> set[str]:
    # Disabling rename detection makes renamed destinations additions and omits
    # deleted sources, also on an unborn branch without a HEAD commit.
    raw = git(root, "diff", "--cached", "--no-ext-diff", "--no-renames", "--name-only",
              "--diff-filter=ACMRTUXB", "-z", "--")
    return {part.decode("utf-8", errors="surrogateescape") for part in raw.split(b"\0") if part}


def path_reasons(path: str) -> list[str]:
    parts = path.split("/")
    lower = [part.casefold() for part in parts]
    reasons = []
    if any(not part or part in {".", ".."} or part.endswith((" ", "."))
           or any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
                  or char in '<>:"\\|?*' for char in part)
           or part.split(".", 1)[0].casefold() in RESERVED_NAMES for part in parts):
        reasons.append("path is not portable between Windows and Unix")
    if (len(parts) == 1 and path not in ROOT_FILES) or (
            len(parts) > 1 and parts[0] not in OWNED_ROOTS and path not in REFERENCE_FILES):
        reasons.append("path is outside declared source, tooling, documentation or reference boundaries")
    if any(part in FORBIDDEN_PARTS or part.endswith((".egg-info", ".zarr")) for part in lower):
        reasons.append("environment, cache, build or local evidence must not be tracked")
    name = lower[-1]
    suffix = PurePosixPath(name).suffix
    if name in SECRET_NAMES or name.startswith(".env.") or suffix in SECRET_SUFFIXES:
        reasons.append("local credential or environment file must not be tracked")
    if suffix in DATA_SUFFIXES:
        reasons.append("raw data, generated report, archive or executable must stay outside Git")
    return reasons


def blob_sizes(root: Path, oids: list[str]) -> dict[str, int]:
    if not oids:
        return {}
    raw = git(root, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)",
              input_data=("\n".join(oids) + "\n").encode("ascii"))
    sizes = {}
    try:
        lines = raw.decode("ascii").splitlines()
        if len(lines) != len(oids):
            raise ValueError("count mismatch")
        for oid, line in zip(oids, lines):
            actual, kind, size = line.split()
            if actual != oid or kind != "blob" or int(size) < 0:
                raise ValueError("invalid blob")
            sizes[oid] = int(size)
    except (ValueError, UnicodeError) as exc:
        raise GuardError("Git could not inspect every selected index blob") from exc
    return sizes


def check_repository(root: Path, *, staged: bool = False) -> dict:
    try:
        root = root.resolve()
    except (OSError, RuntimeError) as exc:
        raise GuardError("Repository root could not be resolved") from exc
    actual = Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()
    if actual != root:
        raise GuardError("--root must be the repository root, not a subdirectory")
    index_raw, entries = read_index(root)
    selected = staged_paths(root) if staged else set(entries)
    violations: dict[str, list[str]] = {}
    candidates: dict[str, str] = {}
    folded: dict[str, set[str]] = defaultdict(set)
    # Include directory prefixes: docs/A/a and docs/a/b also collide on Windows.
    for path in entries:
        parts = path.split("/")
        for length in range(1, len(parts) + 1):
            prefix = "/".join(parts[:length])
            folded[unicodedata.normalize("NFC", prefix).casefold()].add(prefix)
    for path in sorted(selected):
        reasons = path_reasons(path)
        for length in range(1, len(path.split("/")) + 1):
            prefix = "/".join(path.split("/")[:length])
            if len(folded[unicodedata.normalize("NFC", prefix).casefold()]) > 1:
                reasons.append("case or Unicode-normalization collision in the Git index")
                break
        rows = entries.get(path, [])
        if len(rows) != 1 or rows[0][2] != "0":
            reasons.append("unmerged or missing index entry")
        elif rows[0][0] not in {"100644", "100755"}:
            reasons.append("symlinks and submodules are not part of this repository's tracked layout")
        elif not reasons:
            candidates[path] = rows[0][1]
        if reasons:
            violations[path] = reasons
    sizes = blob_sizes(root, sorted(set(candidates.values())))
    # Read each permitted blob once. At most 10 MiB is held per content check;
    # forbidden paths and oversized files are never read for content scanning.
    content_findings: dict[str, list[str]] = {}
    for path, oid in candidates.items():
        if sizes[oid] > MAX_FILE_BYTES:
            violations[path] = [f"index blob exceeds the {MAX_FILE_BYTES}-byte (10 MiB) file limit"]
            continue
        if oid not in content_findings:
            content = git(root, "cat-file", "blob", oid)
            if len(content) != sizes[oid]:
                raise GuardError("Index blob size changed while it was read")
            findings = []
            if PRIVATE_KEY.search(content):
                findings.append("private-key marker found in index blob; contents withheld")
            if TOKEN.search(content):
                findings.append("recognizable credential token found in index blob; contents withheld")
            content_findings[oid] = findings
        if content_findings[oid]:
            violations[path] = content_findings[oid]
    if read_index(root)[0] != index_raw or (staged and staged_paths(root) != selected):
        raise GuardError("Git index changed during inspection; rerun against a stable index")
    return {
        "scope": "staged_destinations" if staged else "complete_index",
        "checked_files": len(selected), "index_files": len(entries),
        "max_file_bytes": MAX_FILE_BYTES, "passed": not violations,
        "violations": [{"path": path, "reasons": reasons} for path, reasons in sorted(violations.items())],
        "limits": "Index only; not Git history, a license review or a comprehensive secret scan. No files changed.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).parent.parent)
    parser.add_argument("--staged", action="store_true", help="Only staged added/modified destinations")
    args = parser.parse_args(argv)
    try:
        report = check_repository(args.root, staged=args.staged)
    except GuardError as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=True))
        return 2
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
