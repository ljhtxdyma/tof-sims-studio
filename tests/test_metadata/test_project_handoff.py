from __future__ import annotations

from pathlib import Path
import re


REPO_ROOT = Path(__file__).resolve().parents[2]

ACTIVE_DOCS = {
    "ARCHITECTURE.md",
    "HANDOVER.md",
    "INTERACTION_ACCEPTANCE_20260926.md",
    "MAINTENANCE.md",
    "OPEN_SOURCE_ECOSYSTEM.md",
    "PROJECT_STATUS.md",
    "README.md",
    "RESEARCHER_ACCEPTANCE_20260926.md",
    "TOF_DR_BACKEND_AUDIT.md",
    "TOF_DR_UI_WORKFLOW_REVIEW.md",
    "WORKFLOW.md",
    "phi_raw_format_forensics.md",
}

ACTIVE_REFERENCE_DOCS = (
    "reference/README.md",
    "reference_exports/README.md",
)

RETIRED_FILES = {
    "Launch-TOF-SIMS-Studio.bat",
    "launch.bat",
    "raw_cropper.py",
    "raw_cropper.spec",
    "scripts/profile_raw_streaming.py",
    "tof_sims_studio/main.py",
    "docs/CLAUDE_HANDOFF.md",
    "docs/ENGINEERING_GOVERNANCE.md",
    "docs/ONBOARDING.md",
}

RETIRED_DOC_TREES = {
    "docs/archive",
    "docs/plans",
    "docs/specs",
    "docs/superpowers",
}

STALE_DOC_FRAGMENTS = {
    "Launch-TOF-SIMS-Studio.bat",
    "launch.bat",
    "raw_cropper.py",
    "raw_cropper.spec",
    "scripts/profile_raw_streaming.py",
    "tof_sims_studio/main.py",
    "python -m tof_sims_studio.main",
    "docs/CLAUDE_HANDOFF.md",
    "docs/ENGINEERING_GOVERNANCE.md",
    "docs/ONBOARDING.md",
    "docs/superpowers",
    "reference/phi_tofdr",
    "TOF-DR-v4",
    "左侧「项目」",
    "右侧「自动化工作流」",
    "底部「运行检查器」",
}


def _path(relative: str) -> Path:
    return REPO_ROOT / relative


def _read(relative: str) -> str:
    return _path(relative).read_text(encoding="utf-8")


def _active_markdown_files() -> list[Path]:
    return sorted(
        [
            *REPO_ROOT.glob("*.md"),
            *(_path("docs") / name for name in ACTIVE_DOCS),
            *(_path(relative) for relative in ACTIVE_REFERENCE_DOCS),
        ],
        key=lambda path: path.as_posix(),
    )


def test_vbs_is_the_only_desktop_launcher() -> None:
    launchers = sorted(
        path.name
        for path in REPO_ROOT.iterdir()
        if path.is_file()
        and "launch" in path.name.lower()
        and path.suffix.lower() in {".bat", ".vbs"}
    )
    assert launchers == ["launch_tof_sims_studio.vbs", "launch_tof_sims_web.vbs"]

    launcher = _read("launch_tof_sims_studio.vbs")
    assert "WScript.ScriptFullName" in launcher
    assert r"\.venv\Scripts\pythonw.exe" in launcher
    assert 'processEnvironment("TOF_SIMS_STUDIO_PROJECT_ROOT")' in launcher
    assert 'processEnvironment("PYTHONPATH")' in launcher
    assert "-m tof_sims_studio" in launcher
    assert "MsgBox" in launcher
    assert "WScript.Quit 1" in launcher
    assert "fallbackPython" not in launcher

    web_launcher = _read("launch_tof_sims_web.vbs")
    assert "WScript.ScriptFullName" in web_launcher
    assert r"\.venv\Scripts\pythonw.exe" in web_launcher
    assert 'processEnvironment("TOF_SIMS_STUDIO_PROJECT_ROOT")' in web_launcher
    assert "-m tof_sims_studio.web_launcher --port 8765" in web_launcher
    assert "http://127.0.0.1:" in web_launcher
    # Reuse an already-running server instead of racing a second one, and run
    # fully hidden (no console flash); stopping happens via the web UI.
    assert "MSXML2.XMLHTTP" not in web_launcher
    assert web_launcher.count("shell.Run") == 1
    assert ", 0, False" in web_launcher


