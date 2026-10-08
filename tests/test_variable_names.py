"""Public exports, unit conversion and legacy data compatibility."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
from openpyxl import load_workbook
from studio.model import Design, save_project, load_project
from studio.batch_settings import append_rows, workbook_columns
from studio.batch_results import result_column, run_request
from variable_names import public_results, public_result_frame, public_inputs, is_storage_column


class VariableNamesTests(unittest.TestCase):
    def test_storage_is_excluded_from_inputs_results_and_selection(self):
        from output_columns import ALL_RESULT_COLUMNS, selected_result_columns
        values = {'cell': 2.5, 'out': 'old.stl', 'stl_path': 'old',
                  'stl_name': 'name.stl', 'result_out': 'old.xlsx', 'output_stl': 'old.stl'}
        self.assertEqual(public_inputs(values), {'cell_size_mm': 2.5})
        self.assertEqual(public_results(values), {'cell_size_mm': 2.5})
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'columns.json'
            config.write_text(json.dumps({'columns': ['output_stl', 'stl_path', 'result_out', 'cell']}))
            self.assertEqual(selected_result_columns(ALL_RESULT_COLUMNS, config), ['cell_size_mm'])
        self.assertTrue(is_storage_column('result_strut_output_stl'))
        self.assertFalse(is_storage_column('result_mesh_volume_mm3'))

    def test_export_uses_gui_destination_and_removes_old_storage_columns(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / 'variable.xlsx'
            book = Workbook()
            book.active.append(['cell', 'rd', 'type', 'stl_save', 'stl_name', 'stl_path',
                                'result_out', 'result_output_stl', 'result_tpms_volume'])
            book.active.append([2.5, .2, 'solid', False, 'old.stl', str(folder / 'old'),
                                'old.xlsx', 'old.stl', 4])
            book.create_sheet('Notes')['A1'] = 'Keep'
            book.save(path)
            book.close()
            request = folder / 'request.json'
            request.write_text(json.dumps({'workbook': str(path), 'metrics': ['tpms_volume'],
                                          'save_stl': True, 'naming': {'directory': str(folder / 'new'),
                                          'auto': True, 'template': ''}}))
            def calculate(command, **kwargs):
                row_path = Path(command[-1])
                data = json.loads(row_path.read_text())
                self.assertTrue(data['save_stl'])
                self.assertTrue(all(not is_storage_column(key) for key in data['inputs']))
                destination = Path(data['destination'])
                self.assertEqual(destination.parent, folder / 'new')
                destination.parent.mkdir(exist_ok=True)
                destination.write_bytes(b'mocked STL')
                row_path.with_name('metrics.json').write_text(json.dumps({'tpms_volume': 5}))
            with patch('studio.batch_results.subprocess.run', side_effect=calculate), contextlib.redirect_stdout(io.StringIO()):
                run_request(request)
            self.assertTrue((folder / 'new' / 'tpms1.stl').exists())
            self.assertFalse((folder / 'old').exists())
            book = load_workbook(path)
            try:
                headers = [cell.value for cell in book.active[1]]
                self.assertTrue(all(not is_storage_column(key) for key in headers))
                row = dict(zip(headers, next(book.active.iter_rows(min_row=2, values_only=True))))
                self.assertEqual(row['result_mesh_volume_mm3'], 5)
                self.assertEqual(row['result_tpms_volume'], 4)
                self.assertEqual(row['cell'], 2.5)
                self.assertEqual(book['Notes']['A1'].value, 'Keep')
            finally:
                book.close()

    def test_public_project_and_legacy_project_load(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'design.tpms.json'
            design = Design(kind='strut', rd=.2, cell=2.5)
            save_project(path, design)
            settings = json.loads(path.read_text())['design']
            self.assertEqual(settings['structure_type'], 'strut')
            self.assertEqual(settings['target_relative_density'], .2)
            self.assertNotIn('kind', settings)
            self.assertEqual(load_project(path), design)
            self.assertEqual(Design.from_dict({'kind': 'solid', 'rd': .2}).kind, 'strut')
            with self.assertRaises(ValueError):
                Design.from_dict({'cell': 5, 'cell_size_mm': 2.5})

    def test_canonical_workbook_runs_through_legacy_cli(self):
        import batch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            append_rows(path, [{'structure_type': 'strut', 'cell_size_mm': 2.5,
                                'target_relative_density': .2}])
            book = load_workbook(path)
            self.assertIn('structure_type', [cell.value for cell in book.active[1]])
            self.assertEqual(book.active['C2'].number_format, '0.00%')
            self.assertIn('cell', workbook_columns(book.active).values())
            book.close()
            stream = io.StringIO()
            with patch('sys.argv', ['batch.py', '--xlsx', str(path), '--studio-defaults', '--dry-run']), contextlib.redirect_stdout(stream):
                batch.main()
            self.assertIn('solid.py', stream.getvalue())
            self.assertIn('--rd 0.2', stream.getvalue())

    def test_density_units_and_target_actual_triangle_separation(self):
        result = public_results({'achieved_rd': .21, 'rd_abs_error': .01,
                                 'faces': 123, 'faces_target': 5000})
        self.assertEqual(result['achieved_relative_density'], .21)
        self.assertEqual(result['relative_density_error_pp'], 1)
        self.assertEqual(result['triangle_count'], 123)
        self.assertEqual(result['target_triangle_count'], 5000)
        self.assertEqual(result_column('rd_abs_error', 'solid', True),
                         'result_strut_relative_density_error_pp')

    def test_legacy_result_migration_coalesces_aliases_and_detects_conflicts(self):
        frame = pd.DataFrame({'cell': [2.5], 'cell_mm': [2.5], 'type': ['solid'],
                              'rd_abs_error': [.01], 'tpms_volume': [4]})
        public = public_result_frame(frame)
        self.assertEqual(public['cell_size_mm'].tolist(), [2.5])
        self.assertEqual(public['structure_type'].tolist(), ['strut'])
        self.assertEqual(public['relative_density_error_pp'].tolist(), [1])
        frame['cell_mm'] = 5
        with self.assertRaises(ValueError):
            public_result_frame(frame)

    def test_legacy_excel_export_uses_public_names_and_units(self):
        import sheet
        from output_columns import ALL_RESULT_COLUMNS, selected_result_columns
        from tpms_defaults import INPUT_DEFAULTS
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'results.xlsx'
            args = SimpleNamespace(**{**INPUT_DEFAULTS, 'result_out': str(path)})
            with patch('sheet.selected_result_columns', return_value=['cell_size_mm', 'relative_density_error_pp', 'target_triangle_count']):
                sheet.append_sheet_result_excel(args, .41, .2, 0, None, 10, 5, 20, .5)
            result = pd.read_excel(path)
            self.assertAlmostEqual(result['relative_density_error_pp'][0], 1)
            self.assertEqual(result['target_triangle_count'][0], args.faces)
            config = Path(directory) / 'columns.json'
            config.write_text(json.dumps({'columns': ['cell', 'cell_mm', 'faces']}))
            self.assertEqual(selected_result_columns(ALL_RESULT_COLUMNS, config),
                             ['cell_size_mm', 'target_triangle_count'])


if __name__ == '__main__':
    unittest.main()
