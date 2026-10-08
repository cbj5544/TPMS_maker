"""TPMS Studio: settings, interactive mesh inspection and explicit export."""
from dataclasses import asdict
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

os.environ["QT_API"] = "pyside6"
from PySide6.QtCore import QLocale, Qt, QTimer
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox,
    QSplitter, QVBoxLayout, QWidget,
)
import trimesh

from .jobs import Jobs
from .model import Design, SHAPES, load_project, save_project
from .gpu_viewer import MeshViewer
from .controls import FormSpinBox, FormDoubleSpinBox, FormComboBox, FormulaEditor
from .formula import validate_surface

STYLE = """
QWidget { background: #111922; color: #e4ebf2; font-family: 'Segoe UI'; font-size: 12px; }
QMainWindow { background: #0d141c; }
QFrame#panel { background: #17222e; border: 1px solid #293746; border-radius: 10px; }
QLabel { background: transparent; }
QLabel#title { font-size: 24px; font-weight: 700; letter-spacing: 1px; }
QLabel#eyebrow { color: #5ed9bf; font-size: 11px; font-weight: 700; }
QLabel#muted { color: #93a5b8; }
QLabel#section { font-size: 14px; font-weight: 700; padding: 4px 0; }
QLabel#sectionNumber { color: #70e5c6; background: #1d443f; border: 1px solid #32695d; border-radius: 7px; font-size: 12px; font-weight: 700; }
QLabel#formulaStatus { color: #efc67d; font-size: 11px; }
QLabel#metric { font-size: 22px; font-weight: 600; color: #e4ebf2; }
QPushButton { background: #223242; border: 1px solid #34475b; border-radius: 6px; padding: 8px 12px; }
QPushButton:hover { background: #2c4355; border-color: #5b7d93; }
QPushButton:checked { background: #164c47; color: #86f0d8; border-color: #4abca4; }
QPushButton#primary { background: #64dfc0; color: #102a27; font-weight: 700; border: none; }
QPushButton#primary:hover { background: #89efd5; }
QPushButton:disabled { color: #657789; background: #1c2834; border-color: #2a3846; }
QSpinBox, QDoubleSpinBox, QComboBox, QLineEdit { background: #0f1822; border: 1px solid #34475b; border-radius: 5px; padding: 6px; min-height: 18px; }
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #64dfc0; }
QComboBox QAbstractItemView { selection-background-color: #24574e; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: #14202b; width: 9px; }
QScrollBar::handle:vertical { background: #3a4d60; border-radius: 4px; min-height: 25px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QProgressBar { background: #243444; border: none; border-radius: 3px; max-height: 5px; }
QProgressBar::chunk { background: #64dfc0; }
QPlainTextEdit { background: #0c131b; color: #99aebe; border: 1px solid #293746; border-radius: 5px; font-family: Consolas; font-size: 11px; }
QSplitter::handle { background: #0d141c; width: 8px; height: 8px; }
QCheckBox { spacing: 8px; background: transparent; }
QToolTip { color: #e4ebf2; background: #243444; border: 1px solid #4b6074; }
"""


def label(text, name=None):
    item = QLabel(text)
    if name:
        item.setObjectName(name)
    return item


def button(text, callback, primary=False):
    item = QPushButton(text)
    if primary:
        item.setObjectName("primary")
    item.clicked.connect(callback)
    return item


def panel():
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 18, 18, 18)
    layout.setSpacing(12)
    return frame, layout


def section_header(number, title):
    container = QWidget()
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(10)
    badge = label(number, "sectionNumber")
    badge.setFixedSize(32, 30)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    row.addWidget(badge)
    row.addWidget(label(title, "section"), 1)
    return container


