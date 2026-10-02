"""Plugin candidate registry and optional adapters for TOF-SIMS Studio."""
from __future__ import annotations

from tof_sims_studio.plugins.analysis_adapters import (
    MatchMSAdapter,
    PyOpenMSAdapter,
    RBioconductorAdapter,
    SpectrumSimilarity,
)
from tof_sims_studio.plugins.base import (
    BasePluginAdapter,
    PluginAdapterHealth,
    PluginExecutionError,
    PluginUnavailableError,
)
from tof_sims_studio.plugins.format_adapters import (
    FormatMetadata,
    PyImzMLAdapter,
    PySPMAdapter,
    detect_format_adapters,
)
from tof_sims_studio.plugins.manager import (
    check_plugin_adapters,
    clear_plugin_health_cache,
    get_plugin_adapter,
    list_plugin_adapters,
    plugin_health_report,
)
from tof_sims_studio.plugins.registry import (
    PluginCandidate,
    PluginHealth,
    check_plugin_environment,
    default_plugin_candidates,
)

__all__ = [
    "BasePluginAdapter",
    "FormatMetadata",
    "MatchMSAdapter",
    "PluginAdapterHealth",
    "PluginCandidate",
    "PluginExecutionError",
    "PluginHealth",
    "PluginUnavailableError",
    "PyImzMLAdapter",
    "PyOpenMSAdapter",
    "PySPMAdapter",
    "RBioconductorAdapter",
    "SpectrumSimilarity",
    "check_plugin_adapters",
    "check_plugin_environment",
    "clear_plugin_health_cache",
    "default_plugin_candidates",
    "detect_format_adapters",
    "get_plugin_adapter",
    "list_plugin_adapters",
    "plugin_health_report",
]
