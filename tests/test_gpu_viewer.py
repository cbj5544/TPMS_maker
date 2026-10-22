"""Desktop regression tests; requires a desktop OpenGL context."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
import trimesh
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from studio.window import Studio
from studio.gpu_viewer import MeshViewer


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_startup_waits_for_user(self):
        window = Studio()
        try:
            with patch.object(window.jobs, "start") as start:
                window.show()
                QTest.qWait(600)
                start.assert_not_called()
            self.assertIsNone(window.report)
            self.assertIsNone(window.viewer.bounds)
            self.assertFalse(window.jobs.busy)
            self.assertFalse(window.export_button.isEnabled())
        finally:
            window.dirty = False
            window.close()

    def test_drag_rotation_is_reversed_and_pan_is_unchanged(self):
        from unittest.mock import Mock
        view = MeshViewer()
        try:
            view._last_position = QPointF(20, 20)
            event = Mock()
            event.position.return_value = QPointF(30, 40)
            event.modifiers.return_value = Qt.KeyboardModifier.NoModifier
            event.buttons.return_value = Qt.MouseButton.LeftButton
            view.mouseMoveEvent(event)
            self.assertAlmostEqual(view.yaw, -0.79)
            self.assertAlmostEqual(view.pitch, 0.37)
            event.modifiers.return_value = Qt.KeyboardModifier.ShiftModifier
            event.position.return_value = QPointF(35, 45)
            view.mouseMoveEvent(event)
            np.testing.assert_array_equal(view.pan, [5, 5])
        finally:
            view.shutdown()
            view.close()

    def test_save_png_preserves_alpha_and_view_state(self):
        window = Studio()
        window.show()
        QTest.qWait(200)
        try:
            view = window.viewer
            if not view.isValid():
                self.skipTest("No desktop OpenGL context")
            window.mesh = trimesh.creation.icosphere(subdivisions=2)
            window.refresh_mesh(reset=True)
            view.yaw += .3
            view.set_options(True, .5)
            QTest.qWait(50)
            camera = (view.yaw, view.pitch, view.zoom, view.pan.copy())
            opaque = view.capture_image(False)
            transparent = view.capture_image(True)
            self.assertEqual(opaque.pixelColor(0, 0).alpha(), 255)
            self.assertEqual(transparent.pixelColor(0, 0).alpha(), 0)
            self.assertTrue(transparent.hasAlphaChannel())
            self.assertTrue(any(transparent.pixelColor(x, y).alpha() == 255
                                for x in range(100, transparent.width(), 16)
                                for y in range(100, transparent.height(), 16)))
            self.assertFalse(view._transparent_export)
            self.assertEqual((view.yaw, view.pitch, view.zoom), camera[:3])
            np.testing.assert_array_equal(view.pan, camera[3])
            self.assertEqual(view.upload_count, 1)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / '투명 이미지.png'
                window.transparent_background.setChecked(True)
                with patch('studio.window.QFileDialog.getSaveFileName', return_value=(str(path), 'PNG')):
                    window.save_image()
                saved = QImage(str(path))
                self.assertFalse(saved.isNull())
                self.assertEqual(saved.pixelColor(0, 0).alpha(), 0)
        finally:
            window.dirty = False
            window.close()

    def test_plane_buttons_render_correct_box_projections(self):
        window = Studio()
        window.show()
        QTest.qWait(150)
        try:
            view = window.viewer
            if not view.isValid():
                self.skipTest("No desktop OpenGL context")
            mesh = trimesh.creation.box(extents=[2, 3, 5])
            window.mesh = mesh
            window.refresh_mesh(reset=True)
            for plane, expected in (("XY", 2 / 3), ("XZ", 2 / 5), ("YZ", 3 / 5)):
                view.pan[:] = [20, 30]
                view.zoom = 2
                QTest.mouseClick(window.plane_buttons[plane], Qt.MouseButton.LeftButton)
                QTest.qWait(30)
                image = view.capture_image()
                # Overlay coordinates are logical Qt pixels; framebuffer pixels
                # scale with the Windows display DPI (e.g. 200%).
                display_scale = image.width() / view.width()
                pixels = [(x, y) for x in range(0, image.width(), 3)
                          for y in range(0, image.height() - int(30*display_scale), 3)
                          if not (x < 110*display_scale and y < 100*display_scale)
                          and (c := image.pixelColor(x, y)).green() > c.red() * 1.4
                          and c.green() > c.blue() * 1.05]
                self.assertTrue(pixels)
                x, y = np.array(pixels).T
                self.assertAlmostEqual(float(np.ptp(x) / np.ptp(y)), expected, delta=.04)
                np.testing.assert_array_equal(view.pan, [0, 0])
                self.assertEqual(view.zoom, 1.45)
            self.assertEqual(view.upload_count, 1)
            window.reset_view()
            self.assertAlmostEqual(view.yaw, -.7)
            self.assertAlmostEqual(view.pitch, .55)
            np.testing.assert_array_equal(mesh.extents, [2, 3, 5])
        finally:
            window.dirty = False
            window.close()

    def test_camera_and_clip_reuse_gpu_buffer(self):
        view = MeshViewer()
        view.resize(640, 480)
        view.show()
        QTest.qWait(150)
        try:
            if not view.isValid():
                self.skipTest("No desktop OpenGL context")
            self.assertIsNone(view._error)
            mesh = trimesh.creation.icosphere(subdivisions=3)
            original = mesh.vertices.copy()
            view.set_mesh(mesh)
            QTest.qWait(50)
            full = view.grabFramebuffer()
            green_pixels = sum(
                1 for x in range(0, full.width(), 8) for y in range(0, full.height(), 8)
                if (color := full.pixelColor(x, y)).green() > color.blue() * 1.05
                and color.green() > color.red() * 1.4
            )
            self.assertGreater(green_pixels, 100, "GPU must draw the actual mesh")
            self.assertEqual(view.upload_count, 1)
            for i in range(8):
                view.yaw += 0.1
                view.request_render()
                self.app.processEvents()
            view.set_options(True, 0.5)
            self.app.processEvents()
            cut = view.grabFramebuffer()
            self.assertNotEqual(full, cut)
            self.assertEqual(view.upload_count, 1)
            np.testing.assert_array_equal(mesh.vertices, original)
            self.assertIsNone(view._error)
            view.makeCurrent()
            self.assertEqual(view.context().functions().glGetError(), 0)
            view.doneCurrent()
        finally:
            view.shutdown()
            view.close()


if __name__ == "__main__":
    unittest.main()
