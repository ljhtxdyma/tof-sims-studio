"""Menu bar construction for the main window.

Keeps the menu structure, labels, shortcuts and tips out of
``main_window.py``. All actions are registered through the window's
``_menu_action`` / ``_register_existing_action`` helpers so the action
registry and audit behaviour stay single-sourced on the window.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from qtpy.QtGui import QActionGroup

from tof_sims_studio import APP_NAME

if TYPE_CHECKING:
    from tof_sims_studio.ui.main_window import MainWindow


def build_menus(window: MainWindow) -> None:
    menubar = window.menuBar()

    # File: opening, workspace selection and export only.
    window._file_menu = menubar.addMenu("")
    window._bind_text(window._file_menu, "File", setter="setTitle")
    file_menu = window._file_menu
    window._menu_action(
        file_menu, "open", "Open...", window._open_file_dialog,
        shortcut="Ctrl+O", tip="Open a PHI RAW data file",
    )
    window._menu_action(
        file_menu, "open_volume", "Open 3D Volume...", window._open_volume_file_dialog,
        shortcut="Ctrl+Shift+O", tip="Open an exported 3D ion volume (.npz / .h5)",
    )
    window._menu_action(
        file_menu, "set_project_folder", "Set Project Folder...", window._set_project_folder,
        tip="Choose the working folder shown in the project explorer",
    )
    # Recent files submenu (populated dynamically by _refresh_recent_files).
    window._recent_menu = file_menu.addMenu("")
    window._bind_text(window._recent_menu, "Recent Files", setter="setTitle")
    window._refresh_recent_files()
    file_menu.addSeparator()
    window._export_menu = file_menu.addMenu("")
    window._bind_text(window._export_menu, "Export", setter="setTitle")
    window._menu_action(
        window._export_menu, "export_image", "Export Image...", window._export_image,
        shortcut="Ctrl+E", tip="Save the current viewer image to PNG",
    )
    window._menu_action(
        window._export_menu,
        "export_spectrum",
        "Export Spectrum CSV...",
        window._export_spectrum,
        shortcut="Ctrl+Shift+E", tip="Export the displayed spectrum as CSV",
    )
    window._menu_action(
        window._export_menu,
        "export_spectrum_image",
        "Export Spectrum Image...",
        window._export_spectrum_image,
        tip="Export the spectrum plot with peak annotations as a publication-quality image",
    )
    file_menu.addSeparator()
    window._menu_action(
        file_menu,
        "exit",
        "Exit",
        window.close,
        shortcut="Ctrl+Q",
        tip="Close TOF-SIMS Studio",
    )

    # Analyze: one canonical home for automated and specialist analysis.
    window._analysis_menu = menubar.addMenu("")
    window._bind_text(window._analysis_menu, "Analyze", setter="setTitle")
    analysis_menu = window._analysis_menu
    window._menu_action(
        analysis_menu,
        "auto",
        "Build Full Report...",
        window._auto_analyze_dialog,
        shortcut="Ctrl+R",
        tip="Run the full analysis pipeline on the current RAW and write a report package (HTML/PDF/PPTX + QC + tables)",
    )
    window._menu_action(
        analysis_menu,
        "auto_folder",
        "Build Reports for Folder...",
        window._auto_analyze_folder_dialog,
        shortcut="Ctrl+Shift+R",
        tip="Batch-build a report package for every RAW file in a folder",
    )
    analysis_menu.addSeparator()
    # Derived views for the selected peak — previously reachable ONLY as
    # buttons inside the Peaks view; now menu-addressable with shortcuts.
    window._menu_action(
        analysis_menu,
        "generate_mapping",
        "Ion Image for Selected Peak",
        window._generate_mapping_for_selected,
        shortcut="Ctrl+M",
        tip="Generate the ion image at the selected peak's m/z",
    )
    window._menu_action(
        analysis_menu,
        "generate_depth",
        "Depth Curve for Selected Peak",
        window._generate_depth_for_selected,
        shortcut="Ctrl+D",
        tip="Stream the depth-profile curve for the selected peak's m/z",
    )
    window._menu_action(
        analysis_menu,
        "generate_3d",
        "3D Volume for Selected Peak",
        window._generate_3d_for_selected,
        shortcut="Ctrl+Shift+3",
        tip="Build the per-cycle 3D ion volume for the selected peak's m/z",
    )
    analysis_menu.addSeparator()
    window._menu_action(
        analysis_menu,
        "set_sputter_rate",
        "Set Sputter Rate...",
        window._on_set_sputter_rate,
        tip="Set the erosion rate (nm/s) to convert depth-profile cycles to depth (nm)",
    )
    window._menu_action(
        analysis_menu,
        "set_dead_time",
        "Dead Time Parameter (record only)...",
        window._on_set_dead_time,
        tip="Record the detector dead time (ns); no intensity correction is applied",
    )
    analysis_menu.addSeparator()

    window._spectrum_menu = analysis_menu.addMenu("")
    window._bind_text(window._spectrum_menu, "Peak identification", setter="setTitle")
    window._menu_action(
        window._spectrum_menu,
        "plot_reset",
        "Reset View",
        window._reset_active_plot_view,
        shortcut="Home",
        tip="Reset both axes to the full plotted data range",
    )
    window._menu_action(
        window._spectrum_menu,
        "plot_fit_y",
        "Fit Visible Y",
        window._fit_active_plot_y,
        tip="Fit the intensity axis to data inside the visible X range",
    )
    window._spectrum_menu.addSeparator()
    spectrum_log_action = window._menu_action(
        window._spectrum_menu,
        "spectrum_log",
        "Log Y",
        window._toggle_spectrum_log,
        tip="Switch the spectrum Y axis between logarithmic and linear scaling",
    )
    spectrum_log_action.setCheckable(True)
    spectrum_log_action.setChecked(window._spectrum_view.log_scale)
    window._menu_action(
        window._spectrum_menu,
        "go_to_mass",
        "Go to m/z...",
        window._on_go_to_mass,
        shortcut="Ctrl+G",
        tip="Center and zoom the spectrum at a target mass",
    )
    window._menu_action(
        window._spectrum_menu,
        "spawn_subspectrum",
        "Spawn Sub-Spectrum",
        window._on_spawn_subspectrum,
        tip="Open the last box-selected mass range as an independent sub-spectrum window",
    )
    overlay_action = window._menu_action(
        window._spectrum_menu,
        "spectrum_overlay",
        "Overlay Next Spectrum",
        window._on_toggle_spectrum_overlay,
        tip="When ON, opening a second RAW overlays its spectrum instead of replacing it",
    )
    overlay_action.setCheckable(True)
    window._menu_action(
        window._spectrum_menu,
        "clear_overlays",
        "Clear Overlays",
        window._on_clear_overlays,
        tip="Remove overlay spectra, keeping the primary spectrum",
    )
    depth_overlay_action = window._menu_action(
        window._spectrum_menu,
        "depth_overlay",
        "Overlay Depth Curves",
        window._on_toggle_depth_overlay,
        tip="When ON, selecting a second peak overlays its depth curve instead of replacing it",
    )
    depth_overlay_action.setCheckable(True)
    window._spectrum_menu.addSeparator()
    window._menu_action(
        window._spectrum_menu,
        "peak_search",
        "Peak Search",
        window._on_peak_search,
        shortcut="Ctrl+F",
        tip="Detect peaks in the total spectrum",
    )
    window._menu_action(
        window._spectrum_menu,
        "undo_peak_edit",
        "Undo Peak Edit",
        window._undo_peak_edit,
        shortcut="Ctrl+Z",
        tip="Undo the last peak-list edit",
    )
    window._menu_action(
        window._spectrum_menu,
        "redo_peak_edit",
        "Redo Peak Edit",
        window._redo_peak_edit,
        shortcut="Ctrl+Shift+Z",
        tip="Redo the last undone peak-list edit",
    )
    window._menu_action(
        window._spectrum_menu,
        "compound_id",
        "Compound ID...",
        window._on_compound_id,
        shortcut="Ctrl+I",
        tip="Match the spectrum against the reference library",
    )
    window._menu_action(
        window._spectrum_menu,
        "isotopes",
        "Isotopes...",
        window._on_isotopes_tool,
        tip="Overlay the natural isotope pattern of a formula",
    )
    window._menu_action(
        window._spectrum_menu,
        "mass_calculator",
        "Mass Calculator...",
        window._on_mass_calculator,
        tip="Compute the exact mass of a chemical formula",
    )
    window._menu_action(
        window._spectrum_menu,
        "mass_calibration",
        "Mass Calibration...",
        window._on_calibration_dialog,
        tip="Recalibrate the mass axis from reference peaks",
    )

    window._process_menu = analysis_menu.addMenu("")
    window._bind_text(window._process_menu, "Preprocessing", setter="setTitle")
    proc_menu = window._process_menu
    window._menu_action(
        proc_menu, "tic_normalize", "TIC Normalize", window._on_normalize_tic,
        tip="Normalize each pixel to its total ion count (TIC)",
    )
    window._menu_action(
        proc_menu, "mass_filter", "Mass Filter...", window._on_mass_filter_dialog,
        tip="Keep only ion events within a chosen mass range",
    )
    window._menu_action(
        proc_menu,
        "roi_crop",
        "ROI Crop / RAW Cropper...",
        window._on_roi_crop_dialog,
        tip="Crop a region of interest and optionally export a cropped RAW copy",
    )

    window._multivariate_menu = analysis_menu.addMenu("")
    window._bind_text(
        window._multivariate_menu, "Multivariate analysis", setter="setTitle"
    )
    window._menu_action(
        window._multivariate_menu,
        "pca",
        "PCA...",
        window._on_pca_dialog,
        tip="Principal component analysis of the spectral image",
    )
    window._menu_action(
        window._multivariate_menu,
        "kmeans",
        "K-Means...",
        window._on_kmeans_dialog,
        tip="K-means clustering of pixel spectra",
    )
    window._menu_action(
        window._multivariate_menu,
        "mcr",
        "MCR...",
        window._on_mcr_dialog,
        tip="Multivariate curve resolution into pure components",
    )

    window._image_menu = analysis_menu.addMenu("")
    window._bind_text(window._image_menu, "Image tools", setter="setTitle")
    window._menu_action(
        window._image_menu,
        "rgb_overlay",
        "RGB Overlay...",
        window._on_rgb_overlay,
        tip="Composite three ion images into an RGB overlay",
    )
    window._menu_action(
        window._image_menu,
        "image_math",
        "Image Math...",
        window._on_image_math,
        tip="Add/subtract/multiply/divide ion images",
    )
    window._menu_action(
        window._image_menu,
        "bin_image",
        "Bin Pixels...",
        window._on_bin_image,
        tip="Block-sum the active image by 2/4/8 to reduce noise (counts conserved)",
    )
    window._menu_action(
        window._image_menu,
        "topographic_strip",
        "Topographic Strip...",
        window._on_topographic_strip,
        tip="Flatten topography to reveal chemical contrast",
    )
    window._menu_action(
        window._image_menu,
        "linescan",
        "Linescan...",
        window._on_linescan,
        tip="Intensity profile along a line across an ion image",
    )
    window._menu_action(
        window._image_menu,
        "cross_section",
        "XZ Cross-Section...",
        window._on_cross_section,
        tip="Depth × lateral cross-section heatmap for one ion (depth-profile RAW)",
    )
    window._menu_action(
        window._image_menu,
        "roi_stats",
        "ROI Statistics...",
        window._on_roi_stats,
        tip="Compute mean/sum/std over a rectangular region of an ion image",
    )

    # View: navigation, optional panels, reset and language.
    window._view_menu = menubar.addMenu("")
    window._bind_text(window._view_menu, "View", setter="setTitle")
    view_menu = window._view_menu
    window._views_menu = view_menu.addMenu("")
    window._bind_text(window._views_menu, "Workspace view", setter="setTitle")
    window._view_action_group = QActionGroup(window)
    window._view_action_group.setExclusive(True)
    view_labels = (
        ("spectrum", "Spectrum"),
        ("peaks", "Peaks"),
        ("images", "Images"),
        ("profiles", "Profiles"),
        ("volume", "3D Volume"),
        ("qc", "QC"),
        ("platform", "System"),
    )
    for shortcut_index, (view_key, label) in enumerate(view_labels, start=1):
        action = window._menu_action(
            window._views_menu,
            f"view_{view_key}",
            label,
            lambda selected=view_key: window._show_main_view(selected),
            tip=f"Show {label}",
        )
        action.setCheckable(True)
        action.setChecked(view_key == "spectrum")
        action.setShortcut(f"Ctrl+{shortcut_index}")
        window._view_action_group.addAction(action)
        window._view_actions[view_key] = action

    window._plot_menu = view_menu.addMenu("")
    window._bind_text(window._plot_menu, "Plot navigation", setter="setTitle")
    for action_key in (
        "plot_reset",
        "plot_fit_y",
        "spectrum_log",
        "go_to_mass",
        "spawn_subspectrum",
    ):
        action = window._ui_actions[action_key]
        window._spectrum_menu.removeAction(action)
        window._plot_menu.addAction(action)

    # Rebuild the analysis submenu as a focused identification workflow.
    # Low-level view navigation and the formula calculator live elsewhere.
    for action in tuple(window._spectrum_menu.actions()):
        window._spectrum_menu.removeAction(action)
    for action_key in (
        "peak_search",
        "compound_id",
        "isotopes",
        "mass_calibration",
    ):
        window._spectrum_menu.addAction(window._ui_actions[action_key])

    window._panels_menu = view_menu.addMenu("")
    window._bind_text(window._panels_menu, "Panels", setter="setTitle")
    window._files_panel_action = window._panels_menu.addAction("")
    window._files_panel_action.setCheckable(True)
    window._files_panel_action.setChecked(False)
    window._files_panel_action.toggled.connect(window._set_files_panel_visible)
    window._bind_text(window._files_panel_action, "Workspace Sidebar")
    window._register_existing_action(
        "workspace_sidebar",
        window._files_panel_action,
        tip="Show project, recent files, and analysis status",
    )
    window._inspector_action = window._props_dock.toggleViewAction()
    window._bind_text(window._inspector_action, "Results & Activity")
    window._panels_menu.addAction(window._inspector_action)
    window._register_existing_action(
        "run_console",
        window._inspector_action,
        tip="Show analysis messages and errors",
    )

    window._reset_menu = view_menu.addMenu("")
    window._bind_text(window._reset_menu, "Remove data from view", setter="setTitle")
    window._menu_action(
        window._reset_menu,
        "clear_layers",
        "Clear Layers",
        window._clear_layers,
        tip="Remove all image/volume layers from the viewer",
    )
    window._menu_action(
        window._reset_menu,
        "clear_spectrum",
        "Clear Spectrum",
        window._clear_spectrum,
        tip="Clear the mass-spectrum plot",
    )

    window._language_menu = view_menu.addMenu("")
    window._bind_text(window._language_menu, "Language", setter="setTitle")
    window._language_group = QActionGroup(window)
    window._language_group.setExclusive(True)
    window._english_action = window._language_menu.addAction("")
    window._english_action.setCheckable(True)
    window._english_action.triggered.connect(lambda: window.set_language("en"))
    window._bind_text(window._english_action, "English")
    window._register_existing_action(
        "language_en", window._english_action, tip="Use English interface"
    )
    window._zh_action = window._language_menu.addAction("")
    window._zh_action.setCheckable(True)
    window._zh_action.triggered.connect(lambda: window.set_language("zh_CN"))
    window._bind_text(window._zh_action, "Simplified Chinese")
    window._register_existing_action(
        "language_zh", window._zh_action, tip="Use Simplified Chinese interface"
    )
    window._language_group.addAction(window._english_action)
    window._language_group.addAction(window._zh_action)

    # Tools: cross-file workflows and runtime diagnostics.
    window._tools_menu = menubar.addMenu("")
    window._bind_text(window._tools_menu, "Tools", setter="setTitle")
    tools_menu = window._tools_menu
    tools_menu.addAction(window._ui_actions["mass_calculator"])
    tools_menu.addSeparator()
    window._menu_action(
        tools_menu,
        "batch_peak_integration",
        "Batch Peak Integration...",
        window._on_batch_peak_integration,
        shortcut="Ctrl+B", tip="Integrate the peak list across many RAW files (Job Wizard)",
    )
    window._menu_action(
        tools_menu,
        "cross_sample_comparison",
        "Cross-Sample Comparison...",
        window._on_cross_sample_comparison,
        tip="Auto consensus-peak comparison matrix across samples",
    )
    window._menu_action(
        tools_menu,
        "system_plugins",
        "System & Plugins",
        window._plugin_health_dialog,
        tip="Review optional plugin and runtime availability",
    )
    tools_menu.addSeparator()
    window._menu_action(
        tools_menu,
        "header_info",
        "RAW Header Info...",
        window._show_header_info,
        tip="View all RAW header parameters: beam, sputter, calibration, acquisition",
    )

    window._help_menu = menubar.addMenu("")
    window._bind_text(window._help_menu, "Help", setter="setTitle")
    help_menu = window._help_menu
    window._menu_action(
        help_menu,
        "interaction_help",
        "Mouse & Keyboard Controls",
        window._show_interaction_help,
        shortcut="F1",
        tip="Show controls for the current workspace",
    )
    help_menu.addSeparator()
    window._about_action = window._menu_action(
        help_menu, "about", f"About {APP_NAME}", window._show_about_dialog,
        tip="About TOF-SIMS Studio",
    )
    window._update_action_states()
