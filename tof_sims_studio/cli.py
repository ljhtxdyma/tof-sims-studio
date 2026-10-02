"""Command-line interface for TOF-SIMS Studio."""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tof_sims_studio")
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze_parser = subparsers.add_parser("analyze")
    analyze_parser.add_argument("raw_path", type=Path)
    analyze_parser.add_argument("--out", required=True, type=Path)
    analyze_parser.add_argument("--n-mass-bins", type=int, default=500)
    analyze_parser.add_argument("--top-n-peaks", type=int, default=10)
    analyze_parser.add_argument("--reference-root", type=Path, default=None)
    analyze_parser.set_defaults(command="analyze")

    batch_parser = subparsers.add_parser("analyze-batch")
    batch_parser.add_argument("inputs", nargs="+", type=Path)
    batch_parser.add_argument("--out", required=True, type=Path)
    batch_parser.add_argument("--recursive", action="store_true")
    batch_parser.add_argument("--n-mass-bins", type=int, default=500)
    batch_parser.add_argument("--top-n-peaks", type=int, default=10)
    batch_parser.add_argument("--reference-root", type=Path, default=None)
    batch_parser.add_argument("--stop-on-error", action="store_true")
    batch_parser.set_defaults(command="analyze_batch")

    plugins_parser = subparsers.add_parser("plugins")
    plugins_parser.add_argument("--json", action="store_true", dest="as_json")
    plugins_parser.set_defaults(command="plugins")

    inspect_parser = subparsers.add_parser("inspect-format")
    inspect_parser.add_argument("path", type=Path)
    inspect_parser.add_argument("--json", action="store_true", dest="as_json")
    inspect_parser.set_defaults(command="inspect_format")

    top_peaks_parser = subparsers.add_parser(
        "top-peaks",
        help="Auto-detect, assign and rank the strongest peaks of a spectrum.",
    )
    top_peaks_parser.add_argument(
        "path", type=Path, help="TOF-DR per-channel ASC export (~pb1.asc)"
    )
    top_peaks_parser.add_argument(
        "--top", type=int, default=20, help="how many peaks to report (default 20)"
    )
    top_peaks_parser.add_argument(
        "--polarity",
        default=None,
        help="positive or negative; inferred from the filename when omitted",
    )
    top_peaks_parser.add_argument("--snr", type=float, default=3.0)
    top_peaks_parser.add_argument(
        "--metric",
        choices=("intensity", "area"),
        default="intensity",
        help="rank by apex height (default) or integrated area",
    )
    top_peaks_parser.add_argument(
        "--recalibrate",
        action="store_true",
        help="re-fit lock masses on top of the export's own calibration "
        "(off by default: it measurably degrades ASC mass accuracy)",
    )
    top_peaks_parser.add_argument("--csv", type=Path, default=None)
    top_peaks_parser.add_argument("--json", action="store_true", dest="as_json")
    top_peaks_parser.set_defaults(command="top_peaks")

    profile_parser = subparsers.add_parser(
        "profile",
        help="Profile RAW streaming hot path (cProfile + wall-clock).",
    )
    profile_parser.add_argument("path", type=Path)
    profile_parser.add_argument("--top", type=int, default=25, help="top-N hotspots to print")
    profile_parser.add_argument("--json", action="store_true", dest="as_json")
    profile_parser.set_defaults(command="profile")

    serve_parser = subparsers.add_parser(
        "serve",
        help="Launch the local web UI server (open http://127.0.0.1:<port> in a browser).",
    )
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.add_argument(
        "--no-browser", action="store_true", help="do not auto-open the browser"
    )
    serve_parser.set_defaults(command="serve")

    return parser


def _run_analyze(args: argparse.Namespace) -> int:
    from tof_sims_studio.pipeline import run_auto_analysis

    result = run_auto_analysis(
        args.raw_path,
        output_root=args.out,
        n_mass_bins=args.n_mass_bins,
        top_n_peaks=args.top_n_peaks,
        reference_root=args.reference_root,
    )
    report_path = result.package.root / result.package.report
    print(f"Analysis {result.status.value}: {report_path}")
    return 0


def _run_analyze_batch(args: argparse.Namespace) -> int:
    for input_path in args.inputs:
        if not input_path.exists():
            raise FileNotFoundError(f"Input not found: {input_path}")

    from tof_sims_studio.pipeline import run_batch_auto_analysis

    result = run_batch_auto_analysis(
        args.inputs,
        output_root=args.out,
        recursive=args.recursive,
        n_mass_bins=args.n_mass_bins,
        top_n_peaks=args.top_n_peaks,
        reference_root=args.reference_root,
        continue_on_error=not args.stop_on_error,
    )
    print(f"Batch analysis {result.status}: {result.report_path}")
    return 1 if result.failed_count else 0


