import tempfile
from pathlib import Path
import unittest
import os
from openpyxl import Workbook, load_workbook
from studio.batch_results import record_results, result_column
from studio.batch_settings import workbook_columns, append_rows, ensure_workbook_writable
from openpyxl.styles import PatternFill


class BatchResultTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing')
    def test_excel_lock_is_detected_without_changing_workbook(self):
        import ctypes
        from ctypes import wintypes
        from unittest.mock import patch
        from studio.jobs import Jobs
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            book = Workbook()
            book.active.append(['cell'])
            book.active.append([2.5])
            book.save(path)
            book.close()
            original = path.read_bytes()
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                          ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            kernel.CreateFileW.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 128, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            try:
                with self.assertRaisesRegex(PermissionError, 'Close this workbook in Excel'):
                    ensure_workbook_writable(path)
                with patch('studio.jobs.QProcess') as process:
                    jobs = Jobs()
                    try:
                        with self.assertRaises(PermissionError):
                            jobs.start_batch(path, metrics=['tpms_volume'])
                    finally:
                        jobs.shutdown()
                    process.assert_not_called()
            finally:
                kernel.CloseHandle(handle)
            ensure_workbook_writable(path)
            self.assertEqual(path.read_bytes(), original)

    def test_blank_formatted_columns_preserve_input_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.append(['cell', None, 'rd'])
            sheet.append([2.5, None, .2])
            sheet['L9'].fill = PatternFill('solid', fgColor='FFFFFF')
            self.assertEqual(workbook_columns(sheet), {1: 'cell', 3: 'rd'})
            book.save(path)
            book.close()
            append_rows(path, [{'cell': 5, 'rd': .3, 'type': 'sheet'}])
            record_results(path, 2, {'result_tpms_volume': 10.}, path.read_bytes())
            book = load_workbook(path)
            sheet = book.active
            columns = workbook_columns(sheet)
            self.assertEqual(sheet['A2'].value, 2.5)
            self.assertEqual(sheet['C2'].value, .2)
            self.assertIsNone(sheet['B2'].value)
            self.assertEqual(sheet['A3'].value, 5)
            self.assertEqual(sheet['C3'].value, .3)
            self.assertEqual(sheet.cell(2, next(index for index, key in columns.items() if key == 'result_tpms_volume')).value, 10.)
            book.close()

    def test_named_data_and_duplicate_errors_identify_column(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['cell', None])
        sheet.append([2.5, 20])
        with self.assertRaisesRegex(ValueError, 'Column B.*row 2'):
            workbook_columns(sheet)
        sheet['B1'] = ' cell '
        with self.assertRaisesRegex(ValueError, 'Duplicate.*B1'):
            workbook_columns(sheet)
        book.close()

    def test_results_stay_on_the_input_row_and_reuse_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.append(['cell', 'plate_top'])
            sheet.append([2.5, 1])
            sheet.append([5, None])
            book.create_sheet('Notes')['A1'] = 'Keep'
            book.save(path)
            book.close()
            expected = record_results(path, 3, {'result_tpms_volume': 10., 'result_achieved_rd': .3}, path.read_bytes())
            expected = record_results(path, 2, {'result_tpms_volume': 20.}, expected)
            record_results(path, 3, {'result_tpms_volume': 11.}, expected)
            book = load_workbook(path)
            sheet = book.worksheets[0]
            self.assertEqual(list(sheet.values), [('cell', 'plate_top', 'result_tpms_volume', 'result_achieved_rd'),
                                                 (2.5, 1, 20, None), (5, None, 11, .3)])
            self.assertEqual(sheet['D3'].number_format, '0.00%')
            self.assertEqual(book['Notes']['A1'].value, 'Keep')
            book.close()

    def test_changed_workbook_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            book = Workbook()
            book.active.append(['cell'])
            book.active.append([2.5])
            book.save(path)
            original = path.read_bytes()
            book.active['A2'] = 5
            book.save(path)
            book.close()
            edited = path.read_bytes()
            with self.assertRaises(ValueError):
                record_results(path, 2, {'result_tpms_volume': 1}, original)
            self.assertEqual(path.read_bytes(), edited)

    def test_both_keeps_sheet_and_solid_results_separate(self):
        self.assertEqual(result_column('tpms_area', 'sheet', True), 'result_sheet_mesh_area_mm2')
        self.assertEqual(result_column('tpms_area', 'solid', True), 'result_strut_mesh_area_mm2')


if __name__ == '__main__':
    unittest.main()
