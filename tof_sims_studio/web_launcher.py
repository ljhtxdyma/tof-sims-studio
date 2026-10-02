"""Windowless Web launcher with source identity and bounded readiness checks.

The launcher owns browser opening; its child only serves HTTP. Existing services
are reused only when they identify this source tree. Existing services are never stopped.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import http.client
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import webbrowser

from tof_sims_studio.__main__ import (
    PROJECT_ROOT_ENV,
    _expected_project_root,
    _package_module_path,
    _StartupDiagnostics,
    _validate_import_identity,
)


class LaunchError(RuntimeError):
    """An actionable launcher failure, with English and Chinese explanation."""


@dataclass(frozen=True)
class ServiceProbe:
    state: str  # ready, stopped, occupied
    detail: str = ""


def _same_path(left: str, right: Path) -> bool:
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(right.resolve()))


def probe_service(port: int, source_root: Path, timeout: float = 3.0) -> ServiceProbe:
    """Read the loopback health response without proxies or redirects."""
    # Windows may take about two seconds to reject even a loopback connection.
    # A subsecond timeout incorrectly classifies a stopped service as occupied.
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        try:
            connection.connect()
        except ConnectionRefusedError:
            return ServiceProbe("stopped")
        except OSError as exc:
            return ServiceProbe("occupied", str(exc))
        try:
            connection.request("GET", "/api/health", headers={"Cache-Control": "no-cache"})
            response = connection.getresponse()
            if response.status != 200:
                return ServiceProbe("occupied", f"HTTP {response.status}")
            body = response.read(8193)
            if len(body) > 8192:
                return ServiceProbe("occupied", "Invalid health response / 健康响应无效")
            payload = json.loads(body)
            if not isinstance(payload, dict) or (
                payload.get("application") != "tof-sims-studio"
                or payload.get("health_schema") != 1
                or not isinstance(payload.get("source_root"), str)
            ):
                return ServiceProbe("occupied", "Different application / 其他应用")
            if not _same_path(payload["source_root"], source_root):
                return ServiceProbe("occupied", "Different source folder / 其他源码目录")
            return ServiceProbe("ready")
        except (OSError, http.client.HTTPException, ValueError, RuntimeError) as exc:
            return ServiceProbe("occupied", str(exc))
    finally:
        connection.close()


def _port_error(port: int, detail: str) -> LaunchError:
    return LaunchError(
        f"Port {port} is already occupied or cannot be verified as this TOF-SIMS Studio.\n"
        f"端口 {port} 已被占用，或无法确认是当前目录的 TOF-SIMS Studio。\n"
        "Stop the service using its own controls, or choose another --port.\n"
        "请通过原服务的操作入口停止它，或使用其他 --port 端口。\n"
        f"{detail}"
    )


def _start_server(port: int, source_root: Path, log_path: Path) -> subprocess.Popen:
    interpreter = Path(sys.executable)
    if os.name == "nt" and interpreter.name.lower() == "pythonw.exe":
        interpreter = interpreter.with_name("python.exe")
    environment = os.environ.copy()
    environment[PROJECT_ROOT_ENV] = str(source_root)
    existing_path = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = str(source_root) + (
        os.pathsep + existing_path if existing_path else ""
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Starting port {port}\n")
        log.flush()
        return subprocess.Popen(
            [str(interpreter), "-m", "tof_sims_studio.web_launcher", "--serve-child",
             "--port", str(port)],
            cwd=source_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )


def _stop_started_child(child: subprocess.Popen) -> None:
    """Stop only our failed startup attempt, including the Windows venv redirector."""
    if child.poll() is not None:
        return
    if os.name == "nt":
        # .venv/python.exe is a redirector whose real interpreter is a child.
        # Terminating only Popen.pid could leave that interpreter listening.
        result = subprocess.run(
            ["taskkill.exe", "/PID", str(child.pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=10,
            check=False,
        )
        if result.returncode and child.poll() is None:
            raise OSError(f"Could not stop startup process {child.pid} / 无法停止启动进程 {child.pid}")
    else:
        child.terminate()
    child.wait(timeout=5)


def _wait_until_ready(port: int, source_root: Path, child: subprocess.Popen, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while True:
        # Probe before checking exit: another simultaneous launcher may have
        # won the bind race and is safe to reuse when its identity matches.
        probe = probe_service(port, source_root)
        if probe.state == "ready":
            return
        if probe.state == "occupied":
            raise _port_error(port, probe.detail)
        return_code = child.poll()
        if return_code is not None:
            raise LaunchError(
                f"Web service exited during startup (code {return_code}).\n"
                f"Web 服务启动时退出（退出码 {return_code}）。"
            )
        if time.monotonic() >= deadline:
            raise LaunchError(
                f"Web service was not ready after {timeout:g} seconds.\n"
                f"Web 服务在 {timeout:g} 秒内未就绪。"
            )
        time.sleep(0.2)


def launch_web(
    *,
    port: int = 8765,
    source_root: Path,
    log_path: Path,
    timeout: float = 45.0,
    open_browser: bool = True,
) -> str:
    """Reuse or launch this installation, and open one tab only after readiness."""
    if not 1 <= port <= 65535 or not math.isfinite(timeout) or timeout <= 0:
        raise LaunchError("Invalid port or timeout. / 端口或等待时间无效。")
    source_root = source_root.resolve()
    initial = probe_service(port, source_root)
    if initial.state == "occupied":
        raise _port_error(port, initial.detail)
    if initial.state == "stopped":
        child = _start_server(port, source_root, log_path)
        try:
            _wait_until_ready(port, source_root, child, timeout)
        except LaunchError as exc:
            message = f"{exc}\nDiagnostic log / 诊断日志: {log_path}"
            try:
                _stop_started_child(child)
                message += "\nStartup attempt stopped; you can retry. / 本次启动已停止，可重试。"
            except (OSError, subprocess.SubprocessError) as cleanup_error:
                message += f"\n{cleanup_error}"
            raise LaunchError(message) from exc
    url = f"http://127.0.0.1:{port}/"
    if open_browser and not webbrowser.open(url):
        raise LaunchError(
            f"Web service is ready, but the browser could not open. Open {url}\n"
            f"Web 服务已就绪，但浏览器未能打开。请访问 {url}"
        )
    return url


def _show_error(message: str) -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None, message, "TOF-SIMS Studio - Startup Error / 启动错误", 0x10,
            )
            return
        except (OSError, AttributeError):
            pass
    if sys.stderr is not None:
        sys.stderr.write(message + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--serve-child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.serve_child:
        # The hidden console child logs all import/bind failures to its file;
        # only the supervising launcher displays an error to the user.
        _validate_import_identity(_expected_project_root(), _package_module_path())
        from tof_sims_studio.cli import main as cli_main

        return cli_main(["serve", "--port", str(args.port), "--no-browser"])

    diagnostics = _StartupDiagnostics.fallback()
    try:
        diagnostics = _StartupDiagnostics.capture()
        diagnostics.record_start()
        _validate_import_identity(diagnostics.expected_root, diagnostics.module_path)
        diagnostics.record_identity_ok()
        source_root = diagnostics.module_path.parent.parent
        log_dir = diagnostics.log_path.parent if diagnostics.log_path else source_root / ".logs"
        launch_web(
            port=args.port,
            source_root=source_root,
            log_path=log_dir / f"tof_sims_web_{args.port}.log",
            timeout=args.timeout,
            open_browser=not args.no_browser,
        )
        diagnostics.record_exit(0)
        return 0
    except Exception as exc:
        diagnostics.record_failure(traceback.format_exc())
        message = f"TOF-SIMS Studio could not open. / TOF-SIMS Studio 未能打开。\n\n{exc}"
        if diagnostics.log_path:
            message += f"\n\nDiagnostic log / 诊断日志: {diagnostics.log_path}"
        _show_error(message)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