def _run_plugins(args: argparse.Namespace) -> int:
    from tof_sims_studio.plugins import plugin_health_report

    health = plugin_health_report()
    if args.as_json:
        print(json.dumps(health, indent=2, ensure_ascii=False))
        return 0

    for entry in health:
        state = "available" if entry["available"] else "missing"
        adapter = entry.get("adapter") or "no-adapter"
        print(
            f"{entry['plugin_id']}: {state} ({entry['version']}) "
            f"[{adapter}] - {entry['message']}"
        )
    return 0


def _run_inspect_format(args: argparse.Namespace) -> int:
    if not args.path.is_file():
        raise FileNotFoundError(f"File not found: {args.path}")

    from tof_sims_studio.plugins import (
        PluginExecutionError,
        PluginUnavailableError,
        detect_format_adapters,
    )

    entries: list[dict[str, object]] = []
    for adapter in detect_format_adapters(args.path):
        health = adapter.health().to_dict()
        entry = {
            "path": str(args.path),
            "plugin_id": adapter.plugin_id,
            "adapter": type(adapter).__name__,
            "supported_extension": True,
            "available": bool(health["available"]),
            "message": health["message"],
            "metadata": None,
        }
        if health["available"]:
            try:
                # Optional libraries may print diagnostics while opening files.
                # Keep stdout reserved for the CLI's structured JSON payload.
                with redirect_stdout(sys.stderr):
                    entry["metadata"] = adapter.read_metadata(args.path).to_dict()
                entry["message"] = "metadata read"
            except (PluginExecutionError, PluginUnavailableError) as exc:
                entry["available"] = False
                entry["message"] = str(exc)
        entries.append(entry)

    if args.as_json:
        print(json.dumps(entries, indent=2, ensure_ascii=False))
        return 0

    if not entries:
        # Built-in readers are not plugin adapters; tell the user what WOULD
        # handle the file instead of a bare "no adapter" dead end.
        from tof_sims_studio.core.io.registry import get_readers

        for reader_cls in get_readers():
            reader = reader_cls()
            if reader.supports(args.path):
                print(
                    f"No optional format adapter matched, but the built-in "
                    f"{type(reader).__name__} handles this file: {args.path}"
                )
                return 0
        print(
            f"No format adapter matched: {args.path}\n"
            f"Supported: .raw (PHI, built-in), .imzML, plus plugin formats."
        )
        return 0

    for entry in entries:
        state = "available" if entry["available"] else "missing"
        print(f"{entry['plugin_id']}: {state} - {entry['message']}")
    return 0


def _run_profile(args: argparse.Namespace) -> int:
    """Profile the RAW streaming hot path (cProfile + wall-clock)."""
    from tof_sims_studio.profiling import profile_raw_streaming, render_report_text

    raw_path = args.path
    if not raw_path.exists():
        print(f"RAW not found: {raw_path}", file=sys.stderr)
        return 2
    report = profile_raw_streaming(raw_path, top=args.top)
    if args.as_json:
        import json

        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(render_report_text(report), end="")
    return 0


def _run_top_peaks(args: argparse.Namespace) -> int:
    from tof_sims_studio.pipeline.top_peaks import (
        format_top_peaks_table,
        top_peaks_from_asc,
        write_top_peaks_csv,
    )

    if not args.path.exists():
        sys.stderr.write(f"File not found: {args.path}\n")
        return 2

    report = top_peaks_from_asc(
        args.path,
        polarity=args.polarity,
        top_n=args.top,
        snr=args.snr,
        metric=args.metric,
        recalibrate=args.recalibrate,
    )

    if args.as_json:
        payload = {
            "source_path": report.source_path,
            "polarity": report.polarity,
            "polarity_source": report.polarity_source,
            "calibration_status": report.calibration_status,
            "bin_width_da": report.bin_width_da,
            "resolution_capped": report.resolution_capped,
            "n_detected": report.n_detected,
            "n_assigned_in_top_n": report.n_assigned,
            "total_counts": report.total_counts,
            "peaks": [
                {
                    "rank": peak.rank,
                    "mass_mz": peak.mass,
                    "intensity_counts": peak.intensity,
                    "area_counts": peak.area,
                    "fwhm_da": peak.fwhm_da,
                    "resolution": peak.resolution,
                    "snr": peak.snr,
                    "formula": peak.formula,
                    "ion_label": peak.ion_label,
                    "confidence": peak.confidence,
                    "mass_error_ppm": peak.mass_error_ppm,
                }
                for peak in report.peaks
            ],
        }
        sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    else:
        header = (
            f"{report.source_path}\n"
            f"polarity: {report.polarity} (from {report.polarity_source})   "
            f"calibration: {report.calibration_status}   "
            f"detected: {report.n_detected}   "
            f"assigned in top {report.top_n}: {report.n_assigned}\n\n"
        )
        sys.stdout.write(header)
        sys.stdout.write(format_top_peaks_table(report) + "\n")
        sys.stdout.write(
            "\nFormula assignments are ranked candidates, not confirmed "
            "identifications.\n"
        )

    if args.csv is not None:
        written = write_top_peaks_csv(report, args.csv)
        stream = sys.stderr if args.as_json else sys.stdout
        stream.write(f"\nCSV written to: {written}\n")
    return 0


