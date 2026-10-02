"""R runtime discovery and package probes for optional plugins."""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
import shutil
# Rscript is resolved to an executable path and always invoked with shell disabled.
import subprocess  # nosec B404


class RRuntimeError(RuntimeError):
    """Raised when the R runtime cannot complete a probe."""


class RScriptNotFoundError(RRuntimeError):
    """Raised when no usable Rscript executable can be found."""


class RPackageNotInstalledError(RRuntimeError):
    """Raised when a requested R package is not installed."""


@lru_cache(maxsize=1)
def find_rscript() -> str | None:
    """Return a usable Rscript executable path, including the bundled conda env."""
    explicit = os.environ.get("TOF_SIMS_RSCRIPT")
    for candidate in _rscript_candidates(explicit):
        resolved = _resolve_executable(candidate)
        if resolved:
            return resolved
    return None


@lru_cache(maxsize=64)
def r_package_version(
    package_name: str,
    *,
    timeout_s: int = 30,
    rscript: str | None = None,
) -> str:
    """Return an installed R package version without shell execution."""
    resolved_rscript = rscript or find_rscript()
    if not resolved_rscript:
        raise RScriptNotFoundError(
            "Rscript was not found; set TOF_SIMS_RSCRIPT or install the tof-sims-r runtime"
        )

    escaped_package = package_name.replace("\\", "\\\\").replace("'", "\\'")
    expression = (
        f"version <- tryCatch(as.character(utils::packageVersion('{escaped_package}')), "
        "error=function(e) NA_character_); "
        "if (is.na(version)) { quit(status=42) }; "
        "cat(version)"
    )
    result = subprocess.run(  # nosec B603
        [resolved_rscript, "--vanilla", "-e", expression],
        capture_output=True,
        env=_r_subprocess_env(resolved_rscript),
        shell=False,
        text=True,
        timeout=timeout_s,
    )
    if result.returncode == 42:
        raise RPackageNotInstalledError(f"R package {package_name} is not installed")
    if result.returncode != 0:
        stderr = result.stderr.strip() or "no stderr"
        raise RRuntimeError(f"R package probe failed for {package_name}: {stderr}")
    return result.stdout.strip() or "unknown"


@lru_cache(maxsize=16)
def r_package_versions(
    package_names: tuple[str, ...],
    *,
    timeout_s: int = 30,
    rscript: str | None = None,
) -> dict[str, str]:
    """Return installed R package versions with a single Rscript process."""
    resolved_rscript = rscript or find_rscript()
    if not resolved_rscript:
        raise RScriptNotFoundError(
            "Rscript was not found; set TOF_SIMS_RSCRIPT or install the tof-sims-r runtime"
        )

    names = tuple(_dedupe([str(name) for name in package_names if str(name).strip()]))
    if not names:
        return {}

    quoted = ", ".join("'" + name.replace("\\", "\\\\").replace("'", "\\'") + "'" for name in names)
    expression = (
        f"pkgs <- c({quoted}); "
        "for (pkg in pkgs) { "
        "version <- tryCatch(as.character(utils::packageVersion(pkg)), "
        "error=function(e) NA_character_); "
        "if (is.na(version)) version <- '__NOT_INSTALLED__'; "
        "cat(pkg, '\\t', version, '\\n', sep='') "
        "}"
    )
    result = subprocess.run(  # nosec B603
        [resolved_rscript, "--vanilla", "-e", expression],
        capture_output=True,
        env=_r_subprocess_env(resolved_rscript),
        shell=False,
        text=True,
        timeout=timeout_s,
    )
    if result.returncode != 0:
        stderr = result.stderr.strip() or "no stderr"
        raise RRuntimeError(f"R package batch probe failed: {stderr}")

    versions: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "\t" not in line:
            continue
        package_name, package_version_text = line.split("\t", 1)
        versions[package_name.strip()] = package_version_text.strip() or "unknown"
    for name in names:
        versions.setdefault(name, "__NOT_INSTALLED__")
    return versions


def clear_r_runtime_cache() -> None:
    """Clear cached runtime probes; mainly useful for tests and installer flows."""
    find_rscript.cache_clear()
    r_package_version.cache_clear()
    r_package_versions.cache_clear()


def _rscript_candidates(explicit: str | None) -> list[str]:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)

    path_rscript = shutil.which("Rscript")
    if path_rscript:
        candidates.append(path_rscript)

    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        candidates.extend(_rscript_locations(Path(conda_prefix)))

    for home in _home_candidates():
        candidates.extend(_rscript_locations(home / ".conda" / "envs" / "tof-sims-r"))

    return _dedupe(candidates)


def _rscript_locations(prefix: Path) -> list[str]:
    return [
        str(prefix / "Scripts" / "Rscript.exe"),
        str(prefix / "bin" / "Rscript"),
        str(prefix / "lib" / "R" / "bin" / "Rscript.exe"),
        str(prefix / "lib" / "R" / "bin" / "x64" / "Rscript.exe"),
    ]


def _home_candidates() -> list[Path]:
    homes: list[Path] = []
    for name in ("USERPROFILE", "HOME"):
        value = os.environ.get(name)
        if value:
            homes.append(Path(value))
    try:
        homes.append(Path.home())
    except RuntimeError:
        pass
    return _dedupe_paths(homes)


def _resolve_executable(candidate: str) -> str | None:
    path = Path(candidate)
    if path.parent != Path("."):
        return str(path) if path.is_file() else None
    return shutil.which(candidate)


def _r_subprocess_env(rscript: str) -> dict[str, str]:
    env = os.environ.copy()
    prefix = _conda_prefix_from_rscript(Path(rscript))
    if prefix is None:
        return env

    path_entries = [
        prefix,
        prefix / "Library" / "mingw-w64" / "bin",
        prefix / "Library" / "usr" / "bin",
        prefix / "Library" / "bin",
        prefix / "Scripts",
        prefix / "bin",
        prefix / "lib" / "R" / "bin" / "x64",
        prefix / "lib" / "R" / "bin",
    ]
    existing = [str(path) for path in path_entries if path.exists()]
    current_path = env.get("PATH", "")
    env["PATH"] = os.pathsep.join([*existing, current_path] if current_path else existing)
    env.setdefault("CONDA_PREFIX", str(prefix))
    r_home = prefix / "lib" / "R"
    if r_home.exists():
        env.setdefault("R_HOME", str(r_home))
    return env


def _conda_prefix_from_rscript(rscript: Path) -> Path | None:
    for parent in rscript.resolve(strict=False).parents:
        if (parent / "conda-meta").is_dir():
            return parent
    return None


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        key = os.path.normcase(os.path.abspath(value))
        if key not in seen:
            seen.add(key)
            unique.append(value)
    return unique


def _dedupe_paths(values: list[Path]) -> list[Path]:
    seen: set[str] = set()
    unique: list[Path] = []
    for value in values:
        key = os.path.normcase(str(value.resolve(strict=False)))
        if key not in seen:
            seen.add(key)
            unique.append(value)
    return unique