def test_package_declares_one_cli_and_one_gui_entrypoint() -> None:
    pyproject = _read("pyproject.toml")
    assert '[project.scripts]' in pyproject
    assert 'tof-sims-studio = "tof_sims_studio.cli:main"' in pyproject
    assert '[project.gui-scripts]' in pyproject
    assert 'tof-sims-studio-gui = "tof_sims_studio:main"' in pyproject

    package_init = _read("tof_sims_studio/__init__.py")
    assert "from tof_sims_studio.__main__ import main as entrypoint" in package_init
    assert "return entrypoint()" in package_init

    package_entrypoint = _read("tof_sims_studio/__main__.py")
    assert "if len(sys.argv) > 1:" in package_entrypoint
    assert "cli_main(sys.argv[1:])" in package_entrypoint
    assert "from tof_sims_studio.ui.main_window import MainWindow" in package_entrypoint


def test_documentation_tree_contains_only_current_documents() -> None:
    actual_docs = {path.name for path in _path("docs").glob("*.md")}
    assert actual_docs == ACTIVE_DOCS

    docs_index = _read("docs/README.md")
    for name in ACTIVE_DOCS - {"README.md"}:
        assert name in docs_index

    root_readme = _read("README.md")
    for relative in (
        "PROJECT_INDEX.md",
        "CONTRIBUTING.md",
        "docs/WORKFLOW.md",
        "docs/PROJECT_STATUS.md",
        "docs/ARCHITECTURE.md",
        "docs/phi_raw_format_forensics.md",
        "docs/TOF_DR_BACKEND_AUDIT.md",
    ):
        assert relative in root_readme


def test_retired_entrypoints_tools_and_historical_docs_are_absent() -> None:
    for relative in RETIRED_FILES:
        assert not _path(relative).exists(), f"retired file was restored: {relative}"

    for relative in RETIRED_DOC_TREES:
        root = _path(relative)
        files = list(root.rglob("*")) if root.exists() else []
        assert not any(path.is_file() for path in files), (
            f"historical documentation was restored under {relative}"
        )


def test_quality_script_is_repo_relative_and_uses_python_modules() -> None:
    quality_script = _read("scripts/quality.ps1")

    assert "$PSScriptRoot" in quality_script
    assert 'Join-Path $repoRoot ".venv\\Scripts\\python.exe"' in quality_script
    assert 'Invoke-Checked "ruff" $python @("-m", "ruff"' in quality_script
    assert 'Invoke-Checked "pytest" $python' in quality_script
    assert 'Join-Path $repoRoot ".validation"' in quality_script
    assert "New-Item -ItemType Directory -Path $validationRoot" in quality_script
    assert '"--basetemp", ".validation\\pytest_quality_tmp"' in quality_script
    assert "ruff.exe" not in quality_script
    assert not re.search(r"(?i)[a-z]:\\Users\\", quality_script)
    assert "TOF-DR-v4" not in quality_script


def test_runtime_setup_is_repo_relative_editable_and_plugin_optional() -> None:
    setup_script = _read("scripts/setup_runtime.ps1")

    assert "$PSScriptRoot" in setup_script
    assert "[switch]$WithPlugins" in setup_script
    assert '"-m", "pip", "uninstall", "--yes", "tof-sims-studio"' in setup_script
    assert '$installTarget = if ($WithPlugins) { ".[plugins,dev]" } else { ".[dev]" }' in setup_script
    assert '"-m", "pip", "install", "--upgrade", "-e", $installTarget' in setup_script
    assert '"-m", "pip", "check"' in setup_script
    assert not re.search(r"(?i)[a-z]:\\Users\\", setup_script)
    assert "TOF-DR-v4" not in setup_script


def test_current_docs_do_not_reintroduce_retired_paths_or_ui_terms() -> None:
    for path in _active_markdown_files():
        text = path.read_text(encoding="utf-8")
        for fragment in STALE_DOC_FRAGMENTS:
            assert fragment not in text, f"{path.relative_to(REPO_ROOT)} contains {fragment!r}"


def test_current_docs_have_no_broken_local_markdown_links() -> None:
    link_pattern = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    for path in _active_markdown_files():
        for target in link_pattern.findall(path.read_text(encoding="utf-8")):
            clean_target = target.strip().strip("<>").split("#", 1)[0]
            if not clean_target or re.match(r"^(?:https?|mailto):", clean_target):
                continue
            resolved = (path.parent / clean_target).resolve()
            assert resolved.exists(), (
                f"{path.relative_to(REPO_ROOT)} links to missing {target!r}"
            )


def test_test_counts_are_not_a_permanent_documentation_contract() -> None:
    pass_count = re.compile(r"\b\d+\s+passed\b", flags=re.IGNORECASE)
    project_status = _read("docs/PROJECT_STATUS.md")
    assert "不应被测试固化为永久接口" in project_status

    for path in _active_markdown_files():
        if path == _path("docs/PROJECT_STATUS.md"):
            continue
        text = path.read_text(encoding="utf-8")
        assert not pass_count.search(text), (
            f"{path.relative_to(REPO_ROOT)} duplicates a dynamic pytest count"
        )
