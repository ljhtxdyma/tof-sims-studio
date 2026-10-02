from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

import pytest


SPEC = importlib.util.spec_from_file_location(
    "repository_guard", Path(__file__).resolve().parents[2] / "scripts/repository_guard.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def git(root, *args, input_data=None):
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Guard Test", "-c",
         "user.email=guard@example.invalid", "-c", "core.autocrlf=false",
         "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={root / '.git/no-test-hooks'}", *args],
        input=input_data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    ).stdout


@pytest.fixture
def repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("Repository guard integration requires Git")
    git(tmp_path, "init", "--quiet")
    return tmp_path


def add(repo, path, content=b"safe\n"):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)
    git(repo, "add", "--force", "--", path)
    return file


def index_entry(repo, path, content, mode="100644"):
    oid = git(repo, "hash-object", "-w", "--stdin", input_data=content).strip().decode()
    # Index-only fixtures model paths created on Unix without creating unsafe
    # Windows filesystem entries or changing the repository's configuration.
    git(repo, "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo", f"{mode},{oid},{path}")
    return oid


def private_key():
    # Build fixture data so the guard can also inspect this test's source blob.
    return b"-----BEGIN " + b"PRIVATE KEY-----\nnot-a-real-key\n"


def test_complete_and_staged_checks_use_index_without_mutation(repo):
    source = add(repo, "scripts/hello 世界 with spaces.py")
    add(repo, ".gitattributes", b"* text=auto\n")
    before = (repo / ".git/index").read_bytes()
    source.write_bytes(private_key())
    for staged in (False, True):
        report = guard.check_repository(repo, staged=staged)
        assert report["passed"]
        assert report["checked_files"] == 2
        assert report["violations"] == []
    assert (repo / ".git/index").read_bytes() == before
    assert source.read_bytes() == private_key()
    assert not (repo / ".git/hooks/pre-commit").exists()


def test_secret_staged_then_fixed_only_in_worktree_is_rejected_without_content(repo, capsys):
    source = add(repo, "scripts/secret.txt", private_key())
    source.write_bytes(b"safe in worktree only\n")
    assert guard.main(["--root", str(repo), "--staged"]) == 1
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["violations"][0]["path"] == "scripts/secret.txt"
    assert "private-key marker" in report["violations"][0]["reasons"][0]
    assert "not-a-real-key" not in output
    assert "BEGIN" not in output


def test_empty_staged_does_not_fail_for_old_ignored_tracking_but_default_does(repo):
    add(repo, ".gitignore", b".validation/\n")
    add(repo, ".validation/old.json")
    git(repo, "commit", "--quiet", "-m", "existing bad tracking")
    report = guard.check_repository(repo, staged=True)
    assert report["passed"] and report["checked_files"] == 0
    report = guard.check_repository(repo)
    assert not report["passed"]
    assert report["violations"][0]["path"] == ".validation/old.json"


def test_staged_removal_of_forbidden_file_passes_and_rename_checks_destination(repo):
    add(repo, ".validation/old.json")
    git(repo, "commit", "--quiet", "-m", "old tracking")
    (repo / "docs").mkdir()
    git(repo, "mv", ".validation/old.json", "docs/recovered.json")
    report = guard.check_repository(repo, staged=True)
    assert report["passed"] and report["checked_files"] == 1
    git(repo, "commit", "--quiet", "-m", "move out of local evidence")
    git(repo, "rm", "docs/recovered.json")
    assert guard.check_repository(repo, staged=True)["checked_files"] == 0


@pytest.mark.parametrize("path", [
    ".venv/pkg.py", "node_modules/library.js", "tests/__pycache__/x.pyc",
    "scripts/.logs/out.txt", "docs/.env.local", "scripts/credentials.json",
    "docs/secret.pem", "tests/data.RAW", "tests/data.imzML", "tests/data.ibd",
    "scripts/dist/file.txt", "tests/volume.npz", "docs/archive.zip",
    "docs/slides.pptx", "other/code.py", "undeclared.txt", "cross-section/raw/raw.txt",
])
def test_forbidden_paths_are_rejected_even_when_force_added(repo, path):
    add(repo, path)
    report = guard.check_repository(repo)
    assert not report["passed"]
    assert report["violations"][0]["path"] == path


def test_declared_reference_notes_standalone_tool_and_product_resources_are_allowed(repo):
    for path in sorted(guard.REFERENCE_FILES) + [
        "RAWHeaderViewer/raw_header_cli.py", "tof_sims_studio/resources/tofdr/small.csv",
        ".editorconfig", "docs/user guide.md",
    ]:
        add(repo, path)
    assert guard.check_repository(repo)["passed"]