class Studio(QMainWindow):
    def __init__(self, auto_preview=False):
        super().__init__()
        self.setLocale(QLocale(QLocale.Language.English, QLocale.Country.UnitedStates))
        self.setWindowTitle("TPMS Maker · Studio")
        self.resize(1440, 940)
        self.setMinimumSize(1100, 720)
        self.setStyleSheet(STYLE)
        self.controls = {}
        self.mesh = None
        self.mesh_path = None
        self.report = None
        self.loading = False
        self.dirty = False
        self.current_project = None
        self.export_directory = Path.home() / "Documents"
        self.jobs = Jobs(self)
        self.jobs.log.connect(self.on_log)
        self.jobs.completed.connect(self.on_complete)
        self.jobs.failed.connect(self.on_failure)
        self.jobs.cancelled.connect(self.on_cancelled)
        self.jobs.busy_changed.connect(self.set_busy)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_elapsed)
        self.started = 0
        self.phase = "Ready"
        self._build()
        self.apply_design(Design())
        if auto_preview:
            QTimer.singleShot(350, lambda: self.generate(True))

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(16)
        header = QHBoxLayout()
        branding = QVBoxLayout()
        branding.addWidget(label("PARAMETRIC LATTICE DESIGN", "eyebrow"))
        branding.addWidget(label("TPMS Maker", "title"))
        header.addLayout(branding)
        header.addStretch()
        self.open_button = button("Open Settings", self.open_project)
        self.save_button = button("Save Settings", self.save_settings)
        header.addWidget(self.open_button)
        header.addWidget(self.save_button)
        root.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)
        left, left_layout = panel()
        left.setMinimumWidth(290)
        left.setMaximumWidth(380)
        left_layout.addWidget(section_header("01", "Design Settings"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.settings = QWidget()
        body = QVBoxLayout(self.settings)
        body.setContentsMargins(0, 0, 8, 0)
        body.setSpacing(16)
        scroll.setWidget(self.settings)
        left_layout.addWidget(scroll, 1)
        self.presets = FormComboBox()
        self.presets.addItems(["Select a preset", "Gyroid · Standard", "Diamond · Low density", "Strut · Compression specimen"])
        self.presets.currentIndexChanged.connect(self.preset_changed)
        body.addWidget(self.presets)
        form = QFormLayout()
        form.setSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.add_combo(form, "tpms", "Surface Type", [(name, key) for key, name in SHAPES.items()])
        self.add_combo(form, "kind", "Structure", [("Sheet", "sheet"), ("Strut", "strut")])
        self.add_number(form, "cell", "Cell Size", 0.1, 1000, 5, " mm", 2)
        for axis in ("x", "y", "z"):
            self.add_number(form, "n" + axis, f"Cells along {axis.upper()}", 1, 12, 2)
        self.add_number(form, "rd", "Target Density", 1, 99, 40, " %", 1)
        self.add_number(form, "res", "Resolution / Cell", 16, 192, 32)
        self.controls["res"].setToolTip("Start with 32. High resolution can require several minutes for generation and intersection checks.")
        body.addLayout(form)
        self.custom_panel = QWidget()
        custom_layout = QVBoxLayout(self.custom_panel)
        custom_layout.setContentsMargins(0, 0, 0, 0)
        custom_layout.addWidget(label("Custom expression  ·  F(x, y, z) = 0", "section"))
        self.expression = FormulaEditor()
        self.expression.setFixedHeight(82)
        self.expression.setTabChangesFocus(True)
        self.expression.setPlaceholderText("sin(x)*cos(y) + sin(y)*cos(z) + sin(z)*cos(x)")
        self.expression.textChanged.connect(self.design_changed)
        custom_layout.addWidget(self.expression)
        help_text = label("x, y, z are in radians; one cell = 2π.\nUse +, -, *, /, ** (or ^), pi, e, sin, cos, tan, sqrt, abs, exp, log.\nExample: cos(x) + cos(y) + cos(z)\nCustom implicit surfaces are not automatically verified to be minimal surfaces.", "muted")
        help_text.setWordWrap(True)
        custom_layout.addWidget(help_text)
        self.formula_status = label("", "formulaStatus")
        self.formula_status.setWordWrap(True)
        custom_layout.addWidget(self.formula_status)
        custom_layout.addWidget(button("Validate Formula", lambda: self.validate_formula()))
        form.insertRow(1, self.custom_panel)
        self.custom_panel.hide()
        self.size_label = label("", "muted")
        self.size_label.setWordWrap(True)
        body.addWidget(self.size_label)
        advanced_toggle = QPushButton("Show Advanced")
        advanced_toggle.setCheckable(True)
        body.addWidget(advanced_toggle)
        self.advanced = QWidget()
        advanced_form = QFormLayout(self.advanced)
        advanced_form.setContentsMargins(0, 0, 0, 0)
        advanced_form.setSpacing(10)
        for key, text in [("plate_top", "Top Plate"), ("plate_top_overlap", "Top Overlap"), ("plate_bottom", "Bottom Plate"), ("plate_bottom_overlap", "Bottom Overlap"), ("margin", "Margin")]:
            self.add_number(advanced_form, key, text, 0, 100, 0, " mm", 2)
        self.add_number(advanced_form, "smooth", "Smoothing Steps", 0, 5, 0)
        self.add_number(advanced_form, "faces", "Target Triangles", 0, 2_000_000, 0)
        self.controls["faces"].setSingleStep(5000)
        self.controls["faces"].setSpecialValueText("No reduction")
        self.add_combo(advanced_form, "side", "Strut Region", [("Negative (neg)", "neg"), ("Positive (pos)", "pos")])
        body.addWidget(self.advanced)
        self.advanced.hide()
        advanced_toggle.toggled.connect(self.advanced.setVisible)
        advanced_toggle.toggled.connect(lambda on: advanced_toggle.setText("Hide Advanced" if on else "Show Advanced"))
        body.addStretch()
        self.preview_button = button("Render", lambda: self.generate(True))
        self.preview_button.setToolTip("Render a low-resolution preview (up to 32 samples per cell). Use Generate Final before exporting.")
        self.generate_button = button("Generate Final", lambda: self.generate(False), True)
        left_layout.addWidget(self.preview_button)
        left_layout.addWidget(self.generate_button)
        splitter.addWidget(left)

        middle, mid_layout = panel()
        middle.setMinimumWidth(440)
        view_header = QHBoxLayout()
        view_header.addWidget(section_header("02", "3D Workspace"))
        view_header.addStretch()
        view_header.addWidget(button("Reset View", self.reset_view))
        mid_layout.addLayout(view_header)
        self.view_state = label("Set your parameters, then click Render or Generate Final.", "muted")
        self.view_state.setWordWrap(True)
        mid_layout.addWidget(self.view_state)
        self.viewer = MeshViewer(middle)
        mid_layout.addWidget(self.viewer, 1)
        view_options = QHBoxLayout()
        self.edges = QCheckBox("Mesh Edges")
        self.cut = QCheckBox("Z Section")
        self.edges.toggled.connect(self.refresh_mesh)
        self.cut.toggled.connect(self.refresh_mesh)
        self.cut_slider = QSlider(Qt.Orientation.Horizontal)
        self.cut_slider.setRange(1, 99)
        self.cut_slider.setValue(50)
        self.cut_slider.setEnabled(False)
        self.cut_slider.valueChanged.connect(self.refresh_mesh)
        view_options.addWidget(self.edges)
        view_options.addSpacing(14)
        view_options.addWidget(self.cut)
        view_options.addWidget(self.cut_slider, 1)
        mid_layout.addLayout(view_options)
        mid_layout.addWidget(label("Drag: Rotate   ·   Wheel: Zoom   ·   Shift + Drag: Pan", "muted"))
        splitter.addWidget(middle)

        right, right_layout = panel()
        right.setMinimumWidth(240)
        right.setMaximumWidth(295)
        right_layout.addWidget(section_header("03", "Results"))
        self.result_badge = label("No result yet.", "eyebrow")
        self.result_badge.setWordWrap(True)
        right_layout.addWidget(self.result_badge)
        self.metrics = {}
        for key, title in [("rd", "Achieved Density · Core Voxels"), ("volume", "Mesh Volume"), ("area", "Mesh Surface Area"), ("faces", "Triangles")]:
            right_layout.addWidget(label(title, "muted"))
            self.metrics[key] = label("—", "metric")
            right_layout.addWidget(self.metrics[key])
        self.validation_label = label("Awaiting mesh validation", "muted")
        self.validation_label.setWordWrap(True)
        right_layout.addWidget(self.validation_label)
        note = label("Density uses the core only. Mesh volume and area include plates and margins.", "muted")
        note.setWordWrap(True)
        right_layout.addWidget(note)
        right_layout.addStretch()
        self.export_button = button("Export STL", self.export_stl, True)
        self.excel_button = button("Export Excel", self.export_excel)
        self.export_button.setEnabled(False)
        self.excel_button.setEnabled(False)
        right_layout.addWidget(self.export_button)
        right_layout.addWidget(self.excel_button)
        splitter.addWidget(right)
        splitter.setSizes([320, 780, 260])

        footer = QHBoxLayout()
        self.status = label("Ready", "muted")
        footer.addWidget(self.status, 1)
        self.cancel_button = button("Cancel Job", self.jobs.cancel)
        self.cancel_button.setEnabled(False)
        footer.addWidget(self.cancel_button)
        log_toggle = QPushButton("Activity Log")
        log_toggle.setCheckable(True)
        footer.addWidget(log_toggle)
        root.addLayout(footer)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        root.addWidget(self.progress)
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(1500)
        self.logs.setMaximumHeight(130)
        self.logs.hide()
        log_toggle.toggled.connect(self.logs.setVisible)
        root.addWidget(self.logs)

    def add_number(self, form, key, title, low, high, default, suffix="", decimals=None):
        control = FormSpinBox() if decimals is None else FormDoubleSpinBox()
        if decimals is not None:
            control.setDecimals(decimals)
            control.setSingleStep(0.1 if key == "cell" else 1 if key == "rd" else 0.05)
        control.setRange(low, high)
        control.setValue(default)
        control.setSuffix(suffix)
        control.setKeyboardTracking(False)
        self.controls[key] = control
        control.valueChanged.connect(self.design_changed)
        form.addRow(title, control)

    def add_combo(self, form, key, title, values):
        control = FormComboBox()
        for text, value in values:
            control.addItem(text, value)
        self.controls[key] = control
        control.currentIndexChanged.connect(self.design_changed)
        form.addRow(title, control)

    def design(self):
        values = {key: control.currentData() if isinstance(control, QComboBox) else control.value() for key, control in self.controls.items()}
        values["rd"] /= 100
        values["custom_expression"] = self.expression.text()
        return Design.from_dict(values)

    def apply_design(self, design):
        self.loading = True
        for key, value in asdict(design).items():
            if key == "custom_expression":
                self.expression.setText(value)
                continue
            control = self.controls[key]
            if isinstance(control, QComboBox):
                control.setCurrentIndex(control.findData(value))
            else:
                control.setValue(value * 100 if key == "rd" else value)
        self.loading = False
        self.design_changed()
        self.dirty = False

    def design_changed(self, *_):
        if self.loading:
            return
        self.dirty = True
        self.custom_panel.setVisible(self.controls["tpms"].currentData() == "custom")
        self.formula_status.setText("Not checked. Validate the formula or generate a preview.")
        self.controls["side"].setEnabled(self.controls["kind"].currentData() == "strut")
        try:
            design = self.design()
            dimensions = " × ".join(f"{design.cell * n:g}" for n in (design.nx, design.ny, design.nz))
            self.size_label.setText(f"Core size: {dimensions} mm\nGrid: ~{design.voxels / 1e6:.2f} million samples")
        except ValueError as error:
            self.size_label.setText(str(error))
        self.sync_result_state()

    def validate_formula(self, show_success=True):
        try:
            design = self.design()
            warnings = validate_surface(design.custom_expression, (design.nx, design.ny, design.nz))
            text = "Warning: " + " ".join(warnings) if warnings else "Sample check passed. Final mesh validation runs during generation."
            self.formula_status.setText(text)
            if show_success:
                if warnings:
                    QMessageBox.warning(self, "Formula Warning", text)
                else:
                    QMessageBox.information(self, "Formula Check", text)
            return True
        except ValueError as error:
            self.formula_status.setText(str(error))
            QMessageBox.warning(self, "Invalid Custom Formula", str(error))
            return False

    def sync_result_state(self):
        current = False
        if self.report:
            try:
                current = asdict(self.design()) == self.report["requested"]
            except ValueError:
                pass
            mode = "Preview" if self.report["preview"] else "Final Mesh"
            resolution = self.report["effective"]["res"]
            self.view_state.setText(f"{mode} · Resolution {resolution} / cell" + ("" if current else " · Settings changed. Regenerate the mesh."))
            self.result_badge.setText(mode + (" result" if current else " · Previous settings"))
        ready = bool(current and self.report and not self.report["preview"] and not self.jobs.busy)
        self.export_button.setEnabled(ready)
        self.excel_button.setEnabled(ready)

    def preset_changed(self, index):
        if index == 0:
            return
        design = [Design(), Design(tpms="d", rd=0.25), Design(kind="strut", nx=2, ny=2, nz=3, plate_top=0.5, plate_bottom=0.5, plate_top_overlap=0.15, plate_bottom_overlap=0.15)][index - 1]
        self.apply_design(design)
        self.dirty = True
        self.presets.setCurrentIndex(0)

    def generate(self, preview):
        try:
            design = self.design()
            design.for_job(preview)
            if design.tpms == "custom" and not self.validate_formula(show_success=False):
                return
            self.logs.clear()
            self.phase = "Generating preview" if preview else "Generating final mesh"
            self.started = time.monotonic()
            self.jobs.start(design, preview)
        except (ValueError, RuntimeError, OSError) as error:
            QMessageBox.warning(self, "Check Settings", str(error))

    def set_busy(self, busy):
        for widget in (self.settings, self.open_button, self.save_button, self.generate_button, self.preview_button):
            widget.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        self.progress.setRange(0, 0 if busy else 1)
        self.progress.setValue(0)
        if busy:
            self.timer.start(500)
            self.update_elapsed()
        else:
            self.timer.stop()
        self.sync_result_state()

    def update_elapsed(self):
        self.status.setText(f"{self.phase} · {time.monotonic() - self.started:.0f}s")

    def on_log(self, text):
        text = text.replace("\r", "")
        self.logs.moveCursor(QTextCursor.MoveOperation.End)
        self.logs.insertPlainText(text)
        if "[Mesh" in text:
            self.phase = "Meshing / Validation"
        if "[Saved" in text:
            self.phase = "Checking results"

    def on_complete(self, path, report):
        try:
            mesh = trimesh.load_mesh(str(path), process=False)
            if not len(mesh.vertices):
                raise ValueError("There is no mesh to display.")
            self.mesh = mesh
            self.mesh_path = path
            self.report = report
            self.refresh_mesh(reset=True)
            self.metrics["rd"].setText(f"{report['achieved_rd'] * 100:.2f} %")
            self.metrics["volume"].setText(f"{report['tpms_volume']:,.2f} mm³")
            self.metrics["area"].setText(f"{report['tpms_area']:,.2f} mm²")
            self.metrics["faces"].setText(f"{report['faces']:,}")
            validation = report["validation"]
            intersection = ("✓ No self-intersections" if validation.get("self_intersection") is False
                            else "Self-intersections: not checked\nGenerate Final for full validation.")
            self.validation_label.setText(f"✓ Watertight · Valid volume\n{intersection}\nComponents: {validation['components']}\nDensity error: {report['rd_abs_error'] * 100:.3f} pp")
            periodic = report.get("periodic_boundaries", {})
            matched = [axis for axis,item in periodic.items() if item["matched"]]
            self.validation_label.setText(self.validation_label.text() + "\nPeriodic STL caps: " + (", ".join(matched) if matched else "not verified"))
            if report.get("warnings"):
                self.validation_label.setText(self.validation_label.text() + "\nWarning: " + " ".join(report["warnings"]))
            if report["effective"]["tpms"] == "custom":
                self.formula_status.setText("Warning: " + " ".join(report["warnings"]) if report.get("warnings") else
                                           "Formula sampled; basic mesh checks passed." if report["preview"] else
                                           "Formula sampled and mesh validated successfully.")
            self.status.setText(f"{'Preview' if report['preview'] else 'Final Mesh'} complete · {report['elapsed_seconds']:.1f}s" + (" · Generate Final to export STL." if report["preview"] else " · Ready to export STL."))
            self.progress.setValue(1)
            self.sync_result_state()
        except Exception as error:
            self.on_failure("3D display failed: " + str(error))

    def refresh_mesh(self, *_, reset=False):
        self.cut_slider.setEnabled(self.cut.isChecked())
        if self.mesh is None:
            return
        if reset:
            self.viewer.set_mesh(self.mesh)
        self.viewer.set_options(self.edges.isChecked(), self.cut_slider.value() / 100 if self.cut.isChecked() else None)

    def reset_view(self):
        if self.mesh is not None:
            self.viewer.reset_view()

    def on_failure(self, message):
        self.status.setText("Job failed. Check the Activity Log.")
        self.logs.show()
        QMessageBox.warning(self, "Job Failed", message)

    def on_cancelled(self):
        self.status.setText("Job cancelled.")

    def confirm_discard(self):
        if not self.dirty:
            return True
        choice = QMessageBox.question(self, "Save Settings", "Save your changed design settings?", QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Cancel:
            return False
        if choice == QMessageBox.StandardButton.Save:
            return self.save_settings()
        return True

    def open_project(self):
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open Settings", str(self.export_directory), "TPMS Settings (*.tpms.json)")
        if path:
            try:
                design = load_project(path)
                self.apply_design(design)
                self.current_project = path
                self.status.setText("Settings loaded. Generate a preview.")
            except (ValueError, OSError, TypeError, KeyError) as error:
                QMessageBox.warning(self, "Open Failed", str(error))

    def save_settings(self):
        try:
            design = self.design()
            path, _ = QFileDialog.getSaveFileName(self, "Save Design Settings", self.current_project or str(self.export_directory / "design.tpms.json"), "TPMS Settings (*.tpms.json)")
            if not path:
                return False
            save_project(path, design)
            self.current_project = path
            self.dirty = False
            self.status.setText(f"Settings saved · {Path(path).name}")
            return True
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Save Failed", str(error))
            return False

    def export_name(self):
        d = self.report["effective"]
        return f"{SHAPES[d['tpms']]}_{d['kind']}_{d['nx']}x{d['ny']}x{d['nz']}_RD{d['rd'] * 100:g}"

    def export_stl(self):
        if not self.export_button.isEnabled():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Validated STL", str(self.export_directory / (self.export_name() + ".stl")), "STL (*.stl)")
        if not path:
            return
        try:
            destination = Path(path)
            fd, temporary = tempfile.mkstemp(prefix=".tpms-", suffix=".tmp", dir=destination.parent)
            os.close(fd)
            try:
                shutil.copyfile(self.mesh_path, temporary)
                os.replace(temporary, destination)
            finally:
                Path(temporary).unlink(missing_ok=True)
            self.export_directory = destination.parent
            self.status.setText(f"STL exported · {destination}")
        except OSError as error:
            QMessageBox.warning(self, "STL Export Failed", str(error))

    def export_excel(self):
        if not self.excel_button.isEnabled():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Excel", str(self.export_directory / (self.export_name() + ".xlsx")), "Excel (*.xlsx)")
        if not path:
            return
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill
            book = Workbook()
            settings = book.active
            settings.title = "Design Settings"
            settings.append(["Property", "Value"])
            for key, value in self.report["effective"].items():
                settings.append([key, value])
            metrics = book.create_sheet("Results")
            metrics.append(["Property", "Value"])
            for key, value in self.report.items():
                if not isinstance(value, (list, dict)):
                    metrics.append([key, value])
            checks = book.create_sheet("Mesh Validation")
            checks.append(["Property", "Value"])
            for key, value in self.report["validation"].items():
                checks.append([key, "; ".join(value) if isinstance(value, list) else value])
            if self.report.get("warnings"):
                checks.append(["Warnings", " ".join(self.report["warnings"])])
            for page in book:
                page.freeze_panes = "A2"
                page.column_dimensions["A"].width = 30
                page.column_dimensions["B"].width = 28
                for cell in page[1]:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="164C47")
            fd, temporary = tempfile.mkstemp(prefix=".tpms-", suffix=".xlsx", dir=Path(path).parent)
            os.close(fd)
            try:
                book.save(temporary)
                os.replace(temporary, path)
            finally:
                book.close()
                Path(temporary).unlink(missing_ok=True)
            self.export_directory = Path(path).parent
            self.status.setText(f"Results exported · {path}")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Export Failed", str(error))

    def closeEvent(self, event):
        if not self.confirm_discard():
            event.ignore()
            return
        if self.jobs.busy:
            answer = QMessageBox.question(self, "Active Job", "Cancel the active calculation and close?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.jobs.shutdown()
        self.viewer.shutdown()
        event.accept()


def run():
    QLocale.setDefault(QLocale(QLocale.Language.English, QLocale.Country.UnitedStates))
    app = QApplication(sys.argv)
    app.setApplicationName("TPMS Maker Studio")
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    window = Studio()
    window.show()
    sys.exit(app.exec())
