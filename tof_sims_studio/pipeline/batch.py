"""Batch unattended RAW analysis orchestration."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
from typing import Iterable

from tof_sims_studio import APP_AUTHOR, APP_COPYRIGHT
from tof_sims_studio.core.cancellation import (
    AnalysisCancelled,
    CancelCheck,
    raise_if_cancelled,
)
from tof_sims_studio.pipeline.auto_analyze import (
    run_auto_analysis,
    _ensure_output_root_chain_safe,
    _is_symlink_or_junction,
)


@dataclass(frozen=True)
class BatchAnalysisItem:
    input_path: Path
    status: str
    package_root: Path | None
    report_path: Path | None
    warning_count: int
    error: str | None = None

    def to_dict(self, *, batch_root: Path | None = None) -> dict[str, object]:
        return {
            "input_path": str(self.input_path),
            "status": self.status,
            "package_root": _display_path(self.package_root, batch_root),
            "report_path": _display_path(self.report_path, batch_root),
            "warning_count": self.warning_count,
            "error": self.error,
        }


@dataclass(frozen=True)
class BatchAnalysisResult:
    root: Path
    items: list[BatchAnalysisItem]
    status: str
    manifest_path: Path
    report_path: Path
    summary_csv_path: Path

    @property
    def failed_count(self) -> int:
        return sum(1 for item in self.items if item.status == "failed")

    def to_dict(self) -> dict[str, object]:
        return {
            "root": str(self.root),
            "status": self.status,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "total": len(self.items),
            "failed_count": self.failed_count,
            "items": [item.to_dict(batch_root=self.root) for item in self.items],
            "manifest_path": str(self.manifest_path),
            "report_path": str(self.report_path),
            "summary_csv_path": str(self.summary_csv_path),
        }


def discover_raw_files(
    inputs: Iterable[str | Path],
    *,
    recursive: bool = False,
) -> list[Path]:
    """Resolve files and directories into a sorted unique RAW file list."""
    discovered: list[Path] = []
    for item in inputs:
        path = Path(item)
        if path.is_dir():
            pattern = "**/*.raw" if recursive else "*.raw"
            discovered.extend(path.glob(pattern))
            if recursive:
                discovered.extend(path.glob("**/*.RAW"))
            else:
                discovered.extend(path.glob("*.RAW"))
            continue
        if path.suffix.lower() == ".raw":
            discovered.append(path)

    unique = {path.resolve(): path for path in discovered if path.exists()}
    return [unique[key] for key in sorted(unique)]


def run_batch_auto_analysis(
    inputs: Iterable[str | Path],
    *,
    output_root: str | Path,
    recursive: bool = False,
    n_mass_bins: int = 500,
    top_n_peaks: int = 10,
    reference_root: str | Path | None = None,
    continue_on_error: bool = True,
    should_cancel: CancelCheck | None = None,
) -> BatchAnalysisResult:
    """Run unattended analysis for every RAW file in *inputs*.

    ``should_cancel`` is polled once per input file and threaded into each
    per-file pipeline; cancellation raises ``AnalysisCancelled`` out of the
    loop so a cancelled batch is never written up as a failed one.
    """
    raw_files = discover_raw_files(inputs, recursive=recursive)
    if not raw_files:
        raise ValueError("No RAW files found for batch analysis")

    output_root = Path(output_root)
    _ensure_output_root_chain_safe(output_root)
    batch_root = _reserve_next_batch_root(output_root / _batch_root_name())
    results_root = batch_root / "results"
    results_root.mkdir(parents=True, exist_ok=True)

    items: list[BatchAnalysisItem] = []
    for raw_path in raw_files:
        raise_if_cancelled(should_cancel)
        try:
            result = run_auto_analysis(
                raw_path,
                output_root=results_root,
                n_mass_bins=n_mass_bins,
                top_n_peaks=top_n_peaks,
                reference_root=reference_root,
                should_cancel=should_cancel,
            )
            report_path = result.package.root / result.package.report
            items.append(
                BatchAnalysisItem(
                    input_path=raw_path,
                    status=result.status.value,
                    package_root=result.package.root,
                    report_path=report_path,
                    warning_count=len(result.warnings),
                )
            )
        except AnalysisCancelled:
            raise
        except Exception as exc:
            items.append(
                BatchAnalysisItem(
                    input_path=raw_path,
                    status="failed",
                    package_root=None,
                    report_path=None,
                    warning_count=0,
                    error=str(exc),
                )
            )
            if not continue_on_error:
                break

    status = _batch_status(items)
    manifest_path = batch_root / "batch_manifest.json"
    summary_csv_path = batch_root / "batch_summary.csv"
    report_path = batch_root / "batch_report.html"

    manifest = {
        "root": str(batch_root),
        "status": status,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "software_author": APP_AUTHOR,
        "copyright": APP_COPYRIGHT,
        "total": len(items),
        "failed_count": sum(1 for item in items if item.status == "failed"),
        "items": [item.to_dict(batch_root=batch_root) for item in items],
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    _write_batch_summary_csv(summary_csv_path, items, batch_root)
    _write_batch_report_html(report_path, manifest, items, batch_root)

    return BatchAnalysisResult(
        root=batch_root,
        items=items,
        status=status,
        manifest_path=manifest_path,
        report_path=report_path,
        summary_csv_path=summary_csv_path,
    )


def _reserve_next_batch_root(base_root: Path) -> Path:
    for suffix in range(0, 1000):
        candidate = (
            base_root
            if suffix == 0
            else base_root.with_name(f"{base_root.name}_{suffix:03d}")
        )
        if candidate.exists() or candidate.is_symlink():
            if _is_symlink_or_junction(candidate):
                raise ValueError("batch analysis root must not be a symlink or junction")
            continue
        candidate.mkdir(parents=True, exist_ok=False)
        return candidate
    raise ValueError("Could not reserve a unique batch analysis root")


def _batch_root_name() -> str:
    return "batch_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _batch_status(items: list[BatchAnalysisItem]) -> str:
    if all(item.status == "failed" for item in items):
        return "failed"
    if any(item.status == "failed" for item in items):
        return "completed_with_warnings"
    if any(item.status == "completed_with_warnings" for item in items):
        return "completed_with_warnings"
    return "completed"


def _display_path(path: Path | None, batch_root: Path | None) -> str | None:
    if path is None:
        return None
    if batch_root is not None:
        try:
            return path.relative_to(batch_root).as_posix()
        except ValueError:
            pass
    return str(path)


def _write_batch_summary_csv(
    path: Path,
    items: list[BatchAnalysisItem],
    batch_root: Path,
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["input_path", "status", "warning_count", "report_path", "error"]
        )
        for item in items:
            writer.writerow(
                [
                    str(item.input_path),
                    item.status,
                    item.warning_count,
                    _display_path(item.report_path, batch_root) or "",
                    item.error or "",
                ]
            )


def _write_batch_report_html(
    path: Path,
    manifest: dict[str, object],
    items: list[BatchAnalysisItem],
    batch_root: Path,
) -> None:
    rows = []
    for item in items:
        report = _display_path(item.report_path, batch_root)
        report_cell = (
            f'<a href="{escape(report)}">{escape(report)}</a>'
            if report
            else ""
        )
        rows.append(
            "<tr>"
            f"<td>{escape(item.input_path.name)}</td>"
            f"<td>{escape(item.status)}</td>"
            f"<td>{item.warning_count}</td>"
            f"<td>{report_cell}</td>"
            f"<td>{escape(item.error or '')}</td>"
            "</tr>"
        )

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>TOF-SIMS Studio Batch Report</title>
  <style>
    body {{
      margin: 0;
      font-family: "Trebuchet MS", Arial, sans-serif;
      background: #0b1220;
      color: #ecf2ff;
    }}
    .wrap {{
      max-width: 1100px;
      margin: 0 auto;
      padding: 2rem 1.2rem 3rem;
    }}
    .panel {{
      background: #141f34;
      border: 1px solid #2f4468;
      border-radius: 10px;
      padding: 1rem;
      margin-bottom: 1rem;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
    }}
    th, td {{
      border: 1px solid #2f4468;
      text-align: left;
      padding: 0.55rem;
      vertical-align: top;
    }}
    th {{
      background: #223456;
    }}
    a {{
      color: #8bd3ff;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <section class="panel">
      <h1>TOF-SIMS Studio Batch Report</h1>
      <p>Status: {escape(str(manifest["status"]))}</p>
      <p>Total: {manifest["total"]}; failed: {manifest["failed_count"]}</p>
    </section>
    <section class="panel">
      <table>
        <thead>
          <tr>
            <th>Input</th>
            <th>Status</th>
            <th>Warnings</th>
            <th>Report</th>
            <th>Error</th>
          </tr>
        </thead>
        <tbody>
          {"".join(rows)}
        </tbody>
      </table>
    </section>
  </div>
</body>
</html>
"""
    path.write_text(html, encoding="utf-8")
