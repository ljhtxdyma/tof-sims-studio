"""Plugin adapter catalog and health reporting."""
from __future__ import annotations

from collections.abc import Iterable
import copy
import time

from tof_sims_studio.plugins.analysis_adapters import (
    MatchMSAdapter,
    PyOpenMSAdapter,
    RBioconductorAdapter,
)
from tof_sims_studio.plugins.base import BasePluginAdapter
from tof_sims_studio.plugins.format_adapters import PyImzMLAdapter, PySPMAdapter
from tof_sims_studio.plugins.registry import (
    PluginCandidate,
    check_plugin_environment,
)


def list_plugin_adapters() -> list[BasePluginAdapter]:
    """Return all known adapters without importing optional plugin packages."""
    return [
        PyImzMLAdapter(),
        PySPMAdapter(),
        MatchMSAdapter(),
        PyOpenMSAdapter(),
        RBioconductorAdapter(plugin_id="r.cardinal", package_name="Cardinal"),
        RBioconductorAdapter(plugin_id="r.maldiquant", package_name="MALDIquant"),
        RBioconductorAdapter(plugin_id="r.msnbase", package_name="MSnbase"),
    ]


def get_plugin_adapter(plugin_id: str) -> BasePluginAdapter:
    for adapter in list_plugin_adapters():
        if adapter.plugin_id == plugin_id:
            return adapter
    raise KeyError(f"Unknown plugin adapter: {plugin_id}")


def check_plugin_adapters(
    adapters: Iterable[BasePluginAdapter] | None = None,
) -> list[dict[str, object]]:
    resolved = list_plugin_adapters() if adapters is None else list(adapters)
    return [adapter.health().to_dict() for adapter in resolved]


def plugin_health_report(
    candidates: list[PluginCandidate] | None = None,
    *,
    use_cache: bool = False,
    ttl_s: float = 900.0,
) -> list[dict[str, object]]:
    """Merge candidate health with adapter metadata for CLI/QC output."""
    if candidates is None and use_cache:
        cached = _plugin_health_cache_get(ttl_s)
        if cached is not None:
            return cached

    candidate_health = check_plugin_environment(candidates)
    adapters_by_id = {adapter.plugin_id: adapter for adapter in list_plugin_adapters()}
    report: list[dict[str, object]] = []
    for health in candidate_health:
        entry = health.to_dict()
        adapter = adapters_by_id.get(health.candidate.plugin_id)
        if adapter:
            entry.update(
                {
                    "adapter": type(adapter).__name__,
                    "capabilities": list(adapter.capabilities),
                    "enabled_by_default": False,
                    "adapter_available": bool(entry["available"]),
                    "adapter_message": str(entry["message"]),
                }
            )
        else:
            entry.update(
                {
                    "adapter": None,
                    "capabilities": [],
                    "enabled_by_default": False,
                    "adapter_available": False,
                    "adapter_message": "No adapter registered",
                }
            )
        report.append(entry)
    if candidates is None and use_cache:
        _plugin_health_cache_set(report)
    return report


_PLUGIN_HEALTH_CACHE: tuple[float, list[dict[str, object]]] | None = None


def clear_plugin_health_cache() -> None:
    """Clear the process-local plugin health report cache."""
    global _PLUGIN_HEALTH_CACHE
    _PLUGIN_HEALTH_CACHE = None


def _plugin_health_cache_get(ttl_s: float) -> list[dict[str, object]] | None:
    if _PLUGIN_HEALTH_CACHE is None:
        return None
    created_at, report = _PLUGIN_HEALTH_CACHE
    if time.monotonic() - created_at > ttl_s:
        return None
    return copy.deepcopy(report)


def _plugin_health_cache_set(report: list[dict[str, object]]) -> None:
    global _PLUGIN_HEALTH_CACHE
    _PLUGIN_HEALTH_CACHE = (time.monotonic(), copy.deepcopy(report))


__all__ = [
    "check_plugin_adapters",
    "get_plugin_adapter",
    "list_plugin_adapters",
    "plugin_health_report",
    "clear_plugin_health_cache",
]
