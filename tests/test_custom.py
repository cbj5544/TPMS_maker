from dataclasses import asdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton, QScrollArea

from studio.formula import DEFAULT_EXPRESSION, FormulaError, engine_function, evaluate, parse_expression, validate_surface
from studio.model import Design, load_project, save_project
from studio.window import Studio


class FormulaTests(unittest.TestCase):
    def test_matches_builtin_gyroid(self):
        import sheet
        grid = np.meshgrid(*[np.linspace(-0.5, 0.5, 16, endpoint=False, dtype=np.float32)]*3, indexing="ij")
        np.testing.assert_allclose(engine_function(DEFAULT_EXPRESSION)(*grid), sheet.f_gyroid(*grid), atol=1e-6)

    def test_rejects_code_and_excessive_expressions(self):
        for expression in ("__import__('os')", "np.sin(x)", "x.__class__", "[x for x in y]", "sin(x, y)", "open(x)", "x**x", "x**9999", "'text'", "x; y", "x"*1025, "9"*900):
            with self.subTest(expression=expression), self.assertRaises(FormulaError):
                parse_expression(expression)

    def test_reports_invalid_numeric_surfaces(self):
        cases = {"sin(": "syntax", "5": "constant", "0": "constant", "x*x+y*y+z*z+1": "zero crossing", "1/(x-x)": "undefined", "sqrt(x)": "undefined", "log(x)": "undefined", "exp(10000)+sin(x)": "undefined"}
        for expression, message in cases.items():
            with self.subTest(expression=expression), self.assertRaisesRegex(FormulaError, message):
                validate_surface(expression)

    def test_equation_power_and_periodicity(self):
        self.assertEqual(validate_surface(DEFAULT_EXPRESSION + " = 0"), [])
        self.assertTrue(validate_surface("x"))
        np.testing.assert_array_equal(evaluate("x^2 - 1", np.array([-2, 0, 2]), 0, 0), [3, -1, 3])

    def test_custom_roundtrip_and_old_solid_migration(self):
        design = Design(tpms="custom", kind="strut", custom_expression="cos(x)+cos(y)+cos(z)")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "custom.tpms.json"
            save_project(path, design)
            self.assertEqual(load_project(path), design)
        self.assertEqual(Design.from_dict({"kind": "solid"}).kind, "strut")
        self.assertNotIn("--custom_expression", design.engine_args("test.stl"))


class CustomUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = Studio()
        self.window.resize(1200, 760)
        self.window.show()
        QTest.qWait(60)

    def tearDown(self):
        self.window.dirty = False
        self.window.close()

    def test_wheel_scrolls_form_without_editing_focused_controls(self):
        window = self.window
        window.advanced.show()
        self.app.processEvents()
        scroll = window.findChild(QScrollArea, 'designSettingsScroll')
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        for control in (window.controls["cell"], window.controls["nx"], window.controls["tpms"], window.presets):
            scroll.verticalScrollBar().setValue(0)
            control.setFocus()
            before = window.design()
            event = QWheelEvent(QPointF(5, 5), QPointF(control.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(control, event)
            self.assertEqual(window.design(), before)
            self.assertGreater(scroll.verticalScrollBar().value(), 0)

    def test_custom_ui_errors_and_stale_result(self):
        window = self.window
        window.controls["tpms"].setCurrentIndex(window.controls["tpms"].findData("custom"))
        self.assertTrue(window.custom_panel.isVisible())
        window.report = {"requested": asdict(window.design()), "preview": False, "effective": asdict(window.design())}
        window.sync_result_state()
        self.assertTrue(window.export_button.isEnabled())
        window.expression.setText("cos(x)+cos(y)+cos(z)")
        self.assertFalse(window.export_button.isEnabled())
        window.expression.setText("5")
        with patch.object(QMessageBox, "warning") as warning, patch.object(window.jobs, "start") as start:
            window.generate(True)
            start.assert_not_called()
            self.assertIn("constant", warning.call_args.args[2])
        window.expression.setText(DEFAULT_EXPRESSION)
        validate = next(b for b in window.findChildren(QPushButton) if b.text() == "Validate Formula")
        with patch.object(QMessageBox, "information") as info:
            validate.click()
            info.assert_called_once()

    def test_english_excel_exports_strut_and_formula(self):
        from openpyxl import load_workbook
        design = Design(tpms="custom", kind="strut")
        self.window.apply_design(design)
        self.window.report = {"requested": asdict(design), "effective": asdict(design), "preview": False, "validation": {"valid": True}}
        self.window.sync_result_state()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "custom.xlsx"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), patch.object(QMessageBox, "warning") as warning:
                self.window.export_excel()
                warning.assert_not_called()
            workbook = load_workbook(path, read_only=True)
            try:
                self.assertEqual(workbook.sheetnames, ["Design Settings", "Results", "Mesh Validation"])
                rows = dict(workbook["Design Settings"].iter_rows(min_row=2, values_only=True))
                self.assertEqual(rows["structure_type"], "strut")
                self.assertEqual(rows["custom_expression"], DEFAULT_EXPRESSION)
            finally:
                workbook.close()
