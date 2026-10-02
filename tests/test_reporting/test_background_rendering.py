"""Worker report rendering must preserve the application's live Qt figures."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap


def _run_probe(tmp_path, script):
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script), str(tmp_path)],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "NUMBA_DISABLE_JIT": "1"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qthread_reports_leave_interactive_backend_and_canvas_alive(tmp_path):
    _run_probe(tmp_path, """
        from pathlib import Path
        import sys
        import traceback
        import matplotlib
        matplotlib.use("QtAgg")
        import matplotlib.pyplot as plt
        import numpy as np
        from qtpy.QtCore import QThread
        from qtpy.QtWidgets import QApplication
        from tof_sims_studio.pipeline import figures
        from tof_sims_studio.reporting.static_exports import export_static_report_pdf
        from tof_sims_studio.reporting.volume_render import render_napari_volume_artifacts

        root = Path(sys.argv[1])
        app = QApplication.instance() or QApplication([])
        live = plt.figure()
        live.add_subplot().plot([1, 2], [3, 4])
        live.canvas.draw()
        canvas = live.canvas
        backend = matplotlib.get_backend()
        styles = dict(matplotlib.rcParams)
        widgets = set(QApplication.allWidgets())
        failures = []

        class ReportWorker(QThread):
            def run(self):
                try:
                    figures.write_image_figure(np.arange(16).reshape(4, 4), root / "tic.png", title="TIC")
                    figures.write_spectrum_figure([1, 2], [3, 4], root / "spectrum.png", title="Spectrum")
                    figures.write_line_figure([1, 2], [3, 4], root / "line.png", title="Depth", xlabel="Cycle", ylabel="Counts")
                    figures.write_volume_figure(np.arange(32).reshape(2, 4, 4), root / "volume.png", title="Volume")
                    export_static_report_pdf(root / "report.pdf", title="Worker report", manifest={"source": "synthetic"}, artifacts={"tic": "tic.png", "total_spectrum": "spectrum.png"}, warnings=[], package_root=root)
                    assert render_napari_volume_artifacts(root / "unused.raw", root / "optional", peaks=[]) == []
                except BaseException:
                    failures.append(traceback.format_exc())

        worker = ReportWorker()
        worker.start()
        assert worker.wait(30000), "Report worker blocked waiting for the GUI thread"
        assert not failures, failures
        assert matplotlib.get_backend() == backend
        assert dict(matplotlib.rcParams) == styles
        assert plt.fignum_exists(live.number)
        assert live.canvas is canvas and canvas.thread() == app.thread()
        assert set(QApplication.allWidgets()) == widgets
        canvas.draw()
        assert (root / "report.pdf").read_bytes().startswith(b"%PDF")
        assert not (root / "optional").exists()
        plt.close(live)
    """)


def test_worker_without_application_skips_optional_gui_rendering(tmp_path):
    _run_probe(tmp_path, """
        from pathlib import Path
        import sys
        from concurrent.futures import ThreadPoolExecutor
        from qtpy.QtWidgets import QApplication
        from tof_sims_studio.reporting.volume_render import render_napari_volume_artifacts

        root = Path(sys.argv[1])
        assert QApplication.instance() is None
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(render_napari_volume_artifacts, root / "unused.raw", root / "optional", peaks=[]).result(timeout=10)
        assert result == []
        assert QApplication.instance() is None
        assert not (root / "optional").exists()
    """)
