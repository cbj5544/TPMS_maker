"""Render skips exact intersections; final export retains strict checks."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
import trimesh
from mesh_validation import inspect_mesh, postprocess_mesh, export_validated_stl


class ValidationModesTests(unittest.TestCase):
    def test_exact_separation_rejects_near_coplanar_false_positive(self):
        from mesh_validation import _separated_by_triangle_plane
        a = np.array([[-2.265625, -.22600388526916504, -4.921875],
                      [-2.265625, -.078125, -4.773996353149414],
                      [-2.273996114730835, -.078125, -4.765625]])
        b = np.array([[-2.421875, -.234375, -4.773996353149414],
                      [-2.273996114730835, -.234375, -4.921875],
                      [-2.421875, -.22600388526916504, -4.765625]])
        self.assertTrue(_separated_by_triangle_plane(a, b))
        self.assertTrue(_separated_by_triangle_plane(a / 2, b / 2))

    def test_exact_separation_keeps_crossings_contacts_and_coplanar_overlap(self):
        from mesh_validation import _separated_by_triangle_plane
        a = np.array([[0,0,0], [1,0,0], [0,1,0]], dtype=float)
        for b in (a.copy(), np.array([[.2,.2,0],[2,3,1],[3,2,1]]),
                  np.array([[.2,.2,-1],[.2,.2,1],[.5,.5,1]])):
            self.assertFalse(_separated_by_triangle_plane(a, b))
        b = a.copy()
        b[:, 2] = 1e-20
        self.assertTrue(_separated_by_triangle_plane(a, b))

    def test_strict_export_still_blocks_actual_crossing_solids(self):
        first = trimesh.creation.box()
        second = trimesh.creation.box()
        second.apply_translation([.25, .25, .25])
        crossing = trimesh.util.concatenate([first, second])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'crossing.stl'
            with self.assertRaisesRegex(RuntimeError, 'self-intersecting'):
                export_validated_stl(crossing, path)
            self.assertFalse(path.exists())
            self.assertFalse(list(Path(directory).glob('*.tmp.stl')))

    def test_engine_runs_exact_check_only_on_saved_final_stl(self):
        import contextlib,io,solid
        from studio.model import Design
        with tempfile.TemporaryDirectory() as directory,contextlib.redirect_stdout(io.StringIO()):
            with patch("mesh_validation.inspect_mesh",wraps=inspect_mesh) as checks:
                status=[]
                solid.main(Design(kind='strut',nx=1,ny=1,nz=1,res=16,rd=.3).engine_args(Path(directory)/'final.stl'),
                           result_callback=lambda **kw:None,validation_callback=status.append)
                self.assertEqual(sum(call.kwargs.get('check_self_intersection',True) for call in checks.call_args_list),1)
                self.assertTrue(status[0].valid)
                self.assertFalse(status[0].self_intersection)

    def test_basic_check_does_not_claim_no_intersections(self):
        checker = Mock()
        checker.get_non_manifold_edges.return_value = np.empty((0, 2))
        checker.get_non_manifold_vertices.return_value = np.empty(0)
        checker.is_self_intersecting.return_value = True
        checker.get_self_intersecting_triangles.return_value = [[0, 1]]
        with patch("mesh_validation.load_open3d_optional", return_value=object()), patch("mesh_validation._to_open3d", return_value=checker):
            basic = inspect_mesh(trimesh.creation.box(), check_self_intersection=False)
            self.assertTrue(basic.valid)
            self.assertIsNone(basic.self_intersection)
            checker.is_self_intersecting.assert_not_called()
            final = inspect_mesh(trimesh.creation.box())
            self.assertFalse(final.valid)
            self.assertTrue(final.self_intersection)
            checker.is_self_intersecting.assert_not_called()
            checker.get_self_intersecting_triangles.assert_called_once()

    def test_planar_cap_separation_does_not_ignore_real_intersections(self):
        from mesh_validation import _separated_at_planar_cap
        cap=np.array([[0,0,0],[1,0,0],[0,1,0]],dtype=float)
        outside=np.array([[2,2,0],[2,3,1],[3,2,1]],dtype=float)
        touching=np.array([[.2,.2,0],[2,3,1],[3,2,1]],dtype=float)
        crossing=np.array([[.2,.2,-1],[.2,.2,1],[.5,.5,1]],dtype=float)
        self.assertTrue(_separated_at_planar_cap(cap,outside))
        self.assertFalse(_separated_at_planar_cap(cap,touching))
        self.assertFalse(_separated_at_planar_cap(cap,crossing))

    def test_basic_still_rejects_open_mesh(self):
        mesh = trimesh.creation.box()
        mesh.update_faces(np.arange(len(mesh.faces)-1))
        status = inspect_mesh(mesh, check_self_intersection=False)
        self.assertFalse(status.valid)
        self.assertFalse(status.watertight)

    def test_policy_reaches_postprocessing_and_stl_roundtrip(self):
        with patch("mesh_validation.inspect_mesh", wraps=inspect_mesh) as checks:
            mesh = postprocess_mesh(trimesh.creation.box(), 0, None, check_self_intersection=False)
            with tempfile.TemporaryDirectory() as directory:
                _, basic = export_validated_stl(mesh, Path(directory)/"basic.stl", check_self_intersection=False)
                self.assertIsNone(basic.self_intersection)
                self.assertTrue(all(c.kwargs["check_self_intersection"] is False for c in checks.call_args_list))
                checks.reset_mock()
                _, final = export_validated_stl(mesh, Path(directory)/"final.stl")
                self.assertFalse(final.self_intersection)
                self.assertTrue(final.valid)
                self.assertTrue(checks.call_args.kwargs["check_self_intersection"])
