"""RAW header information viewer dialog.

Presents PHI nanoTOF RAW header parameters in organized tables by category:
analysis beam, sputter/etch beam, mass calibration, acquisition, detector,
raster/imaging, charge compensation, and stage.
"""
from __future__ import annotations

from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate


# (category label, [header key, display name] pairs)
# Only the scientifically important fields; the full 367-field dump is available
# via the "All Fields" tab.
_HEADER_CATEGORIES: list[tuple[str, list[tuple[str, str]]]] = [
    ("分析离子束 (Analysis Beam)", [
        ("AcqPrimSpecies", "初级离子种类"),
        ("AcqPrimGun", "离子枪类型"),
        ("AcqPrimCurrent(nA)", "束流 (nA)"),
        ("AcqPrimKE", "动能 (eV)"),
        ("Beam Energy (V)", "束能量 (V)"),
        ("Beam Size (nm)", "束斑尺寸 (nm)"),
        ("AcqPulseRate(kHz)", "脉冲频率 (kHz)"),
        ("AcqPulseWidth", "脉冲宽度"),
        ("Pulse Width (nSec)", "脉冲宽度 (ns)"),
        ("Fractiona lBeam Composition", "束流组分"),
        ("Gun Type", "枪类型"),
        ("Gun Mode", "枪模式"),
    ]),
    ("刻蚀/溅射离子束 (Sputter Beam)", [
        ("SputPrimSpecies", "溅射离子种类"),
        ("Sputter Gun Type", "溅射枪类型"),
        ("Sputter Gun Setting", "溅射枪设置"),
        ("Sputter Gun Setting Active", "溅射枪激活"),
        ("SputPrimKE", "溅射动能 (eV)"),
        ("Sputter Pulse Active", "溅射脉冲"),
        ("Sputter Phase Active", "溅射相位"),
        ("Sputter Phase Type", "溅射类型"),
        ("Sputter Phase Dose Target", "目标剂量"),
        ("Sputter Phase Dose Actual", "实际剂量"),
        ("Sputter Time (s)", "溅射时间 (s)"),
        ("SputterInterval", "溅射间隔"),
        ("Sputter Rate (A/min)", "溅射速率 (Å/min)"),
        ("SputterRate(A/min)", "溅射速率2 (Å/min)"),
        ("SputterRate (um^3/nA/sec)", "体积溅射速率 (μm³/nA/s)"),
        ("CoSputter Active", "双枪共溅射"),
        ("CoSputter Gun Type", "共溅射枪类型"),
        ("Sputter Phase Zalar Active", "Zalar 旋转"),
        ("Zalar Rotation Speed (rpm)", "Zalar 转速 (rpm)"),
        ("Presputter Active", "预溅射"),
    ]),
    ("质量校准 (Mass Calibration)", [
        ("Calibrated", "已校准"),
        ("Mass/Time", "质量/时间系数"),
        ("MassOffset", "质量偏移"),
        ("MassCalSlopeInUSecPerSqrtAMU", "校准斜率 (μs/√amu)"),
        ("MassCalInterceptInUSec", "校准截距 (μs)"),
        ("Calibration", "校准锚点"),
        ("MS2 Mass Calibration String", "MS2 校准锚点"),
        ("Start Mass (amu)", "起始质量 (amu)"),
        ("End Mass (amu)", "终止质量 (amu)"),
        ("Time Per Channel (pSec)", "通道时间 (ps)"),
        ("ClockTicsPerSec", "时钟频率 (Hz)"),
    ]),
    ("采集参数 (Acquisition)", [
        ("Acquire Type", "采集类型"),
        ("AcquisitionType", "采集模式"),
        ("SecIonPolarity", "二次离子极性"),
        ("Polarity", "极性描述"),
        ("NoSputCycles", "溅射循环数"),
        ("NoFrames", "帧数"),
        ("Frames", "帧"),
        ("FramesPerCycle", "每循环帧数"),
        ("Cycles", "循环"),
        ("Time per Frame (s)", "每帧时间 (s)"),
        ("Estimated Cycle Period (us)", "估计循环周期 (μs)"),
        ("SoftwareVersion", "软件版本"),
        ("AcqFileDate", "采集日期"),
        ("AcqFilename", "原始文件路径"),
    ]),
    ("光栅与成像 (Raster & Imaging)", [
        ("ImagePixels", "图像像素数"),
        ("Raster Resolution", "光栅分辨率"),
        ("Raster Size (um)", "光栅尺寸 (μm)"),
        ("Raster Pattern", "光栅模式"),
        ("ScanWidthX", "扫描宽度 X (μm)"),
        ("ScanWidthY", "扫描宽度 Y (μm)"),
        ("Image Size X (um)", "图像尺寸 X (μm)"),
        ("Image Size Y (um)", "图像尺寸 Y (μm)"),
        ("Image Field Of View (um)", "视场 (μm)"),
        ("Display Resolution", "显示分辨率"),
    ]),
    ("电荷补偿 (Charge Compensation)", [
        ("Charge Comp Active", "电荷补偿"),
        ("E-Neut Active", "电子中和"),
        ("E-Neut Setting", "电子中和设置"),
        ("I-Neut Active", "离子中和"),
        ("Charge Comp Time (s)", "电荷补偿时间 (s)"),
        ("Actual Charge Comp Duty Cycle (%)", "实际电荷补偿占空比 (%)"),
        ("Target Charge Comp Duty Cycle (%)", "目标电荷补偿占空比 (%)"),
    ]),
    ("样品台 (Stage)", [
        ("Stage Position X (mm)", "X 位置 (mm)"),
        ("Stage Position Y (mm)", "Y 位置 (mm)"),
        ("Stage Position Z (mm)", "Z 位置 (mm)"),
        ("Stage Position R (deg)", "旋转 (°)"),
        ("Stage Position T (deg)", "倾斜 (°)"),
    ]),
]


