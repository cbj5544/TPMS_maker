import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import trimesh
from openpyxl import Workbook, load_workbook
from morphology import (analyze_mesh, sample_mesh, surface_partition,
                        gaussian_statistics, connectivity, phase_radii,
                        local_thickness, add_analysis_sheets)


class MorphologyTests(unittest.TestCase):
    def test_surface_partition_box_and_enclosed_cavity(self):
        box = trimesh.creation.box(extents=[4]*3)
        cavity = trimesh.creation.icosphere(subdivisions=2, radius=1)
        cavity.invert()
        mesh = trimesh.util.concatenate([box, cavity])
        outer = surface_partition(mesh, box.bounds)
        self.assertAlmostEqual(mesh.area_faces[outer].sum(), 96)
        self.assertAlmostEqual(mesh.area_faces[~outer].sum(), cavity.area)
        self.assertAlmostEqual(mesh.area_faces[outer].sum()+mesh.area_faces[~outer].sum(), mesh.area)
        solid, spacing = sample_mesh(mesh, box.bounds, .25)
        self.assertFalse(solid[8, 8, 8])
        self.assertTrue(solid[0, 0, 0])
        _, networks, stats = connectivity(~solid)
        self.assertEqual(len(networks), 1)
        self.assertEqual(stats['accessible_pore_volume_fraction_pct'], 0)
        self.assertFalse(stats['pore_connectivity_x'])

    def test_accessible_does_not_imply_spanning_or_diagonal_connection(self):
        void = np.zeros((7, 7, 7), dtype=bool)
        void[:3, 1, 1] = True  # dead end open at one face
        void[:, 5, 5] = True  # X-spanning channel
        void[3, 3, 3] = True  # closed cavity
        void[4, 4, 4] = True  # diagonal contact is not face connectivity
        _, networks, stats = connectivity(void)
        self.assertEqual(len(networks), 4)
        self.assertAlmostEqual(stats['accessible_pore_volume_fraction_pct'], 100*10/12)
        self.assertTrue(stats['pore_connectivity_x'])
        self.assertFalse(stats['pore_connectivity_y'])
        self.assertFalse(stats['pore_connectivity_z'])

    def test_containing_spheres_match_exhaustive_definition(self):
        rng = np.random.default_rng(17)
        for spacing in (np.ones(3), np.array([.7, 1., 1.2])):
            phase = rng.random((7, 6, 5)) > .35
            phase[1:6, 1:5, 1:4] = True
            radii = phase_radii(phase, spacing)
            points = np.argwhere(phase)
            brute = np.zeros(phase.shape)
            for point in points:
                r = radii[tuple(point)]
                covered = points[np.sum(((points-point)*spacing)**2, axis=1) <= r*r+1e-12]
                selection = tuple(covered.T)
                brute[selection] = np.maximum(brute[selection], 2*r)
            np.testing.assert_allclose(local_thickness(phase, spacing, radii), brute)
            self.assertTrue(np.any(brute[phase] > 2*radii[phase]))

    def test_gaussian_curvature_sphere_units_and_area_weights(self):
        for radius in (1., 2.):
            mesh = trimesh.creation.icosphere(subdivisions=3, radius=radius)
            stats, area = gaussian_statistics(mesh, np.zeros(len(mesh.faces), dtype=bool))
            self.assertAlmostEqual(stats['mean_gaussian_curvature_per_mm2'], 1/radius**2, delta=.01)
            self.assertAlmostEqual(stats['mean_absolute_gaussian_curvature_per_mm2'],
                                   stats['mean_gaussian_curvature_per_mm2'])
            self.assertAlmostEqual(area, mesh.area)
            distribution = json.loads(stats['gaussian_curvature_histogram'])
            self.assertAlmostEqual(sum(distribution['fraction_pct']), 100)

    def test_curvature_excludes_cut_edge_stars(self):
        mesh = trimesh.creation.icosphere(subdivisions=3)
        mesh = mesh.slice_plane([0, 0, 0], [0, 0, 1], cap=True)
        outer = surface_partition(mesh, mesh.bounds)
        self.assertTrue(outer.any())
        stats, area = gaussian_statistics(mesh, outer)
        self.assertAlmostEqual(stats['mean_gaussian_curvature_per_mm2'], 1, delta=.03)
        self.assertLess(area, mesh.area_faces[~outer].sum())

    def test_resource_failures_are_explicit(self):
        mesh = trimesh.creation.box(extents=[4]*3)
        with patch('morphology.MAX_ANALYSIS_VOXELS', 1):
            result = analyze_mesh(mesh, .25)
        self.assertIsNone(result['mean_local_thickness_mm'])
        self.assertIn('limit', json.loads(result['analysis_metadata'])['status']['sampling'])
        phase = np.ones((5, 5, 5), dtype=bool)
        with self.assertRaisesRegex(ValueError, 'No partial'):
            local_thickness(phase, np.ones(3), work_limit=1)

    def test_both_engines_and_excel_histograms(self):
        import sheet, solid
        for engine in (sheet, solid):
            result = {}
            with contextlib.redirect_stdout(io.StringIO()):
                engine.main(['--cell', '2.5', '--nx', '1', '--ny', '1', '--nz', '1',
                             '--res', '16', '--rd', '.4', '--stl_save', 'off'],
                            result_callback=lambda **values: result.update(values),
                            check_self_intersection=False)
            self.assertAlmostEqual(result['tpms_area'], result['total_surface_area_mm2'])
            self.assertAlmostEqual(result['total_surface_area_mm2'],
                                   result['outer_surface_area_mm2']+result['inner_surface_area_mm2'])
            self.assertGreater(result['mean_pore_diameter_mm'], 0)
            self.assertGreaterEqual(result['maximum_inscribed_sphere_diameter_mm'], result['mean_pore_diameter_mm'])
            self.assertGreaterEqual(result['p05_local_thickness_mm'], result['minimum_local_thickness_mm'])
            networks = json.loads(result['pore_networks'])
            self.assertAlmostEqual(sum(n['pore_volume_fraction_pct'] for n in networks), 100)
            mean = sum(n['mean_pore_diameter_mm']*n['pore_volume_fraction_pct']/100 for n in networks)
            self.assertAlmostEqual(mean, result['mean_pore_diameter_mm'])
            with tempfile.TemporaryDirectory() as directory:
                book = Workbook()
                add_analysis_sheets(book, result)
                path = Path(directory)/'analysis.xlsx'; book.save(path); book.close()
                book = load_workbook(path)
                self.assertEqual(len(book['Pore Distribution']._charts), 1)
                self.assertEqual(len(book['Curvature Distribution']._charts), 1)
                fractions = [r[3] for r in book['Pore Distribution'].iter_rows(min_row=2, values_only=True)]
                self.assertAlmostEqual(sum(fractions), 100)
                book.close()

    def test_batch_selected_histogram_charts_and_long_json_are_preserved(self):
        from studio.batch_results import record_results
        from morphology import histogram
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'variables.xlsx'
            book = Workbook(); book.active.append(['cell']); book.active.append([5])
            book.save(path); book.close()
            data = json.dumps(histogram(np.arange(10)))
            long_text = json.dumps({'text': 'x'*40000})
            values = {'result_pore_diameter_histogram': data, 'result_analysis_metadata': long_text}
            record_results(path, 2, values, path.read_bytes())
            book = load_workbook(path)
            self.assertEqual(len(book['R2 Pore Distribution']._charts), 1)
            chunks = list(book['Analysis JSON Data'].iter_rows(min_row=2, values_only=True))
            self.assertEqual(''.join(r[2] for r in chunks), long_text)
            book.close()

    def test_legacy_append_retains_full_long_json_across_rewrites(self):
        import sheet
        from types import SimpleNamespace
        from tpms_defaults import INPUT_DEFAULTS
        from morphology import read_result_table
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'legacy.xlsx'
            args = SimpleNamespace(**{**INPUT_DEFAULTS, 'result_out': str(path)})
            long_text = json.dumps([{'text': 'x'*40000}])
            with patch('sheet.selected_result_columns', return_value=['cell_size_mm', 'pore_networks']):
                for _ in range(2):
                    sheet.append_sheet_result_excel(args, .4, .2, 0, None, 10, 5, 20, .5,
                                                    pore_networks=long_text)
            frame = read_result_table(path)
            self.assertEqual(frame['pore_networks'].tolist(), [long_text, long_text])

    def test_preview_records_deferred_analysis(self):
        result = analyze_mesh(trimesh.creation.icosphere(subdivisions=2), .2, detailed=False)
        self.assertIsNone(result['mean_pore_diameter_mm'])
        self.assertIsNotNone(result['mean_gaussian_curvature_per_mm2'])
        self.assertIn('Preview', json.loads(result['analysis_metadata'])['status']['sampling'])

    def test_ui_formats_boolean_and_renders_histograms(self):
        from PySide6.QtWidgets import QApplication
        from studio.morphology_view import MorphologyView
        app = QApplication.instance() or QApplication([])
        view = MorphologyView()
        report = analyze_mesh(trimesh.creation.icosphere(subdivisions=2), .25)
        report['pore_connectivity_x'] = True
        view.set_report(report)
        self.assertIn('True', view.values['pore_connectivity_x'][0].text())
        view.resize(420, 1250); view.show(); app.processEvents()
        self.assertFalse(view.grab().isNull())
        view.close()


if __name__ == '__main__':
    unittest.main()
