"""Tests for main window."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from qtpy.QtCore import QRect, Qt
from qtpy.QtWidgets import (
    QFileDialog,
    QLabel,
    QStackedWidget,
    QTableWidget,
    QToolBar,
    QWidget,
)

from tof_sims_studio import APP_AUTHOR, APP_COPYRIGHT, APP_NAME
from tof_sims_studio.ui.main_window import MainWindow


class TestMainWindow:
    def test_create_window_has_components(self):
        window = MainWindow()
        assert window._napari_canvas is None
        assert window.spectrum_panel is not None
        assert window.project_explorer is not None
        assert window.properties_panel is not None

    def test_primary_spectrum_and_profile_default_to_linear(self):
        window = MainWindow()

        assert not window._spectrum_view.log_scale
        assert not window.spectrum_panel.log_scale
        assert window.spectrum_panel.ax.get_yscale() == "linear"
        assert not window._depth_panel.log_scale
        assert window._depth_panel.ax.get_yscale() == "linear"

    def test_go_to_mass_centers_a_real_spectrum_without_changing_linear_y(
        self, monkeypatch
    ):
        from qtpy.QtWidgets import QInputDialog

        window = MainWindow()
        mass_axis = np.linspace(1.0, 200.0, 2_000)
        intensity = np.linspace(1.0, 20_000.0, mass_axis.size)
        window._spec_mass_axis = mass_axis
        window._spec_intensity = intensity
        window.spectrum_panel.plot_spectrum(mass_axis, intensity)
        window._update_action_states()
        window._view_stack.setCurrentWidget(window._views["images"])
        monkeypatch.setattr(
            QInputDialog,
            "getDouble",
            lambda *args, **kwargs: (73.25, True),
        )

        window._ui_actions["go_to_mass"].trigger()

        left, right = window.spectrum_panel.ax.get_xlim()
        assert left < 73.25 < right
        assert right - left <= 4.01
        assert window._view_stack.currentWidget() is window._views["spectrum"]
        assert window.spectrum_panel.ax.get_yscale() == "linear"
        assert "73.2500" in window.statusBar().currentMessage()

    def test_go_to_mass_near_zero_keeps_mass_axis_nonnegative(self, monkeypatch):
        from qtpy.QtWidgets import QInputDialog

        window = MainWindow()
        mass_axis = np.linspace(-1.0, 20.0, 2_101)
        intensity = np.linspace(1.0, 20_000.0, mass_axis.size)
        window._spec_mass_axis = mass_axis
        window._spec_intensity = intensity
        window.spectrum_panel.plot_spectrum(mass_axis, intensity)
        window._update_action_states()
        dialog_bounds = {}

        def _near_zero_mass(*args, **kwargs):
            dialog_bounds["minimum"] = float(args[4])
            dialog_bounds["maximum"] = float(args[5])
            return 0.05, True

        monkeypatch.setattr(QInputDialog, "getDouble", _near_zero_mass)

        window._ui_actions["go_to_mass"].trigger()

        left, right = window.spectrum_panel.ax.get_xlim()
        assert dialog_bounds == {"minimum": 0.0, "maximum": 20.0}
        assert left == 0.0
        assert left < 0.05 < right
        assert window.spectrum_panel.home_limits[0][0] == 0.0

    def test_window_has_five_focused_top_level_menus(self):
        window = MainWindow()

        labels = [action.text() for action in window.menuBar().actions()]
        assert labels == ["File", "Analyze", "View", "Tools", "Help"]

    def test_start_page_open_button_uses_the_canonical_open_command(self):
        # The no-data page must not grow a second file-loading path; its button
        # has to route through the same registered action as File > Open.
        window = MainWindow()
        dispatched: list[str] = []
        window._dispatch_ui_action = dispatched.append

        window._spectrum_view.open_requested.emit()
        assert dispatched == ["open"]

    def test_window_title(self):
        window = MainWindow()
        assert "TOF-SIMS" in window.windowTitle()

    def test_window_uses_application_icon(self):
        window = MainWindow()

        assert not window.windowIcon().isNull()

    def test_window_uses_instrument_theme(self):
        window = MainWindow()
        assert "QMainWindow" in window.styleSheet()
        assert "Segoe UI" in window.styleSheet()
        assert window.findChild(QWidget, "ViewCommandBar") is not None

    def test_theme_uses_light_blue_palette_and_action_hierarchy(self):
        window = MainWindow()
        style = window.styleSheet().lower()

        assert "#ffffff" in style  # white command and work surfaces
        assert "#f4f8fc" in style  # light-blue application background
        assert "#17324d" in style  # blue primary text
        assert "#1268b3" in style  # scientific action blue
        assert "qwidget#contextactionbar" in style
        assert 'variant="primary"' in style
        assert 'variant="secondary"' in style

    def test_context_bar_replaces_duplicate_spectrum_strip(self):
        window = MainWindow()

        assert window._context_bar.context_keys == (
            "spectrum",
            "images",
            "profiles",
            "volume",
            "peaks",
            "qc",
            "platform",
        )
        assert window._spectrum_view._strip.isHidden()
        assert not window._ui_actions["spectrum_log"].isChecked()
        assert window.spectrum_panel.ax.get_yscale() == "linear"

    def test_command_bar_replaces_legacy_toolbar_with_two_labeled_actions(self):
        window = MainWindow()

        assert window.findChildren(QToolBar) == []
        assert window.findChild(QWidget, "MainToolbar") is None
        assert window._view_bar.tool_keys == ("open", "auto")
        assert [
            button.text() for button in window._view_bar._tool_buttons.values()
        ] == ["Open", "Analyze"]
        assert all(
            button.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
            and not button.icon().isNull()
            for button in window._view_bar._tool_buttons.values()
        )
        assert all(
            button.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
            and not button.icon().isNull()
            for button in window._view_bar._view_buttons.values()
        )

    def test_chinese_translates_all_new_shell_chrome(self):
        window = MainWindow()
        window.set_language("zh_CN")
        assert window._view_bar._view_buttons["images"].text() == "图像"
        assert window._view_bar._view_buttons["peaks"].text() == "峰表"
        assert "platform" not in window._view_bar._view_buttons
        assert window._view_actions["platform"].text() == "系统"
        assert window._view_bar._tool_buttons["open"].text() == "打开"
        assert window._view_bar._tool_buttons["auto"].text() == "分析"
        assert window._context_bar._title.text() == "谱图工具"
        assert window._context_bar.button_for("go_to_mass").text() == "定位质量"
        assert window._context_bar._more_button.text() == "更多"
        assert not hasattr(window._context_bar, "_gesture_hint")
        assert "坐标轴上时仅缩放该轴" in window._context_bar._title.toolTip()
        assert window._file_list._title.text() == "最近数据集"
        # No leftover English in the new chrome.
        assert window._peaks_view._assign_btn.text() == "指认"
        assert window._spectrum_view._title.text() != "Spectrum"
        assert window._images_view._title.text() == "图像"

    def test_english_restores_all_new_shell_chrome(self):
        window = MainWindow()
        window.set_language("zh_CN")
        window.set_language("en")
        assert window._view_bar._view_buttons["images"].text() == "Images"
        assert "platform" not in window._view_bar._view_buttons
        assert window._view_actions["platform"].text() == "System"
        assert window._view_bar._tool_buttons["open"].text() == "Open"
        assert window._view_bar._tool_buttons["auto"].text() == "Analyze"
        assert window._file_list._title.text() == "Recent datasets"
        assert window._peaks_view._assign_btn.text() == "Assign"

    def test_language_switch_retranslates_current_status_message(self):
        window = MainWindow()
        window.statusBar().showMessage("Spectrum calibrated and annotated.")

        window.set_language("zh_CN")
        assert window.statusBar().currentMessage() == "质谱已完成校准与标注。"

        window.set_language("en")
        assert window.statusBar().currentMessage() == (
            "Spectrum calibrated and annotated."
        )

    def test_single_viewer_shell_has_views_and_stack(self):
        window = MainWindow()
        assert set(window._views) == {
            "spectrum", "images", "profiles", "volume", "peaks", "platform", "qc",
        }
        assert window._view_stack.currentWidget() is window._views["spectrum"]
        assert window._map_btn is window._peaks_view.map_button
        assert window._depth_btn is window._peaks_view.depth_button
        assert window._peak3d_btn is window._peaks_view.volume_button

    def test_view_bar_switches_stack(self):
        window = MainWindow()
        window._show_main_view("peaks")
        assert window._view_stack.currentWidget() is window._views["peaks"]
        assert window._view_bar._view_buttons["peaks"].isChecked()

    def test_window_has_single_viewer_shell(self):
        window = MainWindow()

        assert window.findChild(QWidget, "ViewCommandBar") is not None
        assert window.findChild(QStackedWidget, "ViewStack") is not None
        assert window.findChild(QWidget, "FileListPanel") is not None
        # Single command surface: no duplicate icon toolbar.
        assert window.findChild(QWidget, "CommandToolbar") is None

    def test_default_layout_prioritizes_main_view_space(self):
        window = MainWindow()

        assert window._file_list.isHidden()
        assert not window._files_panel_action.isChecked()
        assert window._workbench_splitter.sizes()[-1] == 0
        assert window.dockWidgetArea(window._props_dock) == Qt.RightDockWidgetArea
        assert window._props_dock.allowedAreas() == Qt.RightDockWidgetArea
        assert window._props_dock.minimumWidth() >= 360
        assert window._props_dock.maximumWidth() <= 520

    def test_initial_status_chips_are_semantically_neutral(self):
        window = MainWindow()

        assert window._data_status.property("state") == "neutral"
        assert window._mode_status.property("state") == "neutral"
        assert window._qc_status.property("state") == "warning"

    def test_live_scientific_tables_use_readable_row_treatment(self):
        window = MainWindow()
        tables = [
            window._peaks_view.peak_table,
            window._peaks_view.candidate_table,
            *window._qc_dashboard.findChildren(QTableWidget),
            *window._platform_dashboard.findChildren(QTableWidget),
        ]

        assert tables
        assert all(not table.showGrid() for table in tables)
        assert all(table.alternatingRowColors() for table in tables)
        assert all(table.verticalHeader().defaultSectionSize() >= 30 for table in tables)
        assert all(table.horizontalHeader().minimumHeight() >= 34 for table in tables)

    def test_fit_to_screen_uses_logical_geometry_without_double_dpr_scaling(
        self, monkeypatch
    ):
        class FakeScreen:
            @staticmethod
            def availableGeometry():
                return QRect(40, 20, 1600, 900)

            @staticmethod
            def devicePixelRatio():
                raise AssertionError("logical geometry must not be divided by DPR")

        monkeypatch.setattr(MainWindow, "screen", lambda self: FakeScreen())
        window = MainWindow()

        assert window.width() == 1500
        assert window.height() == 873

    def test_open_file_record_preserves_collapsed_sidebar_preference(self):
        window = MainWindow()
        path = Path("Examples/demo.raw")

        window._remember_open_file(path)

        assert window._file_list.isHidden()
        assert not window._files_panel_action.isChecked()
        assert window._file_list.current_path() == path
        assert window._workbench_splitter.sizes()[-1] == 0

    def test_window_keeps_release_identity_in_help_about_not_ribbon(self):
        window = MainWindow()

        ribbon_copyright = window.findChild(QLabel, "CopyrightLabel")
        about_actions = [
            action.text()
            for action in window._help_menu.actions()
            if action.text()
        ]
        about_text = window._about_text()

        assert ribbon_copyright is None
        assert f"About {APP_NAME}" in about_actions
        assert APP_AUTHOR in about_text
        assert APP_COPYRIGHT in about_text

    def test_shell_does_not_create_a_duplicate_workspace_header(self):
        window = MainWindow()

        # Product identity lives in the window title.  The removed landing-page
        # header must not silently return as a second title above the workbench.
        assert not hasattr(window, "_workspace_title")
        visible_labels = [label.text() for label in window.findChildren(QLabel)]
        assert "Acquisition Workspace" not in visible_labels
        assert APP_NAME not in visible_labels

    def test_window_has_volume_view_with_controls(self):
        window = MainWindow()

        assert "volume" in window._views
        assert window.findChild(type(window._volume_peak_list), "VolumePeakList") is not None

    def test_load_selected_volume_displays_npz_peak_in_3d_viewer(self, tmp_path):
        volume = np.arange(3 * 4 * 5, dtype=np.float32).reshape(3, 4, 5)
        np.savez(
            tmp_path / "peak_ga.npz",
            data=volume,
            peak_index=np.array(1),
            peak_label=np.array("Ga+"),
            peak_mass=np.array(68.925),
            ion_mode=np.array("Positive"),
            source_file=np.array("synthetic.raw"),
            extracted_shape=np.array(volume.shape),
        )
        window = MainWindow()

        class FakeCanvas:
            def __init__(self):
                self.volume = None
                self.name = None
                self.contrast_limits = None

            def clear_layers(self):
                return None

            def add_volume(self, data, *, name, contrast_limits=None, **kwargs):
                self.volume = data
                self.name = name
                self.contrast_limits = contrast_limits
                return SimpleNamespace(name=name)

        fake_canvas = FakeCanvas()
        window._napari_canvas = fake_canvas

        window._load_volume_source(tmp_path)
        window._volume_peak_list.setCurrentRow(0)
        window._volume_downsample_combo.setCurrentText("1x")
        window._load_selected_volume()

        np.testing.assert_array_equal(fake_canvas.volume, np.log1p(volume))
        assert fake_canvas.name == "Ga+"
        assert fake_canvas.contrast_limits[0] <= fake_canvas.contrast_limits[1]
        assert "3D volume loaded: Ga+" in window.properties_panel.text_area.toPlainText()
        assert [record.operation_key for record in window.properties_panel.records] == [
            "volume_source_open",
            "volume_channel_load",
        ]
        record = window.properties_panel.current_record
        assert record is not None
        assert record.title == "3D Volume Channel"
        assert dict(record.parameters)["Peak channel"] == "Ga+"
        assert dict(record.results)["Shape"] == "3 x 4 x 5"
        assert record.evidence_rows[0][1] == "68.925000"

    def test_iso_surface_rendering_passes_iso_kwargs(self, tmp_path):
        volume = np.arange(1, 1 + 3 * 4 * 5, dtype=np.float32).reshape(3, 4, 5)
        np.savez(
            tmp_path / "peak_ga.npz",
            data=volume,
            peak_index=np.array(1),
            peak_label=np.array("Ga+"),
            peak_mass=np.array(68.925),
            ion_mode=np.array("Positive"),
            source_file=np.array("synthetic.raw"),
            extracted_shape=np.array(volume.shape),
        )
        window = MainWindow()

        class FakeCanvas:
            def __init__(self):
                self.kwargs = None

            def clear_layers(self):
                return None

            def add_volume(self, data, *, name, contrast_limits=None, **kwargs):
                self.kwargs = dict(kwargs)
                return SimpleNamespace(name=name)

        fake_canvas = FakeCanvas()
        window._napari_canvas = fake_canvas

        window._load_volume_source(tmp_path)
        window._volume_peak_list.setCurrentRow(0)
        window._volume_downsample_combo.setCurrentText("1x")
        window._volume_render_combo.setCurrentText("Iso-surface")
        window._volume_opacity.setValue(0.5)
        window._load_selected_volume()

        assert fake_canvas.kwargs["rendering"] == "iso"
        assert "iso_threshold" in fake_canvas.kwargs
        assert fake_canvas.kwargs["opacity"] == 0.5

    def test_export_iso_mesh_writes_ply(self, monkeypatch, tmp_path):
        from qtpy.QtWidgets import QFileDialog

        window = MainWindow()
        # Realistic graded blob (intensity decreasing outward) so the default
        # iso threshold lands strictly inside the data range.
        zz, yy, xx = np.mgrid[0:10, 0:10, 0:10]
        vol = np.clip(10.0 - np.sqrt((zz - 5) ** 2 + (yy - 5) ** 2 + (xx - 5) ** 2), 0, None)
        window._current_volume_data = vol
        out = tmp_path / "iso.ply"
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), "PLY mesh (*.ply)")
        )
        window._on_export_iso_mesh()
        assert out.exists()
        assert out.read_text(encoding="utf-8").startswith("ply")
        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "volume_mesh_export"
        assert dict(record.results)["Format"] == "PLY"
        assert dict(record.results)["Vertices"] > 0

    def test_export_iso_mesh_requires_volume(self):
        window = MainWindow()
        window._current_volume_data = None
        window._on_export_iso_mesh()
        assert window._status_bar.currentMessage() == window._tr("Load a 3D volume first.")
        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "volume_mesh_export"
        assert record.status == "warning"

    def test_plot_selected_volume_depth_profile_uses_log_y_axis(self, tmp_path):
        volume = np.arange(1, 1 + 3 * 4 * 5, dtype=np.float32).reshape(3, 4, 5)
        np.savez(
            tmp_path / "peak_ga.npz",
            data=volume,
            peak_index=np.array(1),
            peak_label=np.array("Ga+"),
            peak_mass=np.array(68.925),
            ion_mode=np.array("Positive"),
            source_file=np.array("synthetic.raw"),
            extracted_shape=np.array(volume.shape),
        )
        window = MainWindow()

        window._load_volume_source(tmp_path)
        window._volume_peak_list.setCurrentRow(0)
        window._plot_selected_volume_depth_profile()

        assert window._view_stack.currentWidget() is window._views["profiles"]
        assert window._depth_panel.ax.get_yscale() == "log"
        assert window._depth_panel.log_scale
        assert window.spectrum_panel.ax.get_yscale() == "linear"
        assert window._depth_panel.ax.get_title().startswith("Depth profile: Ga+")
        assert "Depth profile plotted: Ga+" in window.properties_panel.text_area.toPlainText()
        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "volume_depth_profile"
        assert dict(record.parameters)["Peak channel"] == "Ga+"
        assert dict(record.results)["Slices"] == 3
        assert record.evidence_columns == ("Slice", "Intensity")

    def test_compare_volume_overlay_adds_a_and_b_layers(self, tmp_path):
        source_a = tmp_path / "a"
        source_b = tmp_path / "b"
        source_a.mkdir()
        source_b.mkdir()
        volume_a = np.full((3, 4, 5), 2.0, dtype=np.float32)
        volume_b = np.full((3, 4, 5), 5.0, dtype=np.float32)
        for folder, volume in ((source_a, volume_a), (source_b, volume_b)):
            np.savez(
                folder / "peak_ga.npz",
                data=volume,
                peak_index=np.array(1),
                peak_label=np.array("Ga+"),
                peak_mass=np.array(68.925),
                ion_mode=np.array("Positive"),
                source_file=np.array("synthetic.raw"),
                extracted_shape=np.array(volume.shape),
            )
        window = MainWindow()

        class FakeCanvas:
            def __init__(self):
                self.layers = []

            def clear_layers(self):
                self.layers.clear()

            def add_volume(self, data, *, name, **kwargs):
                self.layers.append((name, data))
                return SimpleNamespace(name=name)

        fake_canvas = FakeCanvas()
        window._napari_canvas = fake_canvas

        window._load_volume_source(source_a)
        window._load_volume_compare_source(source_b)
        window._volume_peak_list.setCurrentRow(0)
        window._volume_compare_peak_combo.setCurrentIndex(0)
        window._load_compare_volume_overlay()

        assert [name for name, _data in fake_canvas.layers] == ["A: Ga+", "B: Ga+"]
        np.testing.assert_array_equal(fake_canvas.layers[0][1], np.log1p(volume_a))
        np.testing.assert_array_equal(fake_canvas.layers[1][1], np.log1p(volume_b))
        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "volume_compare_overlay"
        assert dict(record.parameters)["A channel"] == "Ga+"
        assert dict(record.parameters)["B channel"] == "Ga+"
        assert record.evidence_rows[0][0] == "A"
        assert record.evidence_rows[1][0] == "B"

    def test_dataset_status_chips_update_after_load(self, sample_raw_small, monkeypatch):
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader

        window = MainWindow()
        monkeypatch.setattr(window.controller, "run_annotation", lambda *_args, **_kwargs: None)
        dataset = PhiRawReader().read(sample_raw_small, n_mass_bins=100)
        window._on_dataset_loaded(dataset)

        assert window._mode_status.text() == "SPECTRUM"
        assert window._qc_status.text() == "QC PENDING"
        assert window._data_status.text() == "POSITIVE"

    def test_depth_profile_metadata_only_load_does_not_require_full_cube(self):
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        window = MainWindow()
        metadata = DatasetMetadata(
            source_path=r"Examples\008_TOF_Pos_Sample_led-Sapphire.raw",
            instrument="nanoTOF3+",
            polarity="Positive",
            pixel_size_um=1.0,
            image_shape=(256, 256),
            mass_range_amu=(0.0, 400.0),
            n_cycles=410,
            is_depth_profile=True,
            raw_metadata={},
        )
        dataset = SpectrumDataset(metadata=metadata)

        window._on_metadata_loaded(
            dataset,
            (
                "Full depth profile cube would exceed the in-memory reader limit; "
                "use the streaming depth profile analysis pipeline instead."
            ),
        )

        assert window._mode_status.text() == "DEPTH PROFILE"
        assert window._qc_status.text() == "QC PENDING"
        assert window._napari_canvas is None
        assert window._controller._annotation_worker is None
        text = window.properties_panel.text_area.toPlainText()
        assert "streaming depth-profile pipeline" in text
        assert "Full depth profile cube" not in text
        assert "in-memory reader limit" not in text

    def test_metadata_only_load_survives_viewer_clear_failure(self):
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        window = MainWindow()

        class FailingCanvas:
            def clear_layers(self):
                raise RuntimeError("Using glBindFramebuffer with no OpenGL context.")

        window._napari_canvas = FailingCanvas()
        metadata = DatasetMetadata(
            source_path=r"Examples\008_TOF_Pos_Sample_led-Sapphire.raw",
            instrument="nanoTOF3+",
            polarity="Positive",
            pixel_size_um=1.0,
            image_shape=(256, 256),
            mass_range_amu=(0.0, 400.0),
            n_cycles=410,
            is_depth_profile=True,
            raw_metadata={},
        )

        window._on_metadata_loaded(dataset=SpectrumDataset(metadata=metadata), message="metadata only")

        text = window.properties_panel.text_area.toPlainText()
        assert "metadata only" in text
        assert "Viewer clear failed" in text
        assert window._controller._annotation_worker is None

    def test_new_metadata_only_dataset_clears_previous_peak_state(self):
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        window = MainWindow()
        window._annotated_peaks = [{"mass": 69.0, "ion_label": "old"}]
        window._peak_list = object()
        window._spec_mass_axis = np.array([69.0])
        window._spec_intensity = np.array([10.0])
        window._ion_volume_cache = (69.0, object())
        metadata = DatasetMetadata(
            source_path="new-depth.raw",
            instrument="nanoTOF3+",
            polarity="Negative",
            pixel_size_um=1.0,
            image_shape=(16, 16),
            mass_range_amu=(0.0, 200.0),
            n_cycles=3,
            is_depth_profile=True,
            raw_metadata={},
        )

        window._on_metadata_loaded(SpectrumDataset(metadata=metadata), "metadata only")

        assert window._annotated_peaks == []
        assert window._peak_list is None
        assert window._spec_mass_axis is None
        assert window._spec_intensity is None
        assert window._ion_volume_cache is None

    def test_streamed_summary_is_annotated_without_second_raw_read(self, monkeypatch):
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        window = MainWindow()
        metadata = DatasetMetadata(
            source_path="depth.raw",
            instrument="nanoTOF3+",
            polarity="Positive",
            pixel_size_um=1.0,
            image_shape=(16, 16),
            mass_range_amu=(0.0, 200.0),
            n_cycles=3,
            is_depth_profile=True,
            raw_metadata={},
        )
        window._controller._dataset = SpectrumDataset(metadata=metadata)
        summary = SimpleNamespace(
            mass_axis=np.array([1.0, 2.0, 3.0]),
            intensity=np.array([0, 8, 1]),
            metadata=metadata,
            n_events=9,
        )
        captured = {}
        monkeypatch.setattr(
            window._controller,
            "run_annotation_summary",
            lambda value, **kwargs: captured.update(summary=value, kwargs=kwargs),
        )

        window._on_total_spectrum_ready(summary.mass_axis, summary.intensity)
        window._on_total_spectrum_summary_ready(summary)

        np.testing.assert_array_equal(window._spec_mass_axis, summary.mass_axis)
        np.testing.assert_array_equal(window._spec_intensity, summary.intensity)
        assert captured["summary"] is summary
        assert captured["kwargs"]["polarity"] == "Positive"

    def test_analysis_result_switches_to_visible_images_view(self):
        window = MainWindow()

        class FakeCanvas:
            def __init__(self):
                self.images = []

            def add_image(self, image, **kwargs):
                self.images.append((image, kwargs))

        class PCAResult:
            scores = np.ones((1, 2, 2, 1), dtype=float)
            explained_variance_ratio = np.array([1.0])

            def get_score_image(self, _index):
                return self.scores[0, :, :, 0]

        fake_canvas = FakeCanvas()
        window._napari_canvas = fake_canvas

        window._on_analysis_complete("PCA", PCAResult())

        assert window._view_stack.currentWidget() is window._views["images"]
        assert len(fake_canvas.images) == 1

    def test_estimated_depth_warning_is_visible_in_run_inspector(self, monkeypatch):
        from dataclasses import replace

        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
        from tof_sims_studio.pipeline.depth_profile import DepthWindowCurves
        from tof_sims_studio.workers.depth_worker import DepthProfileWorker

        window = MainWindow()
        metadata = DatasetMetadata.from_phi_raw({"Acquire Type": "Phased Profile"})
        metadata.source_path = "estimated-depth.raw"
        window.controller._dataset = SpectrumDataset(metadata=metadata)
        peak = {"mass": 51.0, "lo_mass": 50.75, "hi_mass": 51.25}
        monkeypatch.setattr(window, "_selected_peak", lambda: peak)
        # Exercise the real request wiring and Qt signals without file I/O.
        monkeypatch.setattr(DepthProfileWorker, "start", lambda self: None)
        summary = DepthWindowCurves(
            labels=("selected",),
            counts_by_cycle={"selected": np.array([2, 4])},
            tic_by_cycle=np.array([2, 4]),
            sputter_interval_s=0.0,
            segmentation={"status": "estimated"},
            warnings=["Cycle segmentation is estimated, not measured."],
        )

        window._generate_depth_for_selected()
        stale_worker = window._depth_worker
        window._generate_depth_for_selected()
        current_worker = window._depth_worker
        assert isinstance(current_worker, DepthProfileWorker)
        assert current_worker is not stale_worker
        stale_worker.result_ready.emit(replace(summary, warnings=["Stale depth warning."]))
        assert "Stale depth warning" not in window.properties_panel.text_area.toPlainText()
        assert window._depth_summary_cache is None

        current_worker.result_ready.emit(summary)

        assert "estimated, not measured" in (
            window.properties_panel.text_area.toPlainText()
        )
        assert window._depth_summary_cache is summary

    def test_close_is_rejected_while_aux_worker_is_still_running(self):
        window = MainWindow()

        class NonCooperativeWorker:
            running = True

            def isRunning(self):
                return self.running

            def requestInterruption(self):
                return None

            def quit(self):
                return None

            def wait(self, _timeout):
                return False

        worker = NonCooperativeWorker()
        window._depth_worker = worker

        assert window.close() is False
        assert "Background analysis" in window._status_bar.currentMessage()

        worker.running = False

    def test_dataset_reset_retires_old_aux_worker_without_blocking_new_actions(self):
        window = MainWindow()

        class OldWorker:
            def isRunning(self):
                return True

            def requestInterruption(self):
                return None

            def quit(self):
                return None

        worker = OldWorker()
        window._depth_worker = worker

        window._reset_dataset_analysis_state()

        assert window._depth_worker is None
        assert worker in window._retired_window_workers
        window._retired_window_workers.clear()

    def test_auto_analysis_lives_in_analyze_menu_not_file_menu(self):
        window = MainWindow()
        file_actions = [
            action.text()
            for action in window._file_menu.actions()
            if action.text()
        ]
        analyze_actions = [
            action.text()
            for action in window._analysis_menu.actions()
            if action.text()
        ]

        assert "Build Full Report..." not in file_actions
        assert "Build Reports for Folder..." not in file_actions
        assert "Build Full Report..." in analyze_actions
        assert "Build Reports for Folder..." in analyze_actions

    def test_tools_menu_contains_system_and_plugins_action(self):
        window = MainWindow()
        actions = [
            action.text()
            for action in window._tools_menu.actions()
            if action.text()
        ]
        assert "System & Plugins" in actions
        assert "Plugin Health..." not in actions

    def test_plugin_health_report_publishes_auditable_result(self):
        window = MainWindow()
        report = [
            {
                "plugin_id": "format.pyimzml",
                "package_name": "pyimzML",
                "available": True,
                "version": "1.2.3",
                "adapter": "PyImzMLAdapter",
                "capabilities": ["read"],
                "message": "ok",
            },
            {
                "plugin_id": "analysis.matchms",
                "package_name": "matchms",
                "available": False,
                "version": "",
                "adapter": "MatchMSAdapter",
                "capabilities": ["similarity"],
                "message": "not installed",
            },
        ]

        window._show_plugin_health_report(report)

        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "plugin_health_check"
        assert record.status == "info"
        assert dict(record.results)["Available plugins"] == 1
        assert dict(record.results)["Missing plugins"] == 1
        assert record.evidence_columns == (
            "Plugin",
            "Package",
            "Available",
            "Version",
            "Adapter",
            "Capabilities",
            "Message",
        )
        assert record.evidence_rows[0][0] == "format.pyimzml"
        assert record.evidence_rows[1][2] == "no"

    def test_menus_separate_peak_identification_from_plot_navigation(self):
        window = MainWindow()
        analyze_actions = [
            action.text()
            for action in window._analysis_menu.actions()
            if action.text()
        ]
        spectrum_actions = [
            action.text()
            for action in window._spectrum_menu.actions()
            if action.text()
        ]

        assert "Peak identification" in analyze_actions
        assert spectrum_actions == [
            "Peak Search",
            "Compound ID...",
            "Isotopes...",
            "Mass Calibration...",
        ]
        assert [action.text() for action in window._plot_menu.actions()] == [
            "Reset View",
            "Fit Visible Y",
            "Log Y",
            "Go to m/z...",
            "Spawn Sub-Spectrum",
        ]
        assert "Mass Calculator..." in [
            action.text() for action in window._tools_menu.actions()
        ]

    def test_mass_calculator_reports_exact_mass(self, monkeypatch):
        from qtpy.QtWidgets import QInputDialog, QMessageBox
        from tof_sims_studio.core.annotation.formula import formula_mass

        window = MainWindow()
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("C2H5O", True))
        captured = {}
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda *a, **k: captured.update(text=a[2] if len(a) > 2 else k.get("text", "")),
        )
        window._on_mass_calculator()
        assert f"{formula_mass('C2H5O'):.4f}" in captured["text"]
        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "mass_calculator"
        assert dict(record.results)["Exact mass"] == formula_mass("C2H5O")

    def test_isotopes_tool_overlays_pattern_on_spectrum(self, monkeypatch):
        from qtpy.QtWidgets import QInputDialog

        window = MainWindow()
        axis = np.linspace(2.0, 150.0, 100)
        window._spec_mass_axis = axis
        window._spec_intensity = np.ones(100)
        window.spectrum_panel.plot_spectrum(axis, window._spec_intensity)
        before = len(window.spectrum_panel.ax.get_lines())
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Ga", True))
        window._on_isotopes_tool()
        assert len(window.spectrum_panel.ax.get_lines()) > before
        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "isotope_overlay"
        assert dict(record.parameters)["Formula"] == "Ga"
        assert dict(record.results)["Markers"] == len(record.evidence_rows)

    def test_run_busy_returns_result_and_restores_cursor(self):
        from qtpy.QtWidgets import QApplication

        window = MainWindow()
        out = window._run_busy(
            "working", lambda: 42, error_title="X", fail_message="failed"
        )
        assert out == 42
        assert QApplication.overrideCursor() is None

    def test_run_busy_handles_error_and_restores_cursor(self, monkeypatch):
        from qtpy.QtWidgets import QApplication, QMessageBox

        window = MainWindow()
        monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)

        def boom():
            raise RuntimeError("nope")

        out = window._run_busy(
            "working", boom, error_title="X", fail_message="op failed"
        )
        assert out is None
        assert QApplication.overrideCursor() is None
        assert window._status_bar.currentMessage() == window._tr("op failed")

    def test_panels_menu_has_visibility_toggles(self):
        window = MainWindow()
        labels = [a.text() for a in window._panels_menu.actions()]
        assert labels == ["Workspace Sidebar", "Results & Activity"]

    def test_panel_toggles_control_visibility(self):
        window = MainWindow()
        window._files_panel_action.setChecked(False)
        assert window._file_list.isHidden()
        window._files_panel_action.setChecked(True)
        assert not window._file_list.isHidden()

    def test_key_menu_actions_have_shortcuts(self):
        window = MainWindow()
        shortcuts = {}

        def collect(menu):
            for action in menu.actions():
                if action.text() and not action.shortcut().isEmpty():
                    shortcuts[action.text()] = action.shortcut().toString()
                submenu = action.menu()
                if submenu is not None:
                    collect(submenu)

        for menu in (
            window._file_menu,
            window._analysis_menu,
            window._tools_menu,
            window._view_menu,
        ):
            collect(menu)

        assert shortcuts.get("Open...") == "Ctrl+O"
        assert shortcuts.get("Peak Search") == "Ctrl+F"
        assert shortcuts.get("Compound ID...") == "Ctrl+I"
        assert shortcuts.get("Depth Curve for Selected Peak") == "Ctrl+D"
        assert shortcuts.get("Build Full Report...") == "Ctrl+R"

    def test_menu_actions_have_status_tips(self):
        window = MainWindow()
        open_action = next(
            a for a in window._file_menu.actions() if a.text() == "Open..."
        )
        assert open_action.statusTip() != ""

    def test_compound_id_distinguishes_missing_library_from_no_match(self, monkeypatch):
        from qtpy.QtWidgets import QMessageBox
        from tof_sims_studio.core.annotation import tofdr_reference

        window = MainWindow()
        window._spec_mass_axis = np.array([1.0, 2.0])
        window._spec_intensity = np.array([2.0, 1.0])
        monkeypatch.setattr(
            tofdr_reference,
            "reference_library_summary",
            lambda: {"available": False, "status": "missing"},
        )
        shown = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda _parent, title, message: shown.append((title, message)),
        )

        window._on_compound_id()

        assert shown
        assert "reference library is unavailable" in shown[0][1]
        assert "No reference matches" not in shown[0][1]
        record = window.properties_panel.current_record
        assert record is not None
        assert record.operation_key == "compound_id"
        assert record.status == "warning"
        assert record.issues[0].code == "reference_library_unavailable"

    def test_tools_menu_contains_batch_peak_integration(self):
        window = MainWindow()
        actions = [a.text() for a in window._tools_menu.actions() if a.text()]
        assert "Batch Peak Integration..." in actions

    def test_tools_menu_contains_cross_sample_comparison(self):
        window = MainWindow()
        actions = [a.text() for a in window._tools_menu.actions() if a.text()]
        assert "Cross-Sample Comparison..." in actions

    def test_cross_sample_comparison_requires_two_files(self, monkeypatch):
        from qtpy.QtWidgets import QFileDialog

        window = MainWindow()
        monkeypatch.setattr(
            QFileDialog, "getOpenFileNames", lambda *a, **k: (["one.raw"], "")
        )
        window._on_cross_sample_comparison()
        assert window._status_bar.currentMessage() == window._tr(
            "Select at least two files to compare."
        )

    def test_annotated_peak_windows_from_peak_list(self):
        window = MainWindow()
        window._annotated_peaks = [{"mass": 68.9256, "ion_label": "Ga+"}]
        windows = window._annotated_peak_windows(0.25)
        assert len(windows) == 1
        assert windows[0].label == "Ga+"
        assert abs(windows[0].low - 68.6756) < 1e-3
        assert abs(windows[0].high - 69.1756) < 1e-3

    def test_batch_integration_requires_annotated_peaks(self):
        window = MainWindow()
        window._annotated_peaks = []
        window._on_batch_peak_integration()
        assert window._status_bar.currentMessage() == window._tr(
            "Annotate a spectrum first (Analyze or Peak Search)."
        )

    def test_peak_choice_items_sorted_by_mass(self):
        window = MainWindow()
        window._annotated_peaks = [
            {"mass": 69.0, "ion_label": "Ga+"},
            {"mass": 27.0, "formula": "Al"},
        ]
        items = window._peak_choice_items()
        assert items[0][1] == 27.0 and "Al" in items[0][0]
        assert items[1][1] == 69.0 and "Ga+" in items[1][0]

    def test_prompt_form_peak_field_returns_selected_mass(self, monkeypatch):
        from qtpy.QtWidgets import QDialog

        window = MainWindow()
        window._annotated_peaks = [
            {"mass": 27.0, "formula": "Al"},
            {"mass": 69.0, "ion_label": "Ga+"},
        ]
        monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Accepted)
        out = window._prompt_form("T", [("m", "Peak", "peak", 0.0, None)])
        assert out["m"] == 27.0  # combo sorted by mass, default selection is lowest

    def test_prompt_form_peak_field_falls_back_without_peaks(self, monkeypatch):
        from qtpy.QtWidgets import QDialog

        window = MainWindow()
        window._annotated_peaks = []
        monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Accepted)
        out = window._prompt_form("T", [("m", "Peak", "peak", 12.5, None)])
        assert out["m"] == 12.5  # numeric-entry fallback default

    def test_image_menu_contains_viewer_operations(self):
        window = MainWindow()
        actions = [a.text() for a in window._image_menu.actions() if a.text()]
        assert "RGB Overlay..." in actions
        assert "Image Math..." in actions
        assert "Topographic Strip..." in actions
        assert "Linescan..." in actions

    def test_image_operations_require_a_dataset_first(self):
        window = MainWindow()
        window._on_rgb_overlay()
        assert window._status_bar.currentMessage() == window._tr("Load a dataset first.")

    def test_compound_id_handler_forwards_matches(self, monkeypatch):
        from types import SimpleNamespace

        from tof_sims_studio.core.annotation import tofdr_reference, tools

        window = MainWindow()
        window._spec_mass_axis = np.linspace(2.0, 150.0, 50)
        window._spec_intensity = np.zeros(50)
        window._spec_polarity = "Positive"
        # The reference-library state is machine-dependent (the vendor database
        # lives outside the repository), and the unavailable branch pops a modal
        # QMessageBox that nothing dismisses under pytest. Pin both sides of the
        # handler so this test verifies forwarding, not the local installation.
        monkeypatch.setattr(
            tofdr_reference,
            "reference_library_summary",
            lambda: {"available": True, "status": "ok"},
        )
        match = SimpleNamespace(
            identifier="C3H6O", score=0.5, matched_peak_count=1, comment=""
        )
        monkeypatch.setattr(
            tools, "compound_id_matches", lambda *args, **kwargs: (match,)
        )
        captured = {}
        monkeypatch.setattr(
            window, "_show_compound_id_results", lambda matches: captured.update(m=matches)
        )
        window._on_compound_id()
        assert captured["m"] == (match,)

    def test_language_menu_switches_core_chrome(self):
        window = MainWindow()

        window.set_language("zh_CN")

        assert window.language == "zh_CN"
        assert window._file_menu.title() == "文件"
        assert window._analysis_menu.title() == "分析"
        assert window._view_menu.title() == "视图"
        assert window._language_menu.title() == "语言"
        assert not hasattr(window, "_workspace_title")
        assert window._view_bar._tool_buttons["open"].text() == "打开"
        assert window._view_bar._tool_buttons["auto"].text() == "分析"
        assert "platform" not in window._view_bar._view_buttons
        assert window._view_actions["platform"].text() == "系统"
        assert window.project_explorer._open_btn.text() == "打开所选项"
        assert window._props_dock.windowTitle() == "结果与活动"
        assert [a.text() for a in window._panels_menu.actions()] == [
            "工作区侧栏",
            "结果与活动",
        ]
        assert "�" not in window._file_menu.title()

        window.set_language("en")

        assert window._file_menu.title() == "File"
        assert window._analysis_menu.title() == "Analyze"
        assert window._view_bar._tool_buttons["open"].text() == "Open"
        assert window._view_bar._tool_buttons["auto"].text() == "Analyze"
        assert window._view_actions["platform"].text() == "System"
        assert window.project_explorer._open_btn.text() == "Open selected"
        assert window._props_dock.windowTitle() == "Results & Activity"

    def test_worker_progress_messages_translate_to_chinese(self):
        window = MainWindow(language="zh_CN")

        window._on_progress(25, 100, "Reading... 25%")

        assert window._status_bar.currentMessage() == "正在读取... 25%"

    def test_run_auto_analysis_logs_report_path(self, monkeypatch, tmp_path, qapp):
        import tof_sims_studio.pipeline

        window = MainWindow()
        report_root = tmp_path / "analysis"
        report_root.mkdir()

        def fake_run_auto_analysis(raw_path, *, output_root, should_cancel=None):
            assert raw_path.name == "sample.raw"
            assert output_root == tmp_path
            # The worker must thread its cooperative cancel hook through.
            assert callable(should_cancel)
            return SimpleNamespace(
                package=SimpleNamespace(root=report_root, report="report.html"),
                status=SimpleNamespace(value="completed"),
            )

        monkeypatch.setattr(
            tof_sims_studio.pipeline,
            "run_auto_analysis",
            fake_run_auto_analysis,
        )

        window._run_auto_analysis(tmp_path / "sample.raw", tmp_path)
        assert window._auto_analysis_worker is not None
        assert window._auto_analysis_worker.wait(5000)
        qapp.processEvents()

        text = window.properties_panel.text_area.toPlainText()
        assert "Auto analysis completed" in text
        assert "report.html" in text

    def test_run_batch_auto_analysis_logs_report_path(self, monkeypatch, tmp_path, qapp):
        import tof_sims_studio.pipeline

        window = MainWindow()
        report_path = tmp_path / "batch" / "batch_report.html"

        def fake_run_batch_auto_analysis(inputs, *, output_root, should_cancel=None):
            assert inputs == [tmp_path / "inputs"]
            assert output_root == tmp_path
            # The worker must thread its cooperative cancel hook through.
            assert callable(should_cancel)
            return SimpleNamespace(
                status="completed",
                report_path=report_path,
            )

        monkeypatch.setattr(
            tof_sims_studio.pipeline,
            "run_batch_auto_analysis",
            fake_run_batch_auto_analysis,
        )

        window._run_batch_auto_analysis(tmp_path / "inputs", tmp_path)
        assert window._auto_analysis_worker is not None
        assert window._auto_analysis_worker.wait(5000)
        qapp.processEvents()

        text = window.properties_panel.text_area.toPlainText()
        assert "Batch auto analysis completed" in text
        assert "batch_report.html" in text

    def test_export_image_uses_canvas_screenshot(self, monkeypatch, tmp_path, qapp):
        window = MainWindow()
        export_path = tmp_path / "tic.png"

        class FakeCanvas:
            viewer = SimpleNamespace(dims=SimpleNamespace(ndisplay=2))

            def screenshot(self, path):
                assert path == str(export_path)
                export_path.write_bytes(b"png")

        window._napari_canvas = FakeCanvas()
        window._show_main_view("images")
        assert window._view_stack.currentWidget() is window._views["images"]
        monkeypatch.setattr(
            QFileDialog,
            "getSaveFileName",
            lambda *args, **kwargs: (str(export_path), "PNG (*.png)"),
        )

        window._export_image()

        assert export_path.read_bytes() == b"png"
        assert "Exported image" in window.properties_panel.text_area.toPlainText()


class TestRecentFilesRecording:
    """Recent-file bookkeeping.

    Every test here binds ``window._settings`` to a throwaway INI first: the
    production default is ``QSettings(APP_NAME, APP_NAME)``, i.e. the real
    user profile, and a test that flips ``_persist_session_state`` on would
    otherwise rewrite the operator's own Recent Files list.
    """

    @staticmethod
    def _isolated(window, tmp_path):
        from qtpy.QtCore import QSettings

        window._settings = QSettings(
            str(tmp_path / "session.ini"), QSettings.IniFormat
        )
        window._persist_session_state = True
        return window

    @staticmethod
    def _succeed(window, path):
        """Drive the success signal the real load path emits."""
        from tof_sims_studio.core.data_model import DatasetMetadata

        window._start_loading_file(path)
        meta = DatasetMetadata(
            source_path=str(path), instrument="t", polarity="Positive",
            pixel_size_um=1.0, image_shape=(2, 2), mass_range_amu=(1.0, 10.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        window._record_recent_file(str(window._active_path or ""))
        return meta

    def test_a_successful_open_records_the_file_immediately(self, tmp_path, monkeypatch):
        # The list used to be written only by _save_session_state, so a file
        # opened mid-session stayed invisible in Recent Files until shutdown.
        window = self._isolated(MainWindow(), tmp_path)
        monkeypatch.setattr(window._controller, "load_file", lambda *_a, **_k: None)

        raw = tmp_path / "sample.raw"
        raw.write_bytes(b"")
        self._succeed(window, raw)

        recent = window._settings.value("recent_files", []) or []
        assert recent[0] == str(raw)

    def test_a_failed_open_is_not_recorded(self, tmp_path, monkeypatch):
        # Starting a load must not enrol the file; an unopenable path would
        # otherwise sit in Recent Files forever.
        window = self._isolated(MainWindow(), tmp_path)
        monkeypatch.setattr(window._controller, "load_file", lambda *_a, **_k: None)

        raw = tmp_path / "broken.raw"
        raw.write_bytes(b"")
        window._start_loading_file(raw)

        assert (window._settings.value("recent_files", []) or []) == []

    def test_recent_list_is_deduplicated_and_capped(self, tmp_path, monkeypatch):
        window = self._isolated(MainWindow(), tmp_path)
        monkeypatch.setattr(window._controller, "load_file", lambda *_a, **_k: None)

        paths = []
        for index in range(10):
            raw = tmp_path / f"s{index}.raw"
            raw.write_bytes(b"")
            paths.append(raw)
            self._succeed(window, raw)
        self._succeed(window, paths[0])

        recent = window._settings.value("recent_files", []) or []
        assert len(recent) == 8
        assert recent[0] == str(paths[0])
        assert len(set(recent)) == len(recent)

    def test_recording_is_inert_when_session_state_is_not_persisted(
        self, tmp_path, monkeypatch
    ):
        from qtpy.QtCore import QSettings

        window = MainWindow()
        window._settings = QSettings(
            str(tmp_path / "session.ini"), QSettings.IniFormat
        )
        window._persist_session_state = False
        monkeypatch.setattr(window._controller, "load_file", lambda *_a, **_k: None)

        raw = tmp_path / "sample.raw"
        raw.write_bytes(b"")
        window._start_loading_file(raw)
        window._record_recent_file(str(raw))

        assert (window._settings.value("recent_files", []) or []) == []


class TestSessionStateIsolation:
    def test_state_root_override_also_redirects_qsettings(self, tmp_path):
        # The override used to redirect only the workspace directory, so a test
        # or scripted capture still rewrote the operator's real profile.
        window = MainWindow(state_root=tmp_path)
        window._settings.setValue("recent_files", ["/isolated.raw"])
        window._settings.sync()

        assert (tmp_path / "session.ini").exists()
        assert window._persist_session_state is True

        from qtpy.QtCore import QSettings

        from tof_sims_studio import APP_NAME

        profile = QSettings(APP_NAME, APP_NAME)
        assert "/isolated.raw" not in (profile.value("recent_files", []) or [])

    def test_no_override_still_uses_the_real_profile(self, monkeypatch):
        from tof_sims_studio import APP_NAME
        from tof_sims_studio.ui import session_state_handlers

        settings_class = session_state_handlers.QSettings
        calls = []

        class SettingsSpy(settings_class):
            def __init__(self, *args, **kwargs):
                calls.append(args)
                super().__init__(*args, **kwargs)

        monkeypatch.delenv("TOF_SIMS_STUDIO_STATE_DIR", raising=False)
        monkeypatch.setattr(session_state_handlers, "QSettings", SettingsSpy)
        window = MainWindow()
        assert calls == [(APP_NAME, APP_NAME)]
        assert window._state_root_override is None
        assert window._persist_session_state is False


class TestCrossSectionWorkerLifecycle:
    """A streaming XZ job must not outlive its dataset or its window."""

    @staticmethod
    def _fake_worker(running=True):
        class _W:
            def __init__(self):
                self.interrupted = False
                self.quit_called = False

            def isRunning(self):
                return running

            def requestInterruption(self):
                self.interrupted = True

            def quit(self):
                self.quit_called = True

            def wait(self, _ms=0):
                return True

            def deleteLater(self):
                pass

        return _W()

    def test_close_waits_for_the_cross_section_worker(self):
        # It was absent from _stop_window_workers, so closeEvent accepted while
        # the QThread was still streaming a RAW.
        window = MainWindow()
        worker = self._fake_worker(running=True)
        window._cross_section_worker = worker

        assert window._stop_window_workers(timeout_ms=0) is False
        assert worker.interrupted is True

    def test_switching_dataset_retires_the_cross_section_worker(self):
        window = MainWindow()
        worker = self._fake_worker(running=True)
        window._cross_section_worker = worker

        window._reset_dataset_analysis_state()

        assert window._cross_section_worker is None
        assert worker.interrupted is True

    def test_a_stale_cross_section_result_is_ignored(self, monkeypatch):
        # The handler was connected raw, so a result emitted by a worker that
        # belongs to the previous dataset was rendered into the current one.
        window = MainWindow()
        window._cross_section_worker = self._fake_worker(running=False)
        rendered: list[object] = []
        monkeypatch.setattr(
            window, "_ensure_napari_canvas", lambda: rendered.append("canvas")
        )
        monkeypatch.setattr(window, "sender", lambda: object())

        window._on_cross_section_result(SimpleNamespace())

        assert rendered == []
