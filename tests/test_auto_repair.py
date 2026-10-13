import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import trimesh
from mesh_validation import (_separated_by_exact_axes, _separated_by_triangle_plane,
                             inspect_mesh, validate_and_repair_mesh, export_validated_stl)


class AutoRepairTests(unittest.TestCase):
    def test_gyroid25_skew_slivers_are_provably_disjoint(self):
        a = np.array([[-1.3672423362731934,-1.5234375,2.9296875],
                      [-1.3671875,-1.5234375,2.9297075271606445],
                      [-1.4453125,-1.5685373544692993,2.9296875]])
        b = np.array([[-1.3671875,-1.4453125,2.8800649642944336],
                      [-1.3671875,-1.5234014987945557,2.9296875],
                      [-1.4453125,-1.5234375,2.898739814758301]])
        self.assertFalse(_separated_by_triangle_plane(a,b))
        self.assertTrue(_separated_by_exact_axes(a,b))
        self.assertTrue(_separated_by_exact_axes(a.astype(np.float32),b.astype(np.float32)))

    def test_exact_axes_retain_contacts_coplanar_overlap_and_crossings(self):
        a = np.array([[0,0,0],[1,0,0],[0,1,0]],dtype=float)
        for b in (a.copy(), np.array([[.2,.2,0],[.3,.2,0],[.2,.3,0]]),
                  np.array([[1,0,0],[2,0,0],[1,1,0]]),
                  np.array([[.2,.2,-1],[.2,.2,1],[.5,.5,1]])):
            self.assertFalse(_separated_by_exact_axes(a,b))
        self.assertTrue(_separated_by_exact_axes(a,a+[2,0,0]))
        self.assertTrue(_separated_by_exact_axes(a,a+[0,0,1e-20]))

    @staticmethod
    def folded_mesh():
        mesh = trimesh.creation.icosphere(subdivisions=2)
        mesh.vertices[42] = mesh.vertices[0]-1e-5*(mesh.vertices[42]-mesh.vertices[0])
        return mesh

    def test_actual_local_fold_is_repaired_and_exported(self):
        mesh = self.folded_mesh()
        original = inspect_mesh(mesh)
        self.assertTrue(original.self_intersection)
        self.assertTrue(original.watertight)
        original_vertices = mesh.vertices.copy()
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            path = Path(directory)/'repaired.stl'
            repaired,status = export_validated_stl(mesh,path)
            loaded = trimesh.load_mesh(path,process=True)
            self.assertTrue(status.valid)
            self.assertTrue(inspect_mesh(loaded).valid)
            self.assertEqual(len(repaired.faces),len(mesh.faces)-2)
            np.testing.assert_array_equal(loaded.bounds,mesh.bounds)
            self.assertLess(abs(loaded.volume-mesh.volume)/mesh.volume,1e-6)
            self.assertEqual(repaired.metadata['automatic_repair']['edges'],1)
        np.testing.assert_array_equal(mesh.vertices,original_vertices)

    def test_unsafe_candidate_is_discarded(self):
        mesh = self.folded_mesh()
        bad = trimesh.creation.box(extents=[4,4,4])
        bad.metadata['automatic_repair'] = {'edges':1}
        with patch('mesh_validation._collapse_short_intersection_edges',return_value=bad):
            repaired,status = validate_and_repair_mesh(mesh)
        self.assertIs(repaired,mesh)
        self.assertFalse(status.valid)

    def test_unsaved_generation_repairs_before_regenerating(self):
        from mesh_validation import generate_validated_mesh
        from unittest.mock import Mock
        mesh = self.folded_mesh()
        build = Mock(side_effect=lambda *_: (mesh.copy(), inspect_mesh(mesh, check_self_intersection=False)))
        repaired,status = generate_validated_mesh(build, [(0,), (1,)], mesh.bounds)
        self.assertTrue(status.valid)
        self.assertEqual(build.call_count,1)
        self.assertEqual(len(repaired.faces),len(mesh.faces)-2)

    def test_pinned_defect_is_not_moved(self):
        mesh = self.folded_mesh()
        # Put both short-edge endpoints on protected physical planes.
        bounds = mesh.bounds.copy()
        bounds[0,0] = mesh.vertices[0,0]
        bounds[1,0] = mesh.vertices[42,0]
        mesh.metadata['clip_bounds'] = bounds.tolist()
        repaired,status = validate_and_repair_mesh(mesh)
        self.assertIs(repaired,mesh)
        self.assertFalse(status.valid)
