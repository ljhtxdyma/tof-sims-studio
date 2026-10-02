"""TOF-SIMS Studio - multi-format TOF-SIMS data processing toolkit."""
from __future__ import annotations

import os
import shutil
import sys

APP_NAME = "TOF-SIMS Studio"
APP_AUTHOR = "苏州国家实验室/刘嘉辉"
APP_COPYRIGHT = f"版权作者：{APP_AUTHOR}"
__version__ = "0.1.0"
__author__ = APP_AUTHOR
__copyright__ = APP_COPYRIGHT


def main() -> int:
    """Delegate to the single guarded package entry point."""
    from tof_sims_studio.__main__ import main as entrypoint

    return entrypoint()


def _guard_loky_physical_core_probe() -> None:
    """Cap loky's CPU count when its physical-core probe cannot run.

    joblib/loky detects physical cores on Windows via ``powershell.exe``
    (Get-CimInstance) with a deprecated ``wmic.exe`` fallback. On hosts where
    neither binary is resolvable (stripped PATH shells, Windows builds without
    WMIC), the failed probe prints a full traceback + warning and falls back
    to the logical core count anyway. Setting ``LOKY_MAX_CPU_COUNT`` upfront
    (the remedy loky itself documents) skips the probe entirely with identical
    behavior. Never overrides a user-provided value, and does nothing when at
    least one probe binary exists.
    """
    if sys.platform != "win32":
        return
    if os.environ.get("LOKY_MAX_CPU_COUNT"):
        return
    if shutil.which("powershell.exe") or shutil.which("wmic.exe"):
        return
    os.environ["LOKY_MAX_CPU_COUNT"] = str(os.cpu_count() or 1)


_guard_loky_physical_core_probe()


__all__ = [
    "APP_AUTHOR",
    "APP_COPYRIGHT",
    "APP_NAME",
    "main",
    "__author__",
    "__copyright__",
    "__version__",
]
