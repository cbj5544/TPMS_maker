import unittest
import contextlib
import io
from pathlib import Path
import tempfile
from itertools import product
import numpy as np
import trimesh
from domain_geometry import domain_bounds, make_grid, mesh_in_domain, inspect_periodic_boundaries


class DomainGeometryTests(unittest.TestCase):
    def test_periodic_matching_is_optional_and_defaults_off(self):
        from unittest.mock import patch
        from domain_geometry import finish_domain_mesh
        mesh = trimesh.creation.box()
        with patch('domain_geometry.match_periodic_boundaries') as match:
            result = finish_domain_mesh(mesh, mesh.bounds, 1, 0, 0, 0)
            match.assert_not_called()
            self.assertIs(result, mesh)
            self.assertEqual(mesh.metadata['periodic_axes'], [])
            finish_domain_mesh(mesh, mesh.bounds, 1, 0, 0, 0, match_periodic=True)
            match.assert_called_once()

    def test_solid_fifty_percent_exports_without_periodic_matching(self):
        import solid
        from studio.model import Design
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            path = Path(directory) / '5(50).stl'
            statuses = []
            design = Design(kind='strut', cell=5, nx=1, ny=1, nz=2, rd=.5, res=32)
            solid.main(design.engine_args(path), result_callback=lambda **kw: None, validation_callback=statuses.append)
            self.assertTrue(path.is_file())
            self.assertTrue(statuses[-1].valid)
            self.assertFalse(statuses[-1].self_intersection)
            mesh = trimesh.load_mesh(path)
            np.testing.assert_allclose(mesh.extents, [5, 5, 10], atol=1e-6)

    def test_thin_gyroid_sheet_survives_default_smoothing(self):
        import sheet
        from studio.model import Design
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            path = Path(directory) / 'thin.stl'
            statuses = []
            design = Design(nx=1, ny=1, nz=1, rd=.1, res=32)
            sheet.main(design.engine_args(path), result_callback=lambda **kw: None,
                       validation_callback=statuses.append, check_self_intersection=True)
            self.assertTrue(path.is_file())
            self.assertTrue(statuses[-1].valid)
            self.assertFalse(statuses[-1].self_intersection)
            mesh = trimesh.load_mesh(path)
            self.assertTrue(mesh.is_watertight and mesh.is_volume)
            np.testing.assert_allclose(mesh.extents, [5, 5, 5], atol=1e-6)

    def test_closed_box_has_physical_size_without_rescaling(self):
        for cell, counts, res, step in ((2.5, (2,2,4), 32, 1), (3.7, (1,2,3), 17, 2)):
            with self.subTest(cell=cell, res=res):
                x,y,z,spacing=make_grid(cell, counts, res,overscan=3)
                origin=[float(-cell*n/2-2.5*spacing[i]) for i,n in enumerate(counts)]
                mesh=mesh_in_domain(np.full(x.shape,-10,dtype=np.float32), spacing, origin,
                                    domain_bounds(cell,counts),step_size=step)
                np.testing.assert_allclose(mesh.extents,np.array(counts)*cell,atol=1e-5)
                self.assertTrue(mesh.is_watertight)
                expected_volume = float(np.prod(np.array(counts)*cell))
                self.assertAlmostEqual(abs(mesh.volume),expected_volume,places=4)
                # Exact plane clipping must retain actual sharp box corners.
                for corner in product(*zip(*domain_bounds(cell,counts))):
                    self.assertLess(np.min(np.linalg.norm(mesh.vertices-corner,axis=1)),1e-5)

    def test_gyroid_stl_dimensions_match_user_design(self):
        import sheet
        import solid
        from studio.model import Design
        with tempfile.TemporaryDirectory() as directory:
            for kind, engine in (("strut", solid), ("sheet", sheet)):
                with self.subTest(kind=kind), contextlib.redirect_stdout(io.StringIO()):
                    design = Design(kind=kind, cell=2.5, nx=2, ny=2, nz=4, rd=.2, res=32, match_periodic_boundaries=True)
                    path = Path(directory) / (kind + ".stl")
                    engine.main(design.engine_args(path), result_callback=lambda **kw: None,
                                check_self_intersection=False)
                    mesh = trimesh.load_mesh(path)
                    np.testing.assert_allclose(mesh.extents, [5, 5, 10], atol=.001, rtol=0)
                    self.assertTrue(mesh.is_watertight)
                    self.assertTrue(mesh.is_volume)
                    periodic=inspect_periodic_boundaries(mesh,mesh.bounds,(0,1,2))
                    self.assertTrue(all(item['matched'] for item in periodic.values()))
                    self.assertTrue(all(item['max_node_error_mm']==0 for item in periodic.values()))

    def test_all_builtin_surfaces_and_plates_keep_periodic_caps(self):
        import sheet,solid
        from studio.model import Design
        cases=[Design(tpms=t,kind=k,cell=2.5,nx=1,ny=1,nz=1,res=16,rd=.3,match_periodic_boundaries=True)
               for t in ('g','d','p','i','n') for k in ('strut','sheet')]
        cases.append(Design(kind='strut',cell=2.5,nx=1,ny=1,nz=2,res=16,rd=.3,plate_top=.5,plate_bottom=.4,match_periodic_boundaries=True))
        cases.append(Design(kind='strut',cell=3.7,nx=2,ny=1,nz=1,res=17,rd=.3,smooth=1,faces=5000,match_periodic_boundaries=True))
        with tempfile.TemporaryDirectory() as directory,contextlib.redirect_stdout(io.StringIO()):
            for i,d in enumerate(cases):
                with self.subTest(tpms=d.tpms,kind=d.kind,plates=d.plate_top,res=d.res):
                    path=Path(directory)/f'{i}.stl'
                    (sheet if d.kind=='sheet' else solid).main(d.engine_args(path),
                        result_callback=lambda **kw:None,check_self_intersection=False)
                    mesh=trimesh.load_mesh(path)
                    b=domain_bounds(d.cell,(d.nx,d.ny,d.nz),d.margin,d.plate_bottom,d.plate_top)
                    b-=b.mean(axis=0)
                    axes=(0,1) if d.plate_top or d.plate_bottom else (0,1,2)
                    result=inspect_periodic_boundaries(mesh,b,axes)
                    self.assertTrue(mesh.is_watertight and mesh.is_volume)
                    self.assertTrue(all(item['matched'] for item in result.values()),result)

    def test_interior_surface_is_not_stretched_to_fill_box(self):
        x,y,z,spacing=make_grid(2.0,(2,2,2),32)
        field=(np.sqrt((x*2)**2+(y*2)**2+(z*2)**2)-.6).astype(np.float32)
        mesh=mesh_in_domain(field,spacing,[-2+spacing[0]/2]*3,domain_bounds(2,(2,2,2)))
        self.assertTrue(mesh.is_watertight)
        self.assertTrue(np.all(mesh.extents<1.21))
        self.assertTrue(np.all(mesh.extents>1.18))

    def test_grid_symmetry_and_plate_envelope(self):
        x,y,z,spacing=make_grid(2.5,(2,2,4),32)
        np.testing.assert_allclose(x[0,0,0],-x[-1,0,0])
        self.assertEqual(spacing,(2.5/32,)*3)
        np.testing.assert_allclose(np.diff(domain_bounds(2.5,(2,2,4),.137,.45,.7),axis=0)[0],[5.274,5.274,11.424])
