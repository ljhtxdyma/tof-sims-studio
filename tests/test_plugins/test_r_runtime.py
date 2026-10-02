import subprocess

import pytest

from tof_sims_studio.plugins import r_runtime


@pytest.fixture(autouse=True)
def clear_runtime_cache():
    r_runtime.clear_r_runtime_cache()
    yield
    r_runtime.clear_r_runtime_cache()


def test_find_rscript_prefers_explicit_env_path(monkeypatch, tmp_path):
    rscript = tmp_path / "Rscript.exe"
    rscript.write_text("", encoding="utf-8")

    monkeypatch.setenv("TOF_SIMS_RSCRIPT", str(rscript))
    monkeypatch.setattr(r_runtime.shutil, "which", lambda _name: None)

    assert r_runtime.find_rscript() == str(rscript)


def test_find_rscript_discovers_user_conda_runtime(monkeypatch, tmp_path):
    rscript = tmp_path / ".conda" / "envs" / "tof-sims-r" / "Scripts" / "Rscript.exe"
    rscript.parent.mkdir(parents=True)
    rscript.write_text("", encoding="utf-8")

    monkeypatch.delenv("TOF_SIMS_RSCRIPT", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(r_runtime.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(r_runtime.shutil, "which", lambda _name: None)

    assert r_runtime.find_rscript() == str(rscript)


def test_r_package_version_runs_rscript_without_shell(monkeypatch):
    commands = []

    monkeypatch.setattr(r_runtime, "find_rscript", lambda: "Rscript.exe")

    def fake_run(command, capture_output, env, shell, text, timeout):
        commands.append(command)
        assert capture_output is True
        assert isinstance(env, dict)
        assert shell is False
        assert text is True
        assert timeout == 12
        return subprocess.CompletedProcess(command, 0, stdout="3.14.0\n", stderr="")

    monkeypatch.setattr(r_runtime.subprocess, "run", fake_run)

    assert r_runtime.r_package_version("Cardinal", timeout_s=12) == "3.14.0"
    assert commands[0][0] == "Rscript.exe"
    assert "--vanilla" in commands[0]
    assert "-e" in commands[0]


def test_r_package_version_reports_missing_package(monkeypatch):
    monkeypatch.setattr(r_runtime, "find_rscript", lambda: "Rscript.exe")
    monkeypatch.setattr(
        r_runtime.subprocess,
        "run",
        lambda command, capture_output, env, shell, text, timeout: subprocess.CompletedProcess(
            command,
            42,
            stdout="",
            stderr="",
        ),
    )

    with pytest.raises(r_runtime.RPackageNotInstalledError):
        r_runtime.r_package_version("Cardinal")


def test_r_package_version_injects_conda_runtime_path(monkeypatch, tmp_path):
    prefix = tmp_path / "tof-sims-r"
    rscript = prefix / "Scripts" / "Rscript.exe"
    library_bin = prefix / "Library" / "bin"
    (prefix / "conda-meta").mkdir(parents=True)
    rscript.parent.mkdir(parents=True)
    library_bin.mkdir(parents=True)
    rscript.write_text("", encoding="utf-8")

    def fake_run(command, capture_output, env, shell, text, timeout):
        assert command[0] == str(rscript)
        assert shell is False
        assert env["CONDA_PREFIX"] == str(prefix)
        assert str(library_bin) in env["PATH"].split(r_runtime.os.pathsep)
        return subprocess.CompletedProcess(command, 0, stdout="3.14.0", stderr="")

    monkeypatch.setattr(r_runtime.subprocess, "run", fake_run)

    assert r_runtime.r_package_version("Cardinal", rscript=str(rscript)) == "3.14.0"
