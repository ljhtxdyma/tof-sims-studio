"""Check the Windows smoke wrapper without launching Qt or reading RAW data."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell wrapper")
@pytest.mark.parametrize("headless", [False, True])
def test_smoke_wrapper_uses_project_environment_and_preserves_argument_paths(tmp_path, headless):
    root = tmp_path / "project with spaces"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    source = Path(__file__).resolve().parents[2] / "scripts/smoke_gui.ps1"
    shutil.copy2(source, scripts / source.name)
    venv.EnvBuilder(with_pip=False).create(root / ".venv")
    # Run a harmless stand-in that records the interpreter and parsed argv.
    (scripts / "smoke_gui.py").write_text(
        "import json,pathlib,sys\n"
        "pathlib.Path('received.json').write_text(json.dumps({'executable':sys.executable,'argv':sys.argv[1:]}))\n",
        encoding="utf-8",
    )
    raw = str(root / "input folder" / "sample #1's.raw")
    output = str(root / "output folder") + "\\"
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(scripts / source.name), "-Raw", raw, "-Out", output]
    if headless:
        command.append("-Headless")
    # A normal global Python remains on PATH: the wrapper must still use .venv.
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.base_prefix)) + os.pathsep + env.get("PATH", "")
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    received = json.loads((root / "received.json").read_text())
    assert Path(received["executable"]).resolve() == (root / ".venv/Scripts/python.exe").resolve()
    assert received["argv"] == ["--raw", raw, "--out", output] + (["--headless"] if headless else [])
