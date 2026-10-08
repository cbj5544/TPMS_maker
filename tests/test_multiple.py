"""Multiple inputs, workbook preservation, blank defaults and UI routing."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from studio.batch_settings import combination_rows, parse_values, append_rows, reset_rows


class MultipleTests(unittest.TestCase):
    def test_inclusive_decimal_and_descending_ranges(self):
        self.assertEqual(parse_values('rd', 'range(20, 10, 40)'), [.2, .3, .4])
        self.assertEqual(parse_values('cell', 'range(0.1, 0.1, 0.3)'), [.1, .2, .3])
        self.assertEqual(parse_values('nx', 'range(3, -1, 1)'), [3, 2, 1])
        self.assertEqual(parse_values('cell', '2.5 mm, 5.0 mm'), [2.5, 5.0])
        for text in ('range(1, 0, 3)', 'range(1, -1, 3)', 'nan', '1,,2', '__import__("os")'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_values('cell', text)
        with self.assertRaises(ValueError):
            parse_values('nx', '1.5')

    def test_example_and_combination_validation(self):
        rows = combination_rows({'cell': '2.5, 5.0', 'rd': 'range(20, 10, 40)'})
        self.assertEqual([(row['cell'], row['rd']) for row in rows],
                         [(2.5, .2), (2.5, .3), (2.5, .4), (5., .2), (5., .3), (5., .4)])
        self.assertTrue(all(row['type'] == 'sheet' and 'plate_top' not in row for row in rows))
        with self.assertRaises(ValueError):
            combination_rows({'plate_top_overlap': '1'})
        self.assertEqual(combination_rows({'kind': 'Strut'})[0]['type'], 'solid')

    def test_append_preserves_rows_and_leaves_unselected_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.append(['tpms', 'cell', 'plate_top'])
            sheet.append(['d', 3, 1])
            book.create_sheet('Notes')['A1'] = 'Keep me'
            book.save(path)
            book.close()
            append_rows(path, combination_rows({'cell': '2.5, 5', 'rd': 'range(20, 10, 40)'}))
            append_rows(path, combination_rows({'nx': '1'}))
            book = load_workbook(path)
            sheet = book.worksheets[0]
            headers = [cell.value for cell in sheet[1]]
            rows = [dict(zip(headers, row)) for row in list(sheet.values)[1:]]
            self.assertEqual(sheet.max_row, 9)
            self.assertEqual(rows[0]['plate_top'], 1)
            self.assertEqual(rows[0]['tpms'], 'd')
            self.assertTrue(all(row['plate_top'] is None for row in rows[1:]))
            self.assertEqual(rows[-1]['cell'], None)
            self.assertEqual(book['Notes']['A1'].value, 'Keep me')
            self.assertNotIn('stl_name', headers)
            self.assertNotIn('stl_path', headers)
            book.close()
            reset_rows(path)
            book = load_workbook(path)
            self.assertEqual(book.worksheets[0].max_row, 1)
            self.assertTrue(all(cell.value is None for row in book.worksheets[0] for cell in row))
            self.assertEqual(book['Notes']['A1'].value, 'Keep me')
            book.close()
            reset_rows(path)  # Repeated resets remain safe.
            append_rows(path, combination_rows({'nx': '1, 2'}))
            book = load_workbook(path)
            sheet = book.worksheets[0]
            self.assertEqual([cell.value for cell in sheet[1]], ['cell_count_x', 'structure_type'])
            self.assertEqual(sheet.max_row, 3)
            self.assertEqual([sheet.cell(row, 1).value for row in (2, 3)], [1, 2])
            self.assertEqual(book['Notes']['A1'].value, 'Keep me')
            book.close()

    def test_blank_defaults_apply_only_to_studio_run(self):
        import batch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            rows = combination_rows({'cell': '2.5'})
            rows[0]['result_out'] = str(Path(directory) / 'chosen-results.xlsx')
            append_rows(path, rows)
            original = path.read_bytes()
            stream = io.StringIO()
            with patch('sys.argv', ['batch.py', '--xlsx', str(path), '--studio-defaults', '--dry-run']), \
                    patch.object(batch, 'BASE', Path(directory)), contextlib.redirect_stdout(stream):
                batch.main()
            command = next(line for line in stream.getvalue().splitlines() if '[DRY-RUN]' in line)
            self.assertIn('--plate_top 0', command)
            self.assertIn('--res 32', command)
            self.assertIn('--nx 2', command)
            self.assertNotIn('chosen-results.xlsx', command)
            self.assertEqual(path.read_bytes(), original)


class MultipleUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_single_export_uses_folder_and_template_without_overwriting(self):
        from studio.window import Studio
        with tempfile.TemporaryDirectory() as directory:
            window = Studio()
            try:
                source = Path(directory) / 'source.stl'
                source.write_bytes(b'generated mesh')
                window.mesh_path = source
                folder = Path(directory) / 'output'
                window.save_folder.setText(str(folder))
                window.auto_name.setChecked(False)
                window.controls['cell'].setValue(2.5)
                window.controls['rd'].setValue(20)
                window.export_button.setEnabled(True)
                window.export_stl()
                window.export_stl()
                self.assertEqual((folder / '2.5(20).stl').read_bytes(), source.read_bytes())
                self.assertEqual((folder / '2.5(20)_2.stl').read_bytes(), source.read_bytes())
            finally:
                window.dirty = False
                window.close()

    def test_modes_append_reset_and_batch_start(self):
        from PySide6.QtWidgets import QMessageBox
        from studio.window import Studio
        with tempfile.TemporaryDirectory() as directory:
            window = Studio()
            window.variable_path = Path(directory) / 'variable.xlsx'
            window.save_folder.setText(str(Path(directory) / 'STL output'))
            try:
                for key in ('plate_top', 'plate_bottom', 'plate_top_overlap', 'plate_bottom_overlap', 'margin'):
                    self.assertEqual(window.controls[key].value(), 0)
                self.assertFalse(window.controls['match_periodic_boundaries'].isChecked())
                window.controls['match_periodic_boundaries'].setChecked(True)
                self.assertTrue(window.design().match_periodic_boundaries)
                self.assertIn('--match_periodic_boundaries', window.design().engine_args('test.stl'))
                window.preset_changed(3)
                self.assertEqual(window.controls['plate_top'].value(), 0)
                window.multiple_mode.setChecked(True)
                self.assertEqual(window.workspace_stack.currentIndex(), 1)
                for key, value in [('cell', '2.5, 5.0'), ('rd', 'range(20, 10, 40)')]:
                    window.variable_selector.setCurrentIndex(window.variable_selector.findData(key))
                    window.add_multiple_variable()
                    window.multiple_fields[key][0].setText(value)
                self.assertTrue(window.append_button.isEnabled())
                self.assertIn('6 combinations', window.combination_label.text())
                with patch.object(QMessageBox, 'information') as notice:
                    window.append_multiple()
                    self.assertIn('6 combinations', notice.call_args.args[2])
                book = load_workbook(window.variable_path)
                self.assertEqual(book.worksheets[0].max_row, 7)
                book.close()
                self.assertEqual(window.batch_dashboard.table.rowCount(), 6)
                with patch.object(window.jobs, 'start_batch') as start:
                    window.export_stl()
                    start.assert_called_once_with(window.variable_path, metrics=window.selected_results(), save_stl=True,
                                                  naming=window.filename_options())
                window.auto_name.setChecked(False)
                self.assertTrue(window.name_template.isEnabled())
                self.assertEqual(window.filename_preview.text(), 'Example: 2.5(20).stl')
                window.name_template.clear()
                window.name_variable.setCurrentIndex(window.name_variable.findData('cell'))
                window.insert_name_variable()
                self.assertEqual(window.name_template.text(), '[Cell Size (mm)]')
                with patch.object(window.jobs, 'start_batch') as start:
                    window.export_excel()
                    start.assert_called_once_with(window.variable_path, metrics=window.selected_results(), save_stl=False)
                self.assertTrue(window.generate_button.isHidden())
                for option in window.result_options.values():
                    option.setChecked(False)
                self.assertFalse(window.export_button.isEnabled())
                self.assertFalse(window.excel_button.isEnabled())
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No), \
                        patch.object(QMessageBox, 'information') as notice:
                    window.reset_multiple()
                    notice.assert_not_called()
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
                        patch.object(QMessageBox, 'information') as notice:
                    window.reset_multiple()
                    self.assertIn('reset successfully', notice.call_args.args[2])
                with self.assertRaises(ValueError):
                    window.jobs.start_batch(window.variable_path)
                window.single_mode.setChecked(True)
                self.assertEqual(window.workspace_stack.currentIndex(), 0)
                self.assertEqual(window.settings_stack.currentIndex(), 0)
                self.assertEqual(window.generate_button.text(), 'Generate Final')
                window.remove_multiple_variable('cell')
                self.assertNotIn('cell', window.multiple_fields)
            finally:
                window.dirty = False
                window.close()


if __name__ == '__main__':
    unittest.main()
