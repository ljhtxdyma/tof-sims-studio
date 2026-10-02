"""Run isolated Qt workflows and retain native rendering/encoding evidence.

Use ``--all-ui`` for the complete Qt suite. On Windows the default uses the
real window-system OpenGL backend with transparent, non-activating windows.
``--platform offscreen`` is useful for CPU checks, but skips real GL evidence.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET


_PLUGIN = '''import pytest
from qtpy.QtCore import QEvent, QObject, Qt

@pytest.fixture(scope="session", autouse=True)
def hide_audit_windows(qapp):
    class VisibilityFilter(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Show and obj.isWidgetType() and obj.isWindow():
                obj.setAttribute(Qt.WA_ShowWithoutActivating, True)
                obj.setWindowOpacity(0.0)
            return False
    observer = VisibilityFilter(qapp)
    qapp.installEventFilter(observer)
    yield
    qapp.removeEventFilter(observer)
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("windows", "offscreen", "xcb", "cocoa"),
                        default="windows" if sys.platform == "win32" else "offscreen")
    parser.add_argument("--all-ui", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = (args.output or repo / ".validation" / "full_audit" / "qt" / stamp).resolve()
    output.mkdir(parents=True, exist_ok=True)
    (output / "qt_audit_support.py").write_text(_PLUGIN, encoding="utf-8")
    env = os.environ.copy()
    env.update(NUMBA_DISABLE_JIT="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               QT_QPA_PLATFORM=args.platform, TOF_QT_AUDIT_ARTIFACT_DIR=str(output / "artifacts"))
    env.pop("TOF_SIMS_STUDIO_STATE_DIR", None)
    env["PYTHONPATH"] = os.pathsep.join([str(output), str(repo), env.get("PYTHONPATH", "")])
    command = [sys.executable, "-m", "pytest",
               "tests/test_ui" if args.all_ui else "tests/test_ui/test_full_audit_workflows.py",
               "-p", "qt_audit_support", "-q", "--junitxml", str(output / "junit.xml"),
               "--basetemp", str(output / "pytest-tmp"), "-o", "faulthandler_timeout=60"]
    started = datetime.now(timezone.utc)
    with (output / "pytest.log").open("w", encoding="utf-8") as log:
        process = subprocess.run(command, cwd=repo, env=env, stdout=log, stderr=subprocess.STDOUT,
                                 check=False)
    summary = {"command": command, "platform": args.platform, "all_ui": args.all_ui,
               "started_at": started.isoformat(), "finished_at": datetime.now(timezone.utc).isoformat(),
               "exit_code": process.returncode, "output": str(output),
               "settings_isolation": "per-test temporary QSettings and workspace roots",
               "gl_evidence": "not verified"}
    if (output / "junit.xml").exists():
        root = ET.parse(output / "junit.xml").getroot()
        summary["suites"] = [dict(suite.attrib) for suite in root.iter("testsuite")]
        summary["failures"] = [{"test": case.attrib, "message": failure.attrib.get("message", "")}
                               for case in root.iter("testcase") for failure in case.findall("failure")]
        summary["skips"] = [{"test": case.attrib, "message": skip.attrib.get("message", "")}
                            for case in root.iter("testcase") for skip in case.findall("skipped")]
        for case in root.iter("testcase"):
            if case.get("name") == "test_full_audit_real_gl_volume_camera_export_turntable" and not list(case):
                summary["gl_evidence"] = "passed: real native screenshots and decoded MP4"
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