def _serve_browser_host(host: str) -> str:
    """Choose a reachable browser destination without changing the bind address."""
    if host in {"", "0.0.0.0"}:
        return "127.0.0.1"
    if host == "::":
        return "::1"
    return host


def _serve_browser_url(host: str, port: int) -> str:
    destination = _serve_browser_host(host)
    if ":" in destination and not destination.startswith("["):
        destination = f"[{destination}]"
    return f"http://{destination}:{port}"


def _probe_serve_ready(host: str, port: int, expected_identity: dict) -> bool:
    """Verify our process is answering HTTP, bypassing proxies and redirects."""
    import http.client

    connection = http.client.HTTPConnection(_serve_browser_host(host), port, timeout=0.5)
    try:
        connection.request("GET", "/api/health", headers={"Cache-Control": "no-cache"})
        response = connection.getresponse()
        if response.status != 200:
            return False
        body = response.read(8193)
        return len(body) <= 8192 and json.loads(body) == expected_identity
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        connection.close()


def _open_served_browser(stop, host: str, port: int, expected_identity: dict,
                         *, timeout: float = 45.0) -> None:
    """Open once after actual HTTP readiness, or stop with the foreground server."""
    import time
    import webbrowser

    url = _serve_browser_url(host, port)
    deadline = time.monotonic() + timeout
    while not stop.is_set():
        if _probe_serve_ready(host, port, expected_identity):
            if stop.is_set():
                return
            print(f"TOF-SIMS Studio web UI is ready: {url}")
            try:
                if webbrowser.open(url):
                    return
            except (OSError, webbrowser.Error):
                pass
            print(f"Browser could not open. Open {url}", file=sys.stderr)
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if not stop.is_set():
                print(f"Browser readiness check timed out. If startup completes, open {url}",
                      file=sys.stderr)
            return
        stop.wait(min(0.2, remaining))


def _run_serve(args: argparse.Namespace) -> int:
    # Reject invalid ports before constructing an app or scheduling a browser.
    if not 1 <= args.port <= 65535:
        raise ValueError("Port must be between 1 and 65535.")

    import os
    import threading

    import uvicorn

    from tof_sims_studio.server.app import create_app
    from tof_sims_studio.server.health_api import health_identity

    # pythonw (windowless launcher) has no std streams; uvicorn/logging would
    # crash writing to None. Route them to devnull so hidden mode just works.
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")  # noqa: SIM115
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")  # noqa: SIM115

    app = create_app()
    url = _serve_browser_url(args.host, args.port)
    stop = threading.Event()
    watcher = None
    if not args.no_browser:
        watcher = threading.Thread(
            target=_open_served_browser,
            args=(stop, args.host, args.port, health_identity()),
            name="tof-sims-browser-readiness",
            daemon=True,
        )
        watcher.start()
    print(f"Starting TOF-SIMS Studio web UI: {url} (stop via the web UI or Ctrl+C)")
    try:
        # Retain Uvicorn on the main thread so its foreground signal handling
        # and Ctrl+C shutdown behavior remain unchanged.
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        stop.set()
        if watcher is not None:
            watcher.join(timeout=1.0)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        if args.command == "analyze":
            return _run_analyze(args)
        if args.command == "analyze_batch":
            return _run_analyze_batch(args)
        if args.command == "plugins":
            return _run_plugins(args)
        if args.command == "inspect_format":
            return _run_inspect_format(args)
        if args.command == "top_peaks":
            return _run_top_peaks(args)
        if args.command == "profile":
            return _run_profile(args)
        if args.command == "serve":
            return _run_serve(args)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
