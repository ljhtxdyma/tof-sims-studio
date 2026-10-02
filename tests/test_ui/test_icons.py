"""Semantic icon set contracts for the compact toolbar redesign."""
from __future__ import annotations

from tof_sims_studio.ui.context_action_bar import _CONTEXT_ACTIONS
from tof_sims_studio.ui.icons import _DRAWERS, _TEXT_GLYPHS, command_icon, has_icon
from tof_sims_studio.ui.view_command_bar import _PRIMARY_TOOLS, _VIEWS


def test_every_view_and_primary_tool_has_a_distinct_icon(qapp):
    # Views key icons by view key; primary tools carry a separate icon name.
    icon_keys = [key for key, *_ in _VIEWS] + [icon for _k, _l, icon, _t in _PRIMARY_TOOLS]
    icons = [command_icon(key) for key in icon_keys]

    assert all(not icon.isNull() for icon in icons)
    assert len({icon.cacheKey() for icon in icons}) == len(icon_keys)


def test_direct_context_actions_have_icons(qapp):
    """High-frequency (directly shown) context commands must carry a glyph."""
    direct_keys = {
        key
        for _title, direct, _secondary in _CONTEXT_ACTIONS.values()
        for key in direct
    }
    missing = sorted(key for key in direct_keys if not has_icon(key))

    assert missing == []


def test_all_declared_icons_render_non_null(qapp):
    for key in sorted(set(_DRAWERS) | set(_TEXT_GLYPHS)):
        assert not command_icon(key).isNull(), key


def test_unknown_key_yields_empty_icon_without_crashing(qapp):
    assert command_icon("no_such_command").isNull()
    assert not has_icon("no_such_command")
