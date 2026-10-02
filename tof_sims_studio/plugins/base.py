"""Shared plugin adapter primitives.

Adapters in this package are deliberately lazy: constructing or listing them must
not import heavyweight scientific packages. Real imports happen only when a
plugin operation is explicitly invoked.
"""
from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec
from typing import ClassVar


class PluginUnavailableError(RuntimeError):
    """Raised when an optional plugin dependency is not available."""


class PluginExecutionError(RuntimeError):
    """Raised when an optional plugin fails while executing an operation."""


@dataclass(frozen=True)
class PluginAdapterHealth:
    plugin_id: str
    adapter: str
    available: bool
    capabilities: tuple[str, ...]
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "plugin_id": self.plugin_id,
            "adapter": self.adapter,
            "available": self.available,
            "capabilities": list(self.capabilities),
            "message": self.message,
        }


class BasePluginAdapter:
    """Base class for optional plugin adapters."""

    plugin_id: ClassVar[str]
    display_name: ClassVar[str]
    dependencies: ClassVar[tuple[str, ...]] = ()
    capabilities: ClassVar[tuple[str, ...]] = ()

    def ensure_available(self) -> None:
        missing = [
            dependency
            for dependency in self.dependencies
            if not _module_available(dependency)
        ]
        if missing:
            joined = ", ".join(missing)
            raise PluginUnavailableError(
                f"{self.plugin_id} requires optional dependency: {joined}"
            )

    def health(self) -> PluginAdapterHealth:
        missing = [
            dependency
            for dependency in self.dependencies
            if not _module_available(dependency)
        ]
        if missing:
            return PluginAdapterHealth(
                plugin_id=self.plugin_id,
                adapter=type(self).__name__,
                available=False,
                capabilities=self.capabilities,
                message="Missing optional dependency: " + ", ".join(missing),
            )
        return PluginAdapterHealth(
            plugin_id=self.plugin_id,
            adapter=type(self).__name__,
            available=True,
            capabilities=self.capabilities,
            message="Adapter dependencies are importable",
        )


def _module_available(module_name: str) -> bool:
    try:
        return find_spec(module_name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False
