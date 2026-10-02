from __future__ import annotations

from qtpy.QtGui import QAction

from tof_sims_studio.ui.context_action_bar import ContextActionBar


def _bound_bar() -> ContextActionBar:
    bar = ContextActionBar()
    keys = {
        key
        for context in bar.context_keys
        for key in bar.action_keys_for(context)
    }
    actions = {key: QAction(key.replace("_", " ").title(), bar) for key in keys}
    for key, action in actions.items():
        action.setData(key)
    bar.bind_actions(actions)
    return bar


def test_wide_context_bar_keeps_secondary_commands_in_more(qapp):
    bar = _bound_bar()
    bar.resize(4000, 52)
    bar.show()

    for context in bar.context_keys:
        bar.set_context(context)
        qapp.processEvents()

        direct = bar.direct_action_keys_for(context)
        expected = bar.action_keys_for(context)
        assert bar.visible_action_keys == direct
        assert bar.overflow_action_keys == expected[len(direct) :]
        assert bar.visible_action_keys + bar.overflow_action_keys == expected


def test_narrow_context_bar_preserves_priority_and_complete_access(qapp):
    bar = _bound_bar()
    bar.resize(430, 52)
    bar.show()
    bar.set_context("spectrum")
    qapp.processEvents()

    expected = bar.action_keys_for("spectrum")
    direct = bar.direct_action_keys_for("spectrum")
    visible = bar.visible_action_keys
    overflow = bar.overflow_action_keys

    assert visible == direct[: len(visible)]
    assert visible + overflow == expected
    assert [action.data() for action in bar._more_menu.actions()] == list(overflow)


def test_context_contract_removes_cross_workspace_duplicates():
    bar = ContextActionBar()

    assert "open_volume" not in bar.action_keys_for("volume")
    assert "system_plugins" not in bar.action_keys_for("volume")
    assert "auto" not in bar.action_keys_for("qc")
    assert "batch_peak_integration" not in bar.action_keys_for("qc")
    assert "workspace_sidebar" not in bar.action_keys_for("platform")
    assert bar.direct_action_keys_for("qc") == ()
