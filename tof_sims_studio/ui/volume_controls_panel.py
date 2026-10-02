"""3D volume controls panel construction for the main window.

Pure widget construction: labels, tooltips, layout and signal wiring for
the Source / Compare / Export control tabs. All behaviour stays on the
window handlers the widgets are wired to; this module only builds the
presentation.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from tof_sims_studio.ui.main_window import MainWindow


def build_volume_controls_panel(window: MainWindow) -> QWidget:
    panel = QFrame()
    panel.setObjectName("VolumeViewerTab")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(8)
    title = QLabel()
    title.setObjectName("SectionTitle")
    subtitle = QLabel()
    subtitle.setObjectName("MutedText")
    subtitle.setWordWrap(True)
    window._bind_text(title, "Volume controls")
    window._bind_text(
        subtitle,
        "Open extracted H5/NPZ ion-volume data, choose a peak, and render it in 3D.",
    )
    layout.addWidget(title)
    layout.addWidget(subtitle)

    def volume_button(key: str, label: str, tip: str, handler) -> QPushButton:
        button = QPushButton()
        button.setObjectName("VolumeActionButton")
        window._bind_text(button, label)
        window._bind_text(button, label, setter="setAccessibleName")
        window._bind_text(button, tip, setter="setToolTip")
        window._bind_text(button, tip, setter="setAccessibleDescription")
        window._volume_buttons[key] = button
        window._volume_button_handlers[key] = handler
        button.clicked.connect(
            lambda _checked=False, action_key=key: window._dispatch_volume_action(
                action_key
            )
        )
        return button

    window._volume_tabs = QTabWidget()
    window._volume_tabs.setObjectName("VolumeControlTabs")

    source_tab = QScrollArea()
    source_tab.setObjectName("VolumeSourceScroll")
    source_tab.setWidgetResizable(True)
    source_tab.setFrameShape(QFrame.NoFrame)
    source_content = QWidget()
    source_layout = QVBoxLayout(source_content)
    source_layout.setContentsMargins(6, 6, 6, 6)
    source_layout.setSpacing(7)

    source_buttons = QHBoxLayout()
    source_buttons.addWidget(
        volume_button(
            "open_file",
            "Open file",
            "Open an H5 or NPZ ion-volume file",
            window._open_volume_file_dialog,
        )
    )
    source_buttons.addWidget(
        volume_button(
            "open_folder",
            "Open folder",
            "Open a folder containing NPZ ion volumes",
            window._open_volume_folder_dialog,
        )
    )
    source_layout.addLayout(source_buttons)

    peak_title = QLabel()
    peak_title.setObjectName("ControlGroupLabel")
    window._bind_text(peak_title, "Peak Channels")
    window._volume_peak_list = QListWidget()
    window._volume_peak_list.setObjectName("VolumePeakList")
    window._volume_peak_list.setMinimumHeight(120)
    window._volume_peak_list.itemDoubleClicked.connect(
        lambda _item: window._load_selected_volume()
    )
    peak_title.setBuddy(window._volume_peak_list)
    window._bind_text(
        window._volume_peak_list, "Peak Channels", setter="setAccessibleName"
    )
    window._bind_text(
        window._volume_peak_list,
        "Choose the ion-volume channel to render",
        setter="setToolTip",
    )
    window._bind_text(
        window._volume_peak_list,
        "Choose the ion-volume channel to render",
        setter="setAccessibleDescription",
    )
    source_layout.addWidget(peak_title)
    source_layout.addWidget(window._volume_peak_list)

    downsample_label = QLabel()
    crop_label = QLabel()
    window._bind_text(downsample_label, "Downsample")
    window._bind_text(crop_label, "Center crop")
    window._volume_downsample_combo = QComboBox()
    window._volume_downsample_combo.setObjectName("VolumeDownsample")
    window._volume_downsample_combo.addItems(["1x", "2x", "4x", "8x"])
    window._volume_crop_combo = QComboBox()
    window._volume_crop_combo.setObjectName("VolumeCrop")
    window._volume_crop_combo.addItems(["100%", "80%", "60%", "50%"])
    window._volume_log_check = QCheckBox()
    window._bind_text(window._volume_log_check, "Log intensity")
    window._volume_log_check.setChecked(True)
    render_label = QLabel()
    window._bind_text(render_label, "Rendering mode")
    window._volume_render_combo = QComboBox()
    window._volume_render_combo.setObjectName("VolumeRenderMode")
    window._volume_render_combo.addItem(window._tr("Attenuated MIP"), "attenuated_mip")
    window._volume_render_combo.addItem(window._tr("Iso-surface"), "iso")
    opacity_label = QLabel()
    window._bind_text(opacity_label, "Opacity")
    window._volume_opacity = QDoubleSpinBox()
    window._volume_opacity.setObjectName("VolumeOpacity")
    window._volume_opacity.setRange(0.1, 1.0)
    window._volume_opacity.setSingleStep(0.05)
    window._volume_opacity.setDecimals(2)
    window._volume_opacity.setValue(0.9)
    iso_lower_label = QLabel()
    window._bind_text(iso_lower_label, "Lower threshold (%)")
    iso_upper_label = QLabel()
    window._bind_text(iso_upper_label, "Upper threshold (%)")
    window._volume_iso_lower = QDoubleSpinBox()
    window._volume_iso_lower.setObjectName("VolumeIsoLower")
    window._volume_iso_lower.setRange(0.0, 99.0)
    window._volume_iso_lower.setSingleStep(1.0)
    window._volume_iso_lower.setDecimals(1)
    window._volume_iso_lower.setValue(20.0)
    window._volume_iso_upper = QDoubleSpinBox()
    window._volume_iso_upper.setObjectName("VolumeIsoUpper")
    window._volume_iso_upper.setRange(1.0, 100.0)
    window._volume_iso_upper.setSingleStep(1.0)
    window._volume_iso_upper.setDecimals(1)
    window._volume_iso_upper.setValue(100.0)
    field_metadata = (
        (
            downsample_label,
            window._volume_downsample_combo,
            "Downsample",
            "Choose the rendering downsample factor",
        ),
        (
            crop_label,
            window._volume_crop_combo,
            "Center crop",
            "Choose the centered crop used for rendering",
        ),
        (
            render_label,
            window._volume_render_combo,
            "Rendering mode",
            "Choose volume or iso-surface rendering",
        ),
        (
            opacity_label,
            window._volume_opacity,
            "Opacity",
            "Set the rendered volume opacity",
        ),
        (
            iso_lower_label,
            window._volume_iso_lower,
            "Lower threshold (%)",
            "Lower iso-surface threshold as a percentage of the display intensity range",
        ),
        (
            iso_upper_label,
            window._volume_iso_upper,
            "Upper threshold (%)",
            "Upper clipping threshold as a percentage of the display intensity range",
        ),
    )
    for field_label, field, source, tip in field_metadata:
        field_label.setBuddy(field)
        window._bind_text(field, source, setter="setAccessibleName")
        window._bind_text(field, tip, setter="setToolTip")
        window._bind_text(field, tip, setter="setAccessibleDescription")
    window._bind_text(
        window._volume_log_check, "Log intensity", setter="setAccessibleName"
    )
    window._bind_text(
        window._volume_log_check,
        "Apply log intensity scaling before rendering",
        setter="setToolTip",
    )
    window._bind_text(
        window._volume_log_check,
        "Apply log intensity scaling before rendering",
        setter="setAccessibleDescription",
    )
    render_form = QFormLayout()
    render_form.setContentsMargins(0, 0, 0, 0)
    render_form.addRow(downsample_label, window._volume_downsample_combo)
    render_form.addRow(crop_label, window._volume_crop_combo)
    render_form.addRow(render_label, window._volume_render_combo)
    render_form.addRow(opacity_label, window._volume_opacity)
    render_form.addRow(iso_lower_label, window._volume_iso_lower)
    render_form.addRow(iso_upper_label, window._volume_iso_upper)
    source_layout.addLayout(render_form)
    source_layout.addWidget(window._volume_log_check)

    render_buttons = QHBoxLayout()
    load_btn = volume_button(
        "load",
        "Render selected",
        "Render the selected peak channel as a 3D volume",
        window._load_selected_volume,
    )
    load_btn.setObjectName("PrimaryCommandButton")
    render_buttons.addWidget(load_btn)
    render_buttons.addWidget(
        volume_button(
            "plot_depth",
            "Plot depth",
            "Plot the selected channel across volume slices",
            window._plot_selected_volume_depth_profile,
        )
    )
    # Render after the sampling/display parameters it consumes.  The old
    # insertion index placed this action above those fields, which read as
    # an out-of-order form and encouraged rendering stale settings.
    source_layout.addLayout(render_buttons)

    model_buttons = QHBoxLayout()
    model_btn = volume_button(
        "make_model",
        "Make Model",
        "Build an iso-surface model from the lower/upper thresholds",
        window._make_iso_model,
    )
    model_btn.setObjectName("PrimaryCommandButton")
    model_buttons.addWidget(model_btn)
    source_layout.addLayout(model_buttons)

    preset_buttons = QHBoxLayout()
    preset_buttons.addWidget(
        volume_button(
            "save_view",
            "Save view",
            "Save the current 3D camera preset",
            window._save_volume_camera_preset,
        )
    )
    preset_buttons.addWidget(
        volume_button(
            "load_view",
            "Load view",
            "Load a saved 3D camera preset",
            window._load_volume_camera_preset,
        )
    )
    source_layout.addLayout(preset_buttons)
    window._volume_status = QLabel()
    window._volume_status.setObjectName("MutedText")
    window._volume_status.setWordWrap(True)
    window._bind_text(window._volume_status, "No 3D volume source loaded.")
    source_layout.addWidget(window._volume_status)
    source_layout.addStretch(1)
    source_tab.setWidget(source_content)

    compare_tab = QWidget()
    compare_layout = QVBoxLayout(compare_tab)
    compare_layout.setContentsMargins(8, 8, 8, 8)
    compare_layout.setSpacing(8)
    compare_hint = QLabel()
    compare_hint.setObjectName("MutedText")
    compare_hint.setWordWrap(True)
    window._bind_text(
        compare_hint,
        "Load a second volume source and overlay one channel from each source.",
    )
    compare_layout.addWidget(compare_hint)
    compare_source_buttons = QHBoxLayout()
    compare_source_buttons.addWidget(
        volume_button(
            "open_compare_file",
            "Open B file",
            "Open the comparison H5 or NPZ file",
            window._open_volume_compare_file_dialog,
        )
    )
    compare_source_buttons.addWidget(
        volume_button(
            "open_compare_folder",
            "Open B folder",
            "Open the comparison NPZ folder",
            window._open_volume_compare_folder_dialog,
        )
    )
    compare_layout.addLayout(compare_source_buttons)
    compare_peak_label = QLabel()
    compare_peak_label.setObjectName("ControlGroupLabel")
    window._bind_text(compare_peak_label, "Comparison channel")
    compare_layout.addWidget(compare_peak_label)
    window._volume_compare_peak_combo = QComboBox()
    window._volume_compare_peak_combo.setObjectName("VolumeComparePeakCombo")
    compare_peak_label.setBuddy(window._volume_compare_peak_combo)
    window._bind_text(
        window._volume_compare_peak_combo,
        "Comparison channel",
        setter="setAccessibleName",
    )
    window._bind_text(
        window._volume_compare_peak_combo,
        "Choose the channel from source B to overlay",
        setter="setToolTip",
    )
    window._bind_text(
        window._volume_compare_peak_combo,
        "Choose the channel from source B to overlay",
        setter="setAccessibleDescription",
    )
    compare_layout.addWidget(window._volume_compare_peak_combo)
    compare_btn = volume_button(
        "compare",
        "Overlay A / B",
        "Overlay the selected channels from sources A and B",
        window._load_compare_volume_overlay,
    )
    compare_btn.setObjectName("PrimaryCommandButton")
    compare_layout.addWidget(compare_btn)
    compare_layout.addStretch(1)

    export_tab = QWidget()
    export_layout = QVBoxLayout(export_tab)
    export_layout.setContentsMargins(8, 8, 8, 8)
    export_layout.setSpacing(8)
    export_hint = QLabel()
    export_hint.setObjectName("MutedText")
    export_hint.setWordWrap(True)
    window._bind_text(
        export_hint,
        "Export the current 3D presentation or an iso-surface mesh.",
    )
    export_layout.addWidget(export_hint)
    export_layout.addWidget(
        volume_button(
            "record",
            "Record turntable",
            "Record a rotating GIF or MP4 of the current volume",
            window._record_volume_turntable_dialog,
        )
    )
    export_layout.addWidget(
        volume_button(
            "export_mesh",
            "Export iso-surface mesh...",
            "Export the current volume as a PLY iso-surface mesh",
            window._on_export_iso_mesh,
        )
    )
    export_layout.addStretch(1)

    window._volume_tabs.addTab(source_tab, "")
    window._volume_tabs.addTab(compare_tab, "")
    window._volume_tabs.addTab(export_tab, "")
    window._bind_tab(window._volume_tabs, 0, "Source")
    window._bind_tab(window._volume_tabs, 1, "Compare")
    window._bind_tab(window._volume_tabs, 2, "Export")
    layout.addWidget(window._volume_tabs, stretch=1)
    panel.setMinimumWidth(280)
    panel.setMaximumWidth(360)
    window._update_volume_button_states()
    return panel