def test_oversized_index_blob_rejected_without_opening_content(repo, monkeypatch):
    add(repo, "docs/large.txt", b"x" * (guard.MAX_FILE_BYTES + 1))
    original_git = guard.git
    calls = []

    def traced_git(*args, **kwargs):
        calls.append(args[1:])
        return original_git(*args, **kwargs)

    monkeypatch.setattr(guard, "git", traced_git)
    report = guard.check_repository(repo)
    assert not report["passed"]
    assert "10 MiB" in report["violations"][0]["reasons"][0]
    assert not any(call[:2] == ("cat-file", "blob") for call in calls)


def test_limit_is_inclusive(repo):
    add(repo, "docs/exact-limit.txt", b"x" * guard.MAX_FILE_BYTES)
    assert guard.check_repository(repo)["passed"]


@pytest.mark.parametrize("paths", [
    ("docs/Readme.md", "docs/README.md"),
    ("docs/Name/first.md", "docs/name/second.md"),
    ("docs/café.md", "docs/cafe\u0301.md"),
])
def test_index_collisions_detected_without_relying_on_filesystem_case_sensitivity(repo, paths):
    index_entry(repo, paths[0], b"first")
    git(repo, "commit", "--quiet", "-m", "first path")
    index_entry(repo, paths[1], b"second")
    report = guard.check_repository(repo, staged=True)
    assert not report["passed"]
    assert report["checked_files"] == 1
    assert "collision" in " ".join(report["violations"][0]["reasons"])


@pytest.mark.parametrize("path", ["docs/CON.txt", "docs/file.", "docs/has:colon", "docs/tab\tname.txt"])
def test_windows_unsafe_names_added_directly_to_index_are_rejected(repo, path):
    index_entry(repo, path, b"safe")
    assert not guard.check_repository(repo)["passed"]


def test_symlink_does_not_read_target_and_submodule_is_rejected(repo):
    index_entry(repo, "docs/link", b"../../private.txt", mode="120000")
    assert not guard.check_repository(repo)["passed"]
    git(repo, "update-index", "--force-remove", "docs/link")
    add(repo, "README.md")
    git(repo, "commit", "--quiet", "-m", "seed")
    commit = git(repo, "rev-parse", "HEAD").strip().decode()
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},scripts/nested")
    report = guard.check_repository(repo)
    assert not report["passed"]
    assert report["violations"][0]["path"] == "scripts/nested"


def test_unmerged_index_rejected(repo):
    oid = git(repo, "hash-object", "-w", "--stdin", input_data=b"safe").strip()
    data = b"".join(b"100644 " + oid + b" " + stage + b"\tdocs/conflict.md\n" for stage in (b"1", b"2", b"3"))
    git(repo, "update-index", "--index-info", input_data=data)
    report = guard.check_repository(repo)
    assert not report["passed"]
    assert "unmerged" in " ".join(report["violations"][0]["reasons"])


def test_narrow_token_checks_do_not_print_credentials(repo, capsys):
    token = b"gh" + b"p_" + b"aB12" * 9
    add(repo, "scripts/credentials.txt", b"token=" + token)
    assert guard.main(["--root", str(repo)]) == 1
    assert token.decode() not in capsys.readouterr().out


def test_private_key_documentation_string_literal_does_not_false_positive(repo):
    add(repo, "tests/test_parser.py", b"marker = " + repr(private_key().splitlines()[0]).encode() + b"\n")
    assert guard.check_repository(repo)["passed"]


def test_invalid_git_or_subdirectory_returns_error_without_stderr(repo, capsys):
    assert guard.main(["--root", str(repo / "missing")]) == 2
    output = capsys.readouterr().out
    assert json.loads(output)["passed"] is False
    subdir = repo / "docs"
    subdir.mkdir()
    assert guard.main(["--root", str(subdir)]) == 2
    assert "repository root" in capsys.readouterr().out


def test_non_repository_is_an_error(tmp_path, capsys):
    assert guard.main(["--root", str(tmp_path)]) == 2
    assert json.loads(capsys.readouterr().out)["passed"] is False


def test_unresolvable_root_is_safe_error(repo, monkeypatch, capsys):
    def unavailable(*args, **kwargs):
        raise OSError("private system detail")

    monkeypatch.setattr(guard.Path, "resolve", unavailable)
    assert guard.main(["--root", str(repo)]) == 2
    assert "private system detail" not in capsys.readouterr().out


def test_git_unavailable_is_safe_error(repo, monkeypatch, capsys):
    def unavailable(*args, **kwargs):
        raise FileNotFoundError("some secret would be in this system message")

    monkeypatch.setattr(guard.subprocess, "run", unavailable)
    assert guard.main(["--root", str(repo)]) == 2
    assert "some secret" not in capsys.readouterr().out


def test_index_change_during_inspection_is_not_reported_as_pass(repo, monkeypatch):
    add(repo, "README.md")
    original_read = guard.read_index
    calls = 0

    def changed(root):
        nonlocal calls
        calls += 1
        raw, entries = original_read(root)
        return (raw + b"changed" if calls == 2 else raw), entries

    monkeypatch.setattr(guard, "read_index", changed)
    with pytest.raises(guard.GuardError, match="changed during inspection"):
        guard.check_repository(repo)
