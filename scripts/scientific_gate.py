"""Local release gate for real-data scientific parity.

The GitHub-hosted CI runs ``scripts/quality.ps1 -SkipSlow`` and has no
``Examples/`` or ``cross-section/raw/`` assets, so the ``slow`` parity tests
(RAW/ASC/DAT/event-window comparisons against vendor exports) are skipped
there. This script is the explicit local or self-hosted counterpart: it checks
the required local assets, runs ``pytest -m slow``, and fails when a slow test
is skipped or fails (override skips only with ``--allow-skipped``).

Usage (from the repository root)::

    .venv\\Scripts\\python.exe scripts\\scientific_gate.py
    .venv\\Scripts\\python.exe scripts\\scientific_gate.py --allow-skipped

The JSON summary and pytest log go to a fresh
``.validation/scientific_gate_<UTC>/`` directory. Missing assets are reported
before any test runs; exit codes: 0 pass, 1 failed tests, a skip violation or
any other non-zero pytest exit (a failed collection included), 2 missing
real-data assets, 3 tool/environment error. ``--collect-only`` only
lists the slow tests: it exits 0 and records the status ``collected``, which is
not a gate result.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Assets the slow parity tests read. Keep this list small and explicit: it is
# the evidence surface a data-bearing machine must provide, not an inventory.
REQUIRED_ASSETS = (
    "Examples/008_TOF_Pos_Sample_led-Sapphire.raw",
    "Examples/008_TOF_Pos_Sample_led-Sapphire~pb1.asc",
    "Examples/008_TOF_Pos_Sample_led-Sapphire~pb1.txt",
    "Examples/009_TOF_Pos_Sample_led-Sapphire.raw",
    "Examples/009_TOF_Pos_Sample_led-Sapphire~pb1.asc",
    "Examples/003_Pos_1_#20260609.raw",
    "Examples/003_Pos_1_#20260609~pb1.asc",
    "Examples/data/20240814/TEST_008_Pos_#PET.raw",
    "Examples/data/20240819/TEST_038_Neg_sgs.raw",
    "Examples/data/20240819/TEST_038_Neg_sgs~pb1.asc",
    "cross-section/raw/013_Neg_2_M1.raw",
)

_SUMMARY_PATTERNS = {
    "passed": re.compile(r"(\d+) passed"),
    "failed": re.compile(r"(\d+) failed"),
    "skipped": re.compile(r"(\d+) skipped"),
    "errors": re.compile(r"(\d+) errors?"),
    "deselected": re.compile(r"(\d+) deselected"),
}


def check_assets(repo_root: Path) -> tuple[list[str], list[str]]:
    """Return (missing, present) required asset paths relative to repo_root."""
    missing, present = [], []
    for relative in REQUIRED_ASSETS:
        path = repo_root / relative
        if path.is_file() and path.stat().st_size > 0:
            present.append(relative)
        else:
            missing.append(relative)
    return missing, present


def parse_pytest_summary(output: str) -> dict[str, int]:
    """Parse the final pytest summary line into counts (missing keys are 0)."""
    last = ""
    for line in output.splitlines():
        if re.search(r"\b(passed|failed|skipped|errors?|deselected)\b", line):
            last = line
    counts = {key: 0 for key in _SUMMARY_PATTERNS}
    for key, pattern in _SUMMARY_PATTERNS.items():
        match = pattern.search(last)
        if match:
            counts[key] = int(match.group(1))
    return counts


def _write_summary(output_dir: Path, payload: dict) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "summary.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo-root", default=None, help="repository root (default: script parent)")
    parser.add_argument("--output-dir", default=None, help="evidence directory")
    parser.add_argument(
        "--allow-skipped",
        action="store_true",
        help="allow skipped slow tests (for example a GL test on an offscreen platform)",
    )
    parser.add_argument("--collect-only", action="store_true", help="list slow tests without running")
    args = parser.parse_args(argv)

    repo_root = (
        Path(args.repo_root).expanduser().resolve()
        if args.repo_root
        else Path(__file__).resolve().parent.parent
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else repo_root / ".validation" / f"scientific_gate_{stamp}"
    )

    missing, present = check_assets(repo_root)
    if missing:
        payload = {
            "status": "missing_assets",
            "timestamp": stamp,
            "repo_root": str(repo_root),
            "missing_assets": missing,
            "present_assets": present,
            "note": "Real RAW/TOF-DR assets are required; CI does not contain them.",
        }
        _write_summary(output_dir, payload)
        print("Missing real-data assets required for the scientific gate:")
        for item in missing:
            print(f"  - {item}")
        print(f"Summary: {output_dir / 'summary.json'}")
        return 2

    env = dict(os.environ)
    env.setdefault("NUMBA_DISABLE_JIT", "1")
    env.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    command = [
        sys.executable, "-m", "pytest", "-q", "-m", "slow", "-rs",
        "--basetemp", str(output_dir / "pytest_tmp"),
    ]
    if args.collect_only:
        command.append("--collect-only")

    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / "pytest.log"
    try:
        completed = subprocess.run(
            command, cwd=repo_root, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        )
    except OSError as exc:
        payload = {
            "status": "tool_error", "timestamp": stamp, "error": str(exc),
            "command": command,
        }
        _write_summary(output_dir, payload)
        print(f"Could not start pytest: {exc}")
        return 3

    log_path.write_text(completed.stdout, encoding="utf-8")
    counts = parse_pytest_summary(completed.stdout)
    # --collect-only lists tests without running any, so it can never be a pass.
    collected_only = args.collect_only and completed.returncode == 0
    skipped = counts["skipped"] if not args.collect_only else 0
    passed = completed.returncode == 0 and (args.allow_skipped or skipped == 0)
    payload = {
        "status": "collected" if collected_only else "passed" if passed else "failed",
        "timestamp": stamp,
        "repo_root": str(repo_root),
        "command": command,
        "returncode": completed.returncode,
        "counts": counts,
        "allow_skipped": args.allow_skipped,
        "collect_only": args.collect_only,
        "present_assets": present,
        "log": str(log_path),
    }
    _write_summary(output_dir, payload)
    tail = "\n".join(completed.stdout.splitlines()[-8:])
    print(tail)
    if completed.returncode != 0:
        print(f"Scientific gate failed (pytest exit {completed.returncode}); log: {log_path}")
        return 1
    if not args.allow_skipped and skipped:
        print(
            f"Scientific gate failed: {skipped} slow test(s) were skipped. "
            "Provide the missing assets or pass --allow-skipped with a recorded reason."
        )
        return 1
    if collected_only:
        print(
            "Slow tests listed only (--collect-only): nothing was run and this is "
            f"not a gate result. Summary: {output_dir / 'summary.json'}"
        )
        return 0
    print(
        f"Scientific gate passed ({counts['passed']} passed, {skipped} skipped). "
        f"Summary: {output_dir / 'summary.json'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
