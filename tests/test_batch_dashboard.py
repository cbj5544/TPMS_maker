import json
from pathlib import Path
import tempfile
import unittest
from PySide6.QtWidgets import QApplication
from openpyxl import Workbook
from studio.batch_dashboard import BatchDashboard


def event(**values):
    return '[STUDIO_BATCH] ' + json.dumps(values) + '\n'


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_saved_excel_preview_and_empty_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'variable.xlsx'
            book = Workbook()
            book.active.append(['cell', None, 'rd', 'type'])
            book.active.append([2.5, None, .2, 'both'])
            book.save(path)
            dashboard = BatchDashboard()
            dashboard.preview(path)
            self.assertEqual(dashboard.table.rowCount(), 2)
            self.assertEqual(dashboard.table.item(1, 2).text(), 'Strut')
            self.assertEqual(dashboard.table.item(0, 4).text(), '20')
            book.active.delete_rows(1, 2)
            book.save(path)
            book.close()
            dashboard.preview(path)
            self.assertEqual(dashboard.table.rowCount(), 0)
            dashboard.close()

    def test_split_messages_failure_details_and_cancellation(self):
        dashboard = BatchDashboard()
        try:
            dashboard.begin()
            jobs = [{'row': row, 'role': 'sheet', 'cell': 2.5, 'rd': .2, 'tpms': 'g',
                     'destination': '', 'state': 'Waiting'} for row in (2, 3, 4)]
            message = event(event='plan', jobs=jobs)
            dashboard.consume(message[:13])
            dashboard.consume(message[13:])
            dashboard.consume(event(event='state', job=0, state='Calculating'))
            dashboard.consume(event(event='state', job=0, state='Completed'))
            dashboard.consume(event(event='state', job=1, state='Calculating'))
            dashboard.consume('Traceback: geometry error\n')
            dashboard.consume(event(event='state', job=1, state='Failed', error='Numerical child failed'))
            dashboard.table.selectRow(1)
            self.assertIn('geometry error', dashboard.details.toPlainText())
            dashboard.finish('Cancelled')
            self.assertEqual([job['state'] for job in dashboard.jobs], ['Completed', 'Failed', 'Cancelled'])
            self.assertIn('Completed: 1', dashboard.summary.text())
            self.assertIn('Failed: 1', dashboard.summary.text())
            self.assertTrue(dashboard.refresh_button.isEnabled())
        finally:
            dashboard.close()


if __name__ == '__main__':
    unittest.main()