def _category_table(fields: dict, rows: list[tuple[str, str]], language: str) -> QTableWidget:
    """Build a 2-column table (Parameter | Value) for one category."""
    table = QTableWidget(0, 2)
    table.setHorizontalHeaderLabels([translate("Parameter", language), translate("Value", language)])
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    for key, _display_name in rows:
        value = fields.get(key, "—")
        if value == "" or value is None:
            value = "—"
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(translate(key, language)))
        table.setItem(row, 1, QTableWidgetItem(str(value)))
    table.setFixedHeight(table.horizontalHeader().height() + table.verticalHeader().length() + 4)
    return table


class HeaderInfoDialog(QDialog):
    """Dialog showing RAW header info in categorized tables."""

    def __init__(self, fields: dict, raw_name: str, parent=None, *, language: str | None = None) -> None:
        super().__init__(parent)
        language = normalize_language(language or getattr(parent, "_language", "en"))
        def tr(text: str) -> str:
            return translate(text, language)
        self.setWindowTitle(tr("RAW Header — {name}").format(name=raw_name))
        available = self.screen().availableGeometry()
        self.resize(min(700, max(360, available.width() - 60)), min(760, max(300, available.height() - 60)))

        layout = QVBoxLayout(self)

        # Title
        title = QLabel(f"<b>{raw_name}</b>")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        scroll = QScrollArea(self)
        scroll.setObjectName("RawHeaderScrollArea")
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        # Category tables
        for category_name, rows in _HEADER_CATEGORIES:
            category_key = category_name.rsplit("(", 1)[-1].rstrip(")")
            cat_label = QLabel(f"<b>{tr(category_key)}</b>")
            cat_label.setStyleSheet("margin-top: 8px;")
            content_layout.addWidget(cat_label)
            table = _category_table(fields, rows, language)
            content_layout.addWidget(table)

        # "All Fields" expander
        content_layout.addWidget(QLabel("<b>" + tr("All Fields ({count})").format(count=len(fields)) + "</b>"))
        all_text = QTextEdit()
        all_text.setReadOnly(True)
        all_text.setObjectName("RawHeaderAllFields")
        all_text.setPlainText(
            "\n".join(f"{k}: {v}" for k, v in sorted(fields.items()))
        )
        all_text.setFixedHeight(200)
        content_layout.addWidget(all_text)

        # Close button
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        copy_btn = QPushButton(tr("Copy All"))
        copy_btn.clicked.connect(lambda: self._copy_all(fields))
        btn_layout.addWidget(copy_btn)
        close_btn = QPushButton(tr("Close"))
        close_btn.setObjectName("RawHeaderClose")
        close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)

    def _copy_all(self, fields: dict) -> None:
        from qtpy.QtWidgets import QApplication

        text = "\n".join(f"{k}: {v}" for k, v in sorted(fields.items()))
        QApplication.clipboard().setText(text)
