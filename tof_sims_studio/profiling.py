"""RAW streaming profiling harness.

Measures the chunked-streaming hot path on a real PHI RAW and reports cProfile
hotspots (relative ranking) alongside a true wall-clock measurement (cProfile
inflates absolute time on numpy ufunc boundaries, so wall-clock is the real
runtime number).

CLAUDE.md direction 4: profile first, optimize only measured bottlenecks.
This module measures; it does not optimize.
"""
from __future__ import annotations

import cProfile
import io
import pstats
import time
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class _Hotspot:
    function: str
    calls: int
    cumulative_s: float
    tottime_s: float


@dataclass(frozen=True)
class RawProfileReport:
    raw_path: str
    raw_size_bytes: int
    wall_clock_seconds: float
    throughput_mb_s: float
    n_events: int
    top_cumulative: list[dict]
    top_tottime: list[dict]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _extract_hotspots(
    stats: pstats.Stats, top: int, *, cumulative: bool = True
) -> list[_Hotspot]:
    """Pull the top-N functions from a pstats.Stats object."""
    rows: list[_Hotspot] = []
    # stats.stats is {(file, line, name): (cc, nc, tt, ct, callers)}.
    for (file, _line, name), (cc, _nc, tt, ct, _callers) in sorted(
        stats.stats.items(),
        key=lambda kv: kv[1][3 if cumulative else 2],
        reverse=True,
    )[:top]:
        rows.append(
            _Hotspot(
                function=f"{name} ({Path(file).name})",
                calls=int(cc),
                cumulative_s=float(ct),
                tottime_s=float(tt),
            )
        )
    return rows


def profile_raw_streaming(
    raw_path: str | Path,
    *,
    top: int = 25,
) -> RawProfileReport:
    """Profile ``build_total_spectrum_summary`` on a real RAW.

    Runs two passes: an un-profiled wall-clock pass (true runtime) and a
    cProfile pass (relative hotspot ranking). Returns a structured report.
    """
    # Lazy import: build_total_spectrum_summary pulls the full streaming stack
    # (PhiRawReader -> parse_events_numpy -> SpectrumBuilder), which is heavy.
    from tof_sims_studio.pipeline.peak_annotation import build_total_spectrum_summary

    raw_path = Path(raw_path)
    size = raw_path.stat().st_size

    # Pass 1: true wall-clock (no profiler overhead).
    t0 = time.perf_counter()
    summary = build_total_spectrum_summary(str(raw_path), use_sqrt_grid=True)
    wall_s = time.perf_counter() - t0

    # Pass 2: cProfile for relative hotspot ranking.
    pr = cProfile.Profile()
    pr.enable()
    build_total_spectrum_summary(str(raw_path), use_sqrt_grid=True)
    pr.disable()
    cum_stats = pstats.Stats(pr).sort_stats("cumulative")
    top_cum = _extract_hotspots(cum_stats, top)
    tot_stats = pstats.Stats(pr).sort_stats("tottime")
    top_tot = _extract_hotspots(tot_stats, top, cumulative=False)

    return RawProfileReport(
        raw_path=str(raw_path),
        raw_size_bytes=size,
        wall_clock_seconds=wall_s,
        throughput_mb_s=(size / 1e6 / wall_s) if wall_s > 0 else 0.0,
        n_events=int(getattr(summary, "n_events", 0)),
        top_cumulative=[h.__dict__ if hasattr(h, "__dict__") else asdict(h) for h in top_cum],
        top_tottime=[h.__dict__ if hasattr(h, "__dict__") else asdict(h) for h in top_tot],
    )


def render_report_text(report: RawProfileReport) -> str:
    """Render a human-readable profiling report."""
    out = io.StringIO()
    out.write(f"RAW: {report.raw_path}\n")
    out.write(f"Size: {report.raw_size_bytes / 1e6:.1f} MB\n")
    out.write(
        f"Wall-clock (un-profiled): {report.wall_clock_seconds:.2f} s  "
        f"({report.throughput_mb_s:.1f} MB/s)\n"
    )
    out.write(f"Events streamed: {report.n_events}\n")
    out.write(
        "\nNote: cProfile inflates absolute time on numpy ufunc boundaries; "
        "use wall-clock for runtime, cProfile for relative ranking.\n\n"
    )
    out.write("Top hotspots by cumulative time:\n")
    out.write(f"  {'function':<55} {'calls':>10} {'cum_s':>10} {'tot_s':>10}\n")
    for h in report.top_cumulative:
        out.write(
            f"  {h['function']:<55} {h['calls']:>10} "
            f"{h['cumulative_s']:>10.3f} {h['tottime_s']:>10.3f}\n"
        )
    out.write("\nTop hotspots by total (self) time:\n")
    out.write(f"  {'function':<55} {'calls':>10} {'tot_s':>10} {'cum_s':>10}\n")
    for h in report.top_tottime:
        out.write(
            f"  {h['function']:<55} {h['calls']:>10} "
            f"{h['tottime_s']:>10.3f} {h['cumulative_s']:>10.3f}\n"
        )
    return out.getvalue()
