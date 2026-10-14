"""Regression coverage for settings, geometry clipping and engine integration."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
from studio.model import Design, load_project, save_project
from studio.viewer import clip_triangles


class DesignTests(unittest.TestCase):
    def test_project_roundtrip_with_plates(self):
        design = Design(tpms="d", kind="strut", rd=0.3, plate_top=0.6, plate_top_overlap=0.2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "한글 설정.tpms.json"
            save_project(path, design)
            self.assertEqual(load_project(path), design)

    def test_invalid_projects_fail_before_generation(self):
        for values in ({"rd": float("nan")}, {"nx": 2.5}, {"cell": 0}, {"faces": 15}, {"plate_top_overlap": 1}, {"kind": "oops"}, {"nx": True}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                Design.from_dict(values)

    def test_preview_reduces_cost_without_mutating_settings(self):
        design = Design(res=128, smooth=2, faces=5000)
        preview = design.for_job(True)
        self.assertLessEqual(preview.res, 32)
        self.assertEqual((preview.smooth, preview.faces), (0, 0))
        self.assertEqual(design.res, 128)
        self.assertEqual(preview.rd, design.rd)

    def test_grid_guard_accounts_for_plates_and_margins(self):
        for design in (Design(nx=12, ny=12, nz=12, res=192), Design(cell=0.1, plate_top=100), Design(cell=0.1, margin=100)):
            with self.subTest(design=design), self.assertRaises(ValueError):
                design.for_job(False)

    def test_sheet_arguments_do_not_include_solid_side(self):
        self.assertNotIn("--side", Design().engine_args("a.stl"))
        self.assertIn("--side", Design(kind="strut").engine_args("a.stl"))

    def test_thin_sheet_between_samples_is_recovered_before_absolute_value(self):
        from sheet import refine_sheet_sampling
        # Both coarse endpoints are outside a sheet centered at x=0.
        sdf = np.broadcast_to(np.array([-1., 1.], dtype=np.float32)[:, None, None], (2, 2, 2)).copy()
        self.assertFalse(np.any(np.abs(sdf) - .5 < 0))
        refined, spacing, factor = refine_sheet_sampling(sdf, (1., 1., 1.), 1.)
        self.assertTrue(np.any(np.abs(refined) - .5 < 0))
        np.testing.assert_allclose(refined[0, ::factor, ::factor], sdf[0])
        np.testing.assert_allclose(refined[-1, ::factor, ::factor], sdf[-1])
        np.testing.assert_allclose((np.array(refined.shape) - 1) * spacing, [1, 1, 1])
        limited, _, _ = refine_sheet_sampling(sdf, (1., 1., 1.), 1., max_samples=8)
        self.assertIs(limited, sdf)

    def test_clip_interpolates_without_changing_input(self):
        original = np.array([[[0., 0., -1.], [1., 0., 1.], [0., 1., 1.]], [[0., 0., 1.], [1., 0., -1.], [0., 1., -1.]]])
        copy = original.copy()
        clipped = clip_triangles(original, 0)
        self.assertEqual(len(clipped), 3)
        self.assertTrue(np.all(clipped[:, :, 2] <= 0))
        np.testing.assert_array_equal(original, copy)
        np.testing.assert_allclose(clipped[0], [[0, 0, -1], [0.5, 0, 0], [0, 0.5, 0]])


if __name__ == "__main__":
    unittest.main()
