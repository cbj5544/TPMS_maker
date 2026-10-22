"""Metric guidance and display-only model colour regression checks."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import trimesh
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QTextBrowser

from morphology import METRIC_FIELDS
from studio.appearance import DEFAULT_MODEL_COLOR, ModelColorControl, model_color
from studio.gpu_viewer import MeshViewer
from studio.metric_help import METRIC_HELP, show_metric_guide
from studio.morphology_view import MorphologyView


class AppearanceHelpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setFont(QFont('Segoe UI', 10))

    def test_every_added_metric_has_korean_help(self):
        self.assertEqual(set(METRIC_HELP), {key for key, _ in METRIC_FIELDS})
        view = MorphologyView()
        for key, (label, _) in view.values.items():
            self.assertEqual(label.toolTip(), METRIC_HELP[key])
        self.assertIn('X축', METRIC_HELP['pore_connectivity_x'])
        self.assertIn('6개', METRIC_HELP['outer_surface_area_mm2'])
        view.close()

    def test_guide_search_filters_korean_and_english(self):
        parent = MorphologyView()
        def inspect(dialog):
            search = dialog.findChild(QLineEdit)
            browser = dialog.findChild(QTextBrowser)
            self.assertIn('평균 공극 직경', browser.toPlainText())
            search.setText('thickness')
            self.assertIn('Mean Local Thickness', browser.toPlainText())
            self.assertNotIn('Mean Pore Diameter', browser.toPlainText())
            search.setText('최대 내접구')
            self.assertIn('Maximum Inscribed Sphere', browser.toPlainText())
            search.clear()
            self.assertIn('분석 복셀 크기', browser.toPlainText())
            return 0
        with patch.object(QDialog, 'exec', inspect):
            show_metric_guide(parent)
        parent.close()

    def test_color_picker_hex_reset_cancel_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory)/'appearance.ini'), QSettings.Format.IniFormat)
            with patch('studio.appearance.QSettings', return_value=settings):
                control = ModelColorControl()
                changes = []
                control.color_changed.connect(changes.append)
                self.assertEqual(control.color, DEFAULT_MODEL_COLOR)
                control.hex_input.setText('#FF8844'); control.apply_text()
                self.assertEqual(control.color, '#ff8844')
                self.assertEqual(ModelColorControl().color, '#ff8844')
                control.hex_input.setText('#zz0000'); control.apply_text()
                self.assertEqual(control.color, '#ff8844')
                with patch('studio.appearance.QColorDialog.getColor', return_value=QColor()):
                    control.choose_color()
                self.assertEqual(control.color, '#ff8844')
                with patch('studio.appearance.QColorDialog.getColor', return_value=QColor('#4477ff')):
                    control.choose_color()
                self.assertEqual(control.color, '#4477ff')
                control.reset_button.click()
                self.assertEqual(control.color, DEFAULT_MODEL_COLOR)
                self.assertEqual(changes, ['#ff8844', '#4477ff', DEFAULT_MODEL_COLOR])
                control.close()
        for value in ('red', '#123', '#12345678', '', None):
            with self.assertRaises(ValueError):
                model_color(value)

    def test_color_changes_render_and_export_without_changing_geometry_or_camera(self):
        view = MeshViewer(); view.resize(640, 480); view.show(); QTest.qWait(150)
        try:
            if not view.isValid():
                self.skipTest('No desktop OpenGL context')
            mesh = trimesh.creation.icosphere(subdivisions=2)
            vertices = mesh.vertices.copy()
            view.set_mesh(mesh); view.set_options(True, .7); QTest.qWait(50)
            mint = view.capture_image(True)
            state = (view.yaw, view.pitch, view.zoom, view.pan.copy(), view.clip, view.edges)
            uploads = view.upload_count
            view.set_model_color('#ff4422'); QTest.qWait(50)
            red = view.capture_image(True)
            self.assertNotEqual(mint, red)
            pixels = [red.pixelColor(x, y) for x in range(80, 560, 8) for y in range(80, 400, 8)]
            self.assertGreater(sum(c.alpha() > 0 and c.red() > c.green()*2 for c in pixels), 50)
            self.assertEqual(red.pixelColor(0, 0).alpha(), 0)
            self.assertEqual(view.upload_count, uploads)
            self.assertEqual((view.yaw, view.pitch, view.zoom, view.clip, view.edges),
                             (state[0], state[1], state[2], state[4], state[5]))
            np.testing.assert_array_equal(view.pan, state[3])
            np.testing.assert_array_equal(mesh.vertices, vertices)
            view.set_model_color(DEFAULT_MODEL_COLOR); QTest.qWait(50)
            self.assertEqual(view.capture_image(True), mint)
            self.assertIsNone(view._error)
        finally:
            view.shutdown(); view.close()

    def test_window_color_control_updates_view_without_dirtying_design(self):
        from studio.window import Studio
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory)/'window.ini'), QSettings.Format.IniFormat)
            with patch('studio.appearance.QSettings', return_value=settings):
                window = Studio()
                try:
                    original = window.design()
                    was_dirty = window.dirty
                    window.model_color_control.set_color('#3456ab')
                    self.assertEqual(window.viewer.model_color, '#3456ab')
                    self.assertEqual(window.design(), original)
                    self.assertEqual(window.dirty, was_dirty)
                    self.assertIn('Metric Guide', window.metric_guide_button.text())
                    self.assertTrue(window.result_options['mean_pore_diameter_mm'].toolTip())
                finally:
                    window.dirty = False
                    window.close()


if __name__ == '__main__':
    unittest.main()
