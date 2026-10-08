"""Desktop regression tests; requires a desktop OpenGL context."""
import unittest
from unittest.mock import patch
import numpy as np
import trimesh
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
