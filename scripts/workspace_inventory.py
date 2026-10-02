"""Inventory a mixed workspace without reading datasets or following reparse points.

Run from any directory: python scripts/workspace_inventory.py --hash-owned
The CSV records *every* filesystem entry, including ignored and hidden files.
SHA256 is optional and limited to maintained source/configuration files. Neither
enumeration nor hashing is a claim that a file's contents have been reviewed.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Iterator


OWNED_ROOTS = {
    "tof_sims_studio": "product",
    "tests": "tests",
    "scripts": "tooling",
    "docs": "documentation",
    ".github": "automation",
    "rawheaderviewer": "standalone_tool",
}
ROOT_CONFIGS = {
    "readme.md", "project_index.md", "contributing.md", "agents.md", "claude.md",
    "pyproject.toml", "package.json", "package-lock.json", ".gitignore",
    ".gitattributes", ".editorconfig",
    "launch_tof_sims_studio.vbs", "launch_tof_sims_web.vbs",
}
GENERATED_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
FIELDS = ("path", "kind", "category", "bytes", "mtime_ns", "sha256", "error")


def category_for(relative: Path) -> str:
    parts = tuple(part.casefold() for part in relative.parts)
    first = parts[0]
    if first == ".git":
        return "version_control"
    if first in {".venv", "venv", "env", "node_modules"}:
        return "environment"
    if first in {".validation", ".logs"}:
        return "evidence" if first == ".validation" else "logs"
    if first in {"examples", "cross-section", "reference", "reference_exports"}:
        return "protected_data_or_reference"
    if (first in {"build", "dist", ".serena"}
            or any(part in GENERATED_PARTS or part.endswith(".egg-info") for part in parts)
            or relative.suffix.casefold() in {".pyc", ".pyo"}):
        return "generated"
    if first in OWNED_ROOTS:
        return OWNED_ROOTS[first]
    if len(parts) == 1 and first in ROOT_CONFIGS:
        return "governance"
    return "unclassified"


def is_reparse(info: os.stat_result) -> bool:
    """Covers Windows junctions as well as POSIX/Windows symbolic links."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inventory(root: Path, *, hash_owned: bool = False) -> Iterator[dict]:
    """Iteratively enumerate entries; permission/race errors remain visible."""
    pending = [root]
    owned = set(OWNED_ROOTS.values()) | {"governance"}
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as scan:
                entries = sorted(scan, key=lambda entry: entry.name.casefold())
        except OSError as exc:
            relative = directory.relative_to(root)
            yield dict(zip(FIELDS, (relative.as_posix(), "scan_error",
                                   "unclassified" if relative == Path(".") else category_for(relative),
                                   "", "", "", f"{type(exc).__name__}: {exc}")))
            continue
        for entry in entries:
            path = Path(entry.path)
            relative = path.relative_to(root)
            row = dict.fromkeys(FIELDS, "")
            row.update(path=relative.as_posix(), category=category_for(relative))
            try:
                info = entry.stat(follow_symlinks=False)
                row["mtime_ns"] = info.st_mtime_ns
                if is_reparse(info):
                    row["kind"] = "link_not_followed"
                elif stat.S_ISDIR(info.st_mode):
                    row["kind"] = "directory"
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode):
                    row.update(kind="file", bytes=info.st_size)
                    if hash_owned and row["category"] in owned:
                        row["sha256"] = file_digest(path)
                else:
                    row["kind"] = "special_not_read"
            except OSError as exc:
                row["kind"] = row["kind"] or "stat_error"
                row["error"] = f"{type(exc).__name__}: {exc}"
            yield row


def write_inventory(root: Path, output: Path, *, hash_owned: bool = False) -> dict:
    """Create a new report directory after scanning, never overwrite evidence."""
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("root must be a directory")
    if output.exists():
        raise FileExistsError(f"Use a new output directory: {output}")
    started = datetime.now(timezone.utc).isoformat()
    rows = list(inventory(root, hash_owned=hash_owned))
    totals: Counter = Counter()
    categories: dict[str, Counter] = defaultdict(Counter)
    largest = []
    for row in rows:
        counts = categories[row["category"]]
        for counter in (totals, counts):
            counter["entries"] += 1
            counter[row["kind"]] += 1
            counter["errors"] += bool(row["error"])
            if row["kind"] == "file":
                counter["bytes"] += row["bytes"]
                counter["hashed_files"] += bool(row["sha256"])
        if row["kind"] == "file":
            largest.append({key: row[key] for key in ("path", "bytes", "category")})
    summary = {
        "schema_version": 1, "root": str(root), "started_at_utc": started,
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "All entries, including hidden/ignored files; no symlink/junction traversal. "
                 "This report directory is created after enumeration and is not in its own snapshot.",
        "content_policy": "Only maintained files optionally hashed. Metadata/hashes are not content review. "
                          "Datasets, references, environments, Git objects and evidence are not opened.",
        "complete": totals["errors"] == 0,
        "totals": dict(totals), "categories": dict(sorted(categories.items())),
        "largest_files": sorted(largest, key=lambda item: item["bytes"], reverse=True)[:20],
    }
    output.mkdir(parents=True, exist_ok=False)
    with (output / "files.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path, help="New directory; existing reports are never overwritten")
    parser.add_argument("--hash-owned", action="store_true", help="SHA256 maintained files only")
    args = parser.parse_args(argv)
    output = args.output_dir or args.root / ".validation" / (
        "inventory_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    summary = write_inventory(args.root, output, hash_owned=args.hash_owned)
    print(json.dumps({"report": str(output.resolve()), **summary["totals"]}, ensure_ascii=False))
    return 0 if summary["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
