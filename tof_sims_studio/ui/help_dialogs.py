"""Help and about dialogs for the main window."""
from __future__ import annotations

from qtpy.QtWidgets import QMessageBox, QWidget

from tof_sims_studio import APP_AUTHOR, APP_COPYRIGHT, APP_NAME, __version__
from tof_sims_studio.ui.i18n import normalize_language, translate


def about_text() -> str:
    return "\n".join(
        [
            APP_NAME,
            f"Version: {__version__}",
            "",
            "Automated PHI RAW TOF-SIMS analysis workbench.",
            "",
            f"Author: {APP_AUTHOR}",
            APP_COPYRIGHT,
        ]
    )


def show_interaction_help(
    parent: QWidget,
    current_view: str,
    language: str = "en",
) -> None:
    language = normalize_language(language)
    if current_view in {"spectrum", "profiles"}:
        help_lines = [
            "Wheel: zoom at pointer",
            "Left or middle drag: pan",
            "Right drag or Shift+left drag: box zoom",
            "Double-click: reset the active axis or plot",
            "Esc: cancel the current gesture",
        ]
        if current_view == "spectrum":
            help_lines.append("Ctrl+left drag: select a peak range")
    elif current_view in {"images", "volume"}:
        help_lines = [
            "Drag: pan or rotate using the active napari tool",
            "Wheel: zoom or move through slices",
            "Ctrl+click: inspect the linked pixel spectrum",
        ]
    else:
        help_lines = ["Double-click or Enter: activate the selected table row"]
    plot_help = "\n".join(translate(line, language) for line in help_lines)
    shortcuts = "\n".join(
        translate(line, language)
        for line in (
            "Ctrl+1…Ctrl+7: switch scientific workspaces",
            "Ctrl+drag on the spectrum: box-select a peak to identify its formula",
            "Ctrl+M / Ctrl+D / Ctrl+Shift+3: ion image / depth curve / 3D volume for the selected peak",
            "Home: reset the active plot",
            "Ctrl+G: go to m/z",
            "Ctrl+R: build the full report package",
            "F1: show this help",
        )
    )
    QMessageBox.information(
        parent,
        translate("Mouse & Keyboard Controls", language),
        f"{plot_help}\n\n{shortcuts}",
    )


def show_about_dialog(parent: QWidget, language: str = "en") -> None:
    language = normalize_language(language)
    QMessageBox.about(parent, translate(f"About {APP_NAME}", language), about_text())
