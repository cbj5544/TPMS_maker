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
    QProgressBar, QPushButton, QRadioButton, QScrollArea, QSlider, QSpinBox, QStackedWidget,
    QSplitter, QVBoxLayout, QWidget,
)
import trimesh

from .jobs import Jobs
from .model import Design, SHAPES, load_project, save_project
from .gpu_viewer import MeshViewer
from .controls import FormSpinBox, FormDoubleSpinBox, FormComboBox, FormulaEditor
from .formula import validate_surface
from .batch_settings import VARIABLES, combination_rows, append_rows, reset_rows
from .batch_results import RESULT_FIELDS, DEFAULT_RESULTS
from .file_names import NAME_FIELDS, NameAllocator
from .batch_dashboard import BatchDashboard
from .morphology_view import MorphologyView
from .metric_help import METRIC_HELP, show_metric_guide
from .appearance import ModelColorControl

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
QSpinBox, QDoubleSpinBox, QComboBox, QLineEdit { background: #0f1822; border: 1px solid #34475b; border-radius: 5px; padding: 6px 10px; min-height: 18px; }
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
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #93a5b8; border-radius: 3px; background: #0f1822; }
QCheckBox::indicator:hover { border: 1px solid #86f0d8; }
QCheckBox::indicator:checked { background: #64dfc0; border: 1px solid #e4ebf2; }
QRadioButton { spacing: 5px; background: transparent; }
QRadioButton::indicator { width: 16px; height: 16px; border: 1px solid #93a5b8; border-radius: 3px; background: #0f1822; }
QRadioButton::indicator:hover { border: 1px solid #86f0d8; }
QRadioButton::indicator:checked { background: #64dfc0; border: 1px solid #e4ebf2; }
QToolTip { color: #e4ebf2; background: #243444; border: 1px solid #4b6074; }
QTableWidget { background: #101923; alternate-background-color: #17222e; gridline-color: #293746; border: 1px solid #293746; }
QTableWidget::item { padding: 5px; }
QTableWidget::item:selected { background: #24574e; }
QHeaderView::section { background: #223242; color: #e4ebf2; padding: 6px; border: 1px solid #293746; }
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
        self.jobs.batch_completed.connect(self.on_batch_complete)
        self.variable_path = Path(__file__).resolve().parents[1] / 'variable.xlsx'
        self.multiple_fields = {}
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
        left.setMinimumWidth(400)
        left.setMaximumWidth(460)
        design_header = QHBoxLayout()
        design_header.setSpacing(4)
        design_header.addWidget(section_header("01", "Design Settings"), 1)
        self.single_mode = QRadioButton('Single')
        self.multiple_mode = QRadioButton('Multiple')
        self.single_mode.setChecked(True)
        design_header.addWidget(self.single_mode)
        design_header.addWidget(self.multiple_mode)
        left_layout.addLayout(design_header)
        scroll = QScrollArea()
        scroll.setObjectName('designSettingsScroll')
        scroll.setWidgetResizable(True)
        self.settings = QWidget()
        body = QVBoxLayout(self.settings)
        body.setContentsMargins(4, 0, 8, 0)
        body.setSpacing(16)
        self.settings_stack = QStackedWidget()
        self.settings_stack.addWidget(self.settings)
        scroll.setWidget(self.settings_stack)
        left_layout.addWidget(scroll, 1)
        self.presets = FormComboBox()
        self.presets.addItems(["Select a preset", "Gyroid · Standard", "Diamond · Low density", "Strut · Compression specimen"])
        self.presets.currentIndexChanged.connect(self.preset_changed)
        body.addWidget(self.presets)
        form = QFormLayout()
        form.setSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.add_combo(form, "tpms", "Surface Type", [(name, key) for key, name in SHAPES.items()])
        self.add_combo(form, "kind", "Structure Type", [("Sheet", "sheet"), ("Strut", "strut")])
        self.add_number(form, "cell", "Cell Size", 0.1, 1000, 5, " mm", 2)
        for axis in ("x", "y", "z"):
            self.add_number(form, "n" + axis, f"Cells along {axis.upper()}", 1, 12, 2)
        self.add_number(form, "rd", "Target Relative Density", 1, 99, 40, " %", 1)
        self.add_number(form, "res", "Resolution per Cell", 16, 192, 32)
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
        for key, text in [("plate_top", "Top Plate Thickness"), ("plate_top_overlap", "Top Plate Overlap"), ("plate_bottom", "Bottom Plate Thickness"), ("plate_bottom_overlap", "Bottom Plate Overlap"), ("margin", "Margin")]:
            self.add_number(advanced_form, key, text, 0, 100, 0, " mm", 2)
        self.add_number(advanced_form, "smooth", "Smoothing Steps", 0, 5, 0)
        self.add_number(advanced_form, "faces", "Target Triangle Count", 0, 2_000_000, 0)
        self.controls["faces"].setSingleStep(5000)
        self.controls["faces"].setSpecialValueText("No reduction")
        self.add_combo(advanced_form, "side", "Strut Region", [("Positive (pos)", "pos"), ("Negative (neg)", "neg")])
        periodic = QCheckBox('Match Periodic Boundaries')
        periodic.setToolTip('Match nodes and triangles on opposite periodic faces. Leave off for ordinary specimen exports.')
        periodic.toggled.connect(self.design_changed)
        self.controls['match_periodic_boundaries'] = periodic
        advanced_form.addRow(periodic)
        body.addWidget(self.advanced)
        self.advanced.hide()
        advanced_toggle.toggled.connect(self.advanced.setVisible)
        advanced_toggle.toggled.connect(lambda on: advanced_toggle.setText("Hide Advanced" if on else "Show Advanced"))
        body.addStretch()
        self.build_multiple_panel()
        self.multiple_mode.toggled.connect(self.mode_changed)
        self.preview_button = button("Render", lambda: self.generate(True))
        self.preview_button.setToolTip("Render a low-resolution preview (up to 32 samples per cell). Use Generate Final before exporting.")
        self.generate_button = button("Generate Final", lambda: self.generate(False), True)
        left_layout.addWidget(self.preview_button)
        left_layout.addWidget(self.generate_button)
        splitter.addWidget(left)

        middle, mid_layout = panel()
        middle.setMinimumWidth(440)
        workspace_title = section_header("02", "3D Workspace")
        workspace_title.setFixedHeight(34)
        workspace_heading = QHBoxLayout()
        workspace_heading.addWidget(workspace_title, 1)
        self.plane_buttons = {}
        for plane in ("XY", "XZ", "YZ"):
            plane_button = button(plane, lambda checked=False, plane=plane: self.viewer.set_plane_view(plane))
            plane_button.setToolTip(f"View perpendicular to the {plane} plane; center and fit the mesh.")
            workspace_heading.addWidget(plane_button)
            self.plane_buttons[plane] = plane_button
        mid_layout.addLayout(workspace_heading)
        view_actions = QHBoxLayout()
        view_actions.setSpacing(10)
        view_actions.addStretch()
        view_actions.addWidget(button("Reset View", self.reset_view))
        self.image_button = button("Save Image", self.save_image)
        self.image_button.setEnabled(False)
        view_actions.addWidget(self.image_button)
        self.transparent_background = QCheckBox("Transparent Background")
        self.transparent_background.setToolTip("Save PNG with a transparent background.")
        view_actions.addWidget(self.transparent_background)
        mid_layout.addLayout(view_actions)
        self.view_state = label("Set your parameters, then click Render or Generate Final.", "muted")
        self.view_state.setWordWrap(True)
        mid_layout.addWidget(self.view_state)
        self.viewer = MeshViewer(middle)
        mid_layout.addWidget(self.viewer, 1)
        self.model_color_control = ModelColorControl()
        self.viewer.set_model_color(self.model_color_control.color)
        self.model_color_control.color_changed.connect(self.viewer.set_model_color)
        mid_layout.addWidget(self.model_color_control)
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
        self.workspace_stack = QStackedWidget()
        self.workspace_stack.addWidget(middle)
        batch_panel, batch_layout = panel()
        batch_panel.setMinimumWidth(440)
        batch_layout.addWidget(section_header('02', 'Batch Workspace'))
        self.batch_dashboard = BatchDashboard()
        self.batch_dashboard.refresh_button.clicked.connect(self.refresh_batch_list)
        batch_layout.addWidget(self.batch_dashboard, 1)
        self.workspace_stack.addWidget(batch_panel)
        splitter.addWidget(self.workspace_stack)

        right, right_layout = panel()
        right.setMinimumWidth(280)
        right.setMaximumWidth(330)
        right_layout.addWidget(section_header("03", "Results"))
        self.metric_guide_button = button('변수 설명 · Metric Guide', lambda: show_metric_guide(self))
        self.metric_guide_button.setToolTip('추가 분석 변수의 의미·단위·해석과 공통 계산 조건을 검색합니다. 지표 위에 마우스를 올려도 설명을 볼 수 있습니다.')
        right_layout.addWidget(self.metric_guide_button)
        self.result_badge = label("No result yet.", "eyebrow")
        self.result_badge.setWordWrap(True)
        right_layout.addWidget(self.result_badge)
        self.single_results = QWidget()
        single_results_layout = QVBoxLayout(self.single_results)
        single_results_layout.setContentsMargins(0, 0, 0, 0)
        self.metrics = {}
        for key, title in [("rd", "Achieved Relative Density · Core Voxels"), ("volume", "Mesh Volume"), ("area", "Surface Area"), ("faces", "Triangle Count")]:
            single_results_layout.addWidget(label(title, "muted"))
            self.metrics[key] = label("—", "metric")
            single_results_layout.addWidget(self.metrics[key])
        self.validation_label = label("Awaiting mesh validation", "muted")
        self.validation_label.setWordWrap(True)
        single_results_layout.addWidget(self.validation_label)
        note = label("Relative density uses the core only. Mesh volume and area include plates and margins.", "muted")
        note.setWordWrap(True)
        single_results_layout.addWidget(note)
        self.morphology_results = MorphologyView()
        single_results_layout.addWidget(self.morphology_results)
        results_scroll = QScrollArea()
        results_scroll.setWidgetResizable(True)
        results_body = QWidget()
        results_layout = QVBoxLayout(results_body)
        results_layout.setContentsMargins(0, 0, 8, 0)
        results_layout.addWidget(self.single_results)
        self.multiple_results = QWidget()
        multiple_layout = QVBoxLayout(self.multiple_results)
        multiple_layout.setContentsMargins(0, 0, 0, 0)
        note = label('Select results to record in each input row of variable.xlsx.', 'muted')
        note.setWordWrap(True)
        multiple_layout.addWidget(note)
        self.result_options = {}
        for key, title in RESULT_FIELDS:
            option = QCheckBox(title)
            if key in METRIC_HELP:
                option.setToolTip(METRIC_HELP[key])
            option.setChecked(key in DEFAULT_RESULTS)
            option.toggled.connect(self.sync_result_state)
            multiple_layout.addWidget(option)
            self.result_options[key] = option
        note = label('Export STL: save files + record results\nExport Excel: calculate and record results only\nExisting files are never overwritten.', 'muted')
        note.setWordWrap(True)
        multiple_layout.addWidget(note)
        self.multiple_results.hide()
        results_layout.addWidget(self.multiple_results)
        self.build_save_options(results_layout)
        results_layout.addStretch()
        results_scroll.setWidget(results_body)
        right_layout.addWidget(results_scroll, 1)
        self.export_button = button("Export STL", self.export_stl, True)
        self.excel_button = button("Export Excel", self.export_excel)
        self.export_button.setEnabled(False)
        self.excel_button.setEnabled(False)
        right_layout.addWidget(self.export_button)
        right_layout.addWidget(self.excel_button)
        splitter.addWidget(right)
        splitter.setSizes([400, 700, 260])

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

    def build_multiple_panel(self):
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 0, 0, 0)
        note = label('Select variables to vary. Unselected variables use the default settings.', 'muted')
        note.setWordWrap(True)
        layout.addWidget(note)
        selector_row = QHBoxLayout()
        self.variable_selector = FormComboBox()
        for key, title, _, _ in VARIABLES:
            self.variable_selector.addItem(title, key)
        selector_row.addWidget(self.variable_selector, 1)
        selector_row.addWidget(button('Add', self.add_multiple_variable))
        layout.addLayout(selector_row)
        self.multiple_form = QFormLayout()
        self.multiple_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(self.multiple_form)
        hint = label('Values: 20, 30, 40\nrange(start, step, end), including end\nExample: range(20, 10, 40) → 20, 30, 40', 'muted')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.combination_label = label('Select at least one variable.', 'muted')
        self.combination_label.setWordWrap(True)
        layout.addWidget(self.combination_label)
        self.append_button = button('Add to variable.xlsx', self.append_multiple, True)
        self.append_button.setEnabled(False)
        layout.addWidget(self.append_button)
        layout.addWidget(button('Reset variable.xlsx', self.reset_multiple))
        note = label('Existing rows are kept when adding. Blank cells use defaults. Choose results and export on the right.', 'muted')
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        self.settings_stack.addWidget(container)

    def build_save_options(self, layout):
        self.save_options = QWidget()
        body = QVBoxLayout(self.save_options)
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(label('STL Save Folder', 'section'))
        row = QHBoxLayout()
        self.save_folder = QLineEdit()
        self.save_folder.setPlaceholderText('Choose an STL save folder')
        self.save_folder.setToolTip('Destination folder for this STL export.')
        self.save_folder.textChanged.connect(self.update_filename_preview)
        row.addWidget(self.save_folder, 1)
        browse = button('…', self.browse_save_folder)
        browse.setFixedWidth(30)
        browse.setStyleSheet('padding: 0px;')
        browse.setToolTip('Choose folder')
        row.addWidget(browse)
        body.addLayout(row)
        self.auto_name = QCheckBox('Auto File Name')
        self.auto_name.setChecked(True)
        self.auto_name.setToolTip('tpms1.stl, tpms2.stl, …; numbering continues after existing files.')
        body.addWidget(self.auto_name)
        self.name_template = QLineEdit('[Cell Size (mm)]([Target Relative Density (%)])')
        self.name_template.setEnabled(False)
        self.name_template.textChanged.connect(self.update_filename_preview)
        body.addWidget(self.name_template)
        row = QHBoxLayout()
        self.name_variable = FormComboBox()
        for key, title in NAME_FIELDS:
            self.name_variable.addItem(title, key)
        self.insert_name_button = button('Insert', self.insert_name_variable)
        self.insert_name_button.setToolTip('Insert the selected variable at the text cursor; no exact typing needed.')
        self.name_variable.setEnabled(False)
        self.insert_name_button.setEnabled(False)
        row.addWidget(self.name_variable, 1)
        row.addWidget(self.insert_name_button)
        body.addLayout(row)
        self.filename_preview = label('', 'muted')
        self.filename_preview.setWordWrap(True)
        body.addWidget(self.filename_preview)
        self.auto_name.toggled.connect(self.naming_mode_changed)
        layout.addWidget(self.save_options)
        self.update_filename_preview()

    def browse_save_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'STL Save Folder', self.save_folder.text())
        if folder:
            self.save_folder.setText(folder)

    def naming_mode_changed(self, auto):
        for control in (self.name_template, self.name_variable, self.insert_name_button):
            control.setEnabled(not auto)
        self.update_filename_preview()

    def insert_name_variable(self):
        self.name_template.insert(f'[{self.name_variable.currentText()}]')
        self.name_template.setFocus()

    def filename_options(self):
        folder = self.save_folder.text().strip()
        if not folder:
            raise ValueError('Choose an STL save folder.')
        return {'directory': str(Path(folder).expanduser().resolve()), 'auto': self.auto_name.isChecked(),
                'template': self.name_template.text()}

    def update_filename_preview(self):
        if not hasattr(self, 'filename_preview'):
            return
        try:
            options = self.filename_options()
            values = self.multiple_rows()[0] if self.multiple_mode.isChecked() and self.multiple_fields else asdict(self.design())
            name = NameAllocator(options['directory']).allocate(values, options['auto'], options['template'])
            self.filename_preview.setText(f'Example: {name.name}')
        except (OSError, ValueError) as error:
            self.filename_preview.setText(str(error))

    def add_multiple_variable(self):
        key = self.variable_selector.currentData()
        if key in self.multiple_fields:
            self.multiple_fields[key][0].setFocus()
            return
        _, title, _, hint = next(item for item in VARIABLES if item[0] == key)
        field = QLineEdit()
        field.setPlaceholderText(hint)
        field.setToolTip(hint)
        field.textChanged.connect(self.update_combinations)
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(field, 1)
        remove = button('×', lambda: self.remove_multiple_variable(key))
        remove.setToolTip('Remove variable')
        remove.setFixedWidth(26)
        remove.setStyleSheet('padding: 0px; font-size: 18px;')
        row.addWidget(remove)
        self.multiple_form.addRow(title, row_widget)
        self.multiple_fields[key] = (field, row_widget)
        field.setFocus()
        self.update_combinations()

    def remove_multiple_variable(self, key):
        _, row_widget = self.multiple_fields.pop(key)
        self.multiple_form.removeRow(row_widget)
        self.update_combinations()

    def multiple_rows(self):
        return combination_rows({key: field.text() for key, (field, _) in self.multiple_fields.items()})

    def update_combinations(self):
        try:
            rows = self.multiple_rows()
            self.combination_label.setText(f'{len(rows):,} combinations will be appended.')
            self.append_button.setEnabled(not self.jobs.busy)
        except ValueError as error:
            self.combination_label.setText(str(error))
            self.append_button.setEnabled(False)
        self.update_filename_preview()

    def mode_changed(self, multiple):
        self.settings_stack.setCurrentIndex(1 if multiple else 0)
        self.workspace_stack.setCurrentIndex(1 if multiple else 0)
        if multiple:
            self.refresh_batch_list()
        self.preview_button.setVisible(not multiple)
        self.generate_button.setVisible(not multiple)
        self.single_results.setVisible(not multiple)
        self.multiple_results.setVisible(multiple)
        if multiple:
            self.view_state.setText('Choose results on the right, then export the saved Excel rows.')
        elif self.report is None:
            self.view_state.setText('Set your parameters, then click Render or Generate Final.')
        self.export_button.setToolTip('Generate STL files and record the selected results in variable.xlsx.' if multiple else '')
        self.excel_button.setToolTip('Calculate and record selected results without saving STL files.' if multiple else '')
        self.open_button.setEnabled(not multiple and not self.jobs.busy)
        self.save_button.setEnabled(not multiple and not self.jobs.busy)
        self.sync_result_state()
        self.update_filename_preview()

    def append_multiple(self):
        try:
            count = append_rows(self.variable_path, self.multiple_rows())
            self.refresh_batch_list()
            self.status.setText(f'Added {count:,} combinations to variable.xlsx. Generate when ready.')
            QMessageBox.information(self, 'Added to variable.xlsx',
                                    f'{count:,} combinations were added successfully.\n\nChoose results on the right, then click Export STL or Export Excel.')
        except (OSError, ValueError) as error:
            if not self.warn_excel_lock(error):
                QMessageBox.warning(self, 'Excel Update Failed', f'{error}\n\nIf the file is open in Excel, close it and try again.')

    def reset_multiple(self):
        answer = QMessageBox.question(self, 'Reset variable.xlsx',
                                      'Delete all variable names and values from variable.xlsx? Generated STL files will be kept.',
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            reset_rows(self.variable_path)
            self.refresh_batch_list()
            self.status.setText('variable.xlsx reset. All variable names and values cleared.')
            QMessageBox.information(self, 'variable.xlsx Reset',
                                    'variable.xlsx was reset successfully. All variable names and values have been cleared.')
        except (OSError, ValueError) as error:
            if not self.warn_excel_lock(error):
                QMessageBox.warning(self, 'Excel Reset Failed', f'{error}\n\nClose the file in Excel and try again.')

    def warn_excel_lock(self, error):
        if 'Close this workbook in Excel' not in str(error):
            return False
        QMessageBox.warning(self, 'Close Excel File',
                            'Please close variable.xlsx in Excel, then try again.\n\n'
                            'Calculation results cannot be written while the workbook is open.\n'
                            'If it is already closed, check that the file is not read-only and the folder is writable.')
        return True

    def on_batch_complete(self):
        self.batch_dashboard.finish()
        self.status.setText('Multiple export complete. Selected results recorded in variable.xlsx. See the Activity Log.')
        self.progress.setValue(1)

    def selected_results(self):
        return [key for key, option in self.result_options.items() if option.isChecked()]

    def refresh_batch_list(self):
        if not self.jobs.busy:
            self.batch_dashboard.preview(self.variable_path)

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
        values = {key: control.currentData() if isinstance(control, QComboBox) else
                  control.isChecked() if isinstance(control, QCheckBox) else control.value()
                  for key, control in self.controls.items()}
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
            elif isinstance(control, QCheckBox):
                control.setChecked(value)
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
        self.update_filename_preview()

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
        self.image_button.setEnabled(self.mesh is not None and not self.jobs.busy)
        if hasattr(self, 'multiple_mode') and self.multiple_mode.isChecked():
            self.result_badge.setText('Multiple · Select calculation results')
            ready = not self.jobs.busy and any(option.isChecked() for option in self.result_options.values())
            self.export_button.setEnabled(ready)
            self.excel_button.setEnabled(ready)
            return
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
        else:
            self.result_badge.setText('No result yet.')
        ready = bool(current and self.report and not self.report["preview"] and not self.jobs.busy and self.single_mode.isChecked())
        self.export_button.setEnabled(ready)
        self.excel_button.setEnabled(ready)

    def preset_changed(self, index):
        if index == 0:
            return
        design = [Design(), Design(tpms="d", rd=0.25), Design(kind="strut", nx=2, ny=2, nz=3)][index - 1]
        self.apply_design(design)
        self.dirty = True
        self.presets.setCurrentIndex(0)

    def generate(self, preview):
        try:
            if self.multiple_mode.isChecked():
                self.logs.clear()
                self.logs.show()
                self.phase = 'Exporting STL files and recording results'
                self.started = time.monotonic()
                self.jobs.start_batch(self.variable_path, metrics=self.selected_results(), save_stl=True, naming=self.filename_options())
                return
            design = self.design()
            design.for_job(preview)
            if design.tpms == "custom" and not self.validate_formula(show_success=False):
                return
            self.logs.clear()
            self.phase = "Generating preview" if preview else "Generating final mesh"
            self.started = time.monotonic()
            self.jobs.start(design, preview)
        except (ValueError, RuntimeError, OSError) as error:
            if not self.warn_excel_lock(error):
                QMessageBox.warning(self, "Check Settings", str(error))

    def set_busy(self, busy):
        for widget in (self.settings_stack, self.single_mode, self.multiple_mode, self.generate_button, self.preview_button):
            widget.setEnabled(not busy)
        self.open_button.setEnabled(not busy and self.single_mode.isChecked())
        self.save_button.setEnabled(not busy and self.single_mode.isChecked())
        self.multiple_results.setEnabled(not busy)
        self.save_options.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        self.progress.setRange(0, 0 if busy else 1)
        self.progress.setValue(0)
        if busy:
            if self.multiple_mode.isChecked():
                self.batch_dashboard.begin()
            self.timer.start(500)
            self.update_elapsed()
        else:
            self.timer.stop()
        self.sync_result_state()

    def update_elapsed(self):
        self.status.setText(f"{self.phase} · {time.monotonic() - self.started:.0f}s")
        if self.multiple_mode.isChecked():
            self.batch_dashboard.update_summary()

    def on_log(self, text):
        if self.multiple_mode.isChecked():
            self.batch_dashboard.consume(text)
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
            self.morphology_results.set_report(report)
            validation = report["validation"]
            intersection = ("✓ No self-intersections" if validation.get("self_intersection") is False
                            else "Self-intersections: not checked\nGenerate Final for full validation.")
            self.validation_label.setText(f"✓ Watertight · Valid volume\n{intersection}\nComponents: {validation['components']}\nRelative density error: {report['rd_abs_error'] * 100:.3f} pp")
            periodic = report.get("periodic_boundaries", {})
            matched = [axis for axis,item in periodic.items() if item["matched"]]
            periodic_text = (", ".join(matched) if matched else "not verified") if report['effective'].get('match_periodic_boundaries', False) else 'off'
            self.validation_label.setText(self.validation_label.text() + "\nPeriodic STL caps: " + periodic_text)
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

    def save_image(self):
        if self.mesh is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Workspace Image", str(self.export_directory / "tpms.png"), "PNG Image (*.png)")
        if not path:
            return
        destination = Path(path)
        if destination.suffix.lower() != ".png":
            destination = destination.with_suffix(destination.suffix + ".png")
        try:
            image = self.viewer.capture_image(self.transparent_background.isChecked())
            if not image.save(str(destination), "PNG"):
                raise OSError("Could not save the image. Check the destination and permissions.")
            self.export_directory = destination.parent
            self.status.setText(f"Image saved · {destination.name}")
        except (RuntimeError, OSError) as error:
            QMessageBox.warning(self, "Image Save Failed", str(error))

    def on_failure(self, message):
        if self.multiple_mode.isChecked():
            self.batch_dashboard.finish(error=message)
        self.status.setText("Job failed. Check the Activity Log.")
        self.logs.show()
        if not self.warn_excel_lock(message):
            QMessageBox.warning(self, "Job Failed", message)

    def on_cancelled(self):
        if self.multiple_mode.isChecked():
            self.batch_dashboard.finish('Cancelled')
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
        if self.multiple_mode.isChecked():
            self.generate(False)
            return
        try:
            options = self.filename_options()
            destination = NameAllocator(options['directory']).allocate(asdict(self.design()), options['auto'], options['template'])
            destination.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".tpms-", suffix=".tmp", dir=destination.parent)
            os.close(fd)
            try:
                shutil.copyfile(self.mesh_path, temporary)
                os.replace(temporary, destination)
            finally:
                Path(temporary).unlink(missing_ok=True)
            self.export_directory = destination.parent
            self.status.setText(f"STL exported · {destination}")
            self.update_filename_preview()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "STL Export Failed", str(error))

    def export_excel(self):
        if not self.excel_button.isEnabled():
            return
        if self.multiple_mode.isChecked():
            try:
                self.logs.clear()
                self.logs.show()
                self.phase = 'Calculating and recording Excel results'
                self.started = time.monotonic()
                self.jobs.start_batch(self.variable_path, metrics=self.selected_results(), save_stl=False)
            except (ValueError, RuntimeError, OSError) as error:
                if not self.warn_excel_lock(error):
                    QMessageBox.warning(self, 'Excel Export Failed', str(error))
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
            from variable_names import public_inputs
            for_public = public_inputs(self.report["effective"])
            # Export public settings once, retaining the worker engine keys internally.
            for key, value in for_public.items():
                settings.append([key, value])
                if key == "target_relative_density":
                    settings.cell(settings.max_row, 2).number_format = "0.00%"
            metrics = book.create_sheet("Results")
            metrics.append(["Property", "Value"])
            from variable_names import public_results
            for key, value in public_results(self.report).items():
                if key in ('pore_diameter_histogram', 'gaussian_curvature_histogram', 'pore_networks', 'analysis_metadata'):
                    continue
                if not isinstance(value, (list, dict)):
                    metrics.append([key, value])
                    if key in ("target_relative_density", "achieved_relative_density", "mesh_volume_ratio"):
                        metrics.cell(metrics.max_row, 2).number_format = "0.00%"
            from morphology import add_analysis_sheets
            add_analysis_sheets(book, self.report)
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
