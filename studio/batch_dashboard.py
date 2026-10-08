"""Lightweight batch queue: Excel preview and existing worker progress messages."""
import json
from pathlib import Path
import time

from openpyxl import load_workbook
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLabel, QPushButton,
                              QTableWidget, QTableWidgetItem, QAbstractItemView, QPlainTextEdit, QHeaderView)
from .batch_settings import workbook_columns, studio_defaults
from .model import SHAPES
from variable_names import is_storage_column


class BatchDashboard(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.jobs = []
        self.buffer = ''
        self.current = None
        self.started = None
        self.elapsed = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel('Batch Queue')
        title.setObjectName('section')
        layout.addWidget(title)
        self.summary = QLabel('Add combinations to variable.xlsx, then export.')
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.refresh_button = QPushButton('Refresh Excel List')
        layout.addWidget(self.refresh_button)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(['Excel Row', 'Surface', 'Structure Type', 'Cell (mm)', 'Relative Density (%)', 'STL / Results', 'Status'])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 65), (1, 75), (2, 70), (3, 70), (4, 85), (6, 95)):
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self.show_details)
        layout.addWidget(self.table, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText('Select a job to see its output path or error details.')
        self.details.setMaximumHeight(115)
        layout.addWidget(self.details)

    def preview(self, path):
        self.started = None
        self.elapsed = 0
        try:
            if not Path(path).is_file():
                self.set_jobs([])
                return
            book = load_workbook(path, read_only=True)
            try:
                sheet = book.worksheets[0]
                columns = workbook_columns(sheet)
                jobs = []
                defaults = studio_defaults()
                for number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
                    values = {key: row[index-1] for index, key in columns.items()
                              if not key.startswith('result_') and not is_storage_column(key)
                              and row[index-1] is not None}
                    if not values:
                        continue
                    values = {**defaults, **values}
                    kind = str(values['type']).lower()
                    roles = ('sheet', 'solid') if kind == 'both' else (kind,)
                    for role in roles:
                        jobs.append({'row': number, 'role': role, 'tpms': str(values['tpms']),
                                     'cell': float(values['cell']), 'rd': float(values['rd']),
                                     'destination': '', 'state': 'Waiting', 'preview': True})
                self.set_jobs(jobs)
            finally:
                book.close()
        except (OSError, ValueError, KeyError) as error:
            self.set_jobs([])
            self.summary.setText(str(error))

    def set_jobs(self, jobs):
        self.jobs = jobs
        self.current = None
        self.details.clear()
        self.table.setRowCount(len(jobs))
        for index, job in enumerate(jobs):
            cells = [str(job['row']), SHAPES.get(job['tpms'], job['tpms']),
                     'Strut' if job['role'] in ('solid', 'strut') else 'Sheet',
                     f"{job['cell']:g}", f"{job['rd'] * 100:g}",
                     Path(job['destination']).name if job['destination'] else
                     'Pending export' if job.get('preview') else 'Results only', job['state']]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(job.get('destination') or text)
                self.table.setItem(index, column, item)
        self.update_summary()

    def begin(self):
        self.buffer = ''
        self.started = time.monotonic()
        self.elapsed = 0
        self.current = None
        for index, job in enumerate(self.jobs):
            job['state'] = 'Waiting'
            job.pop('error', None)
            job.pop('log', None)
            self.table.item(index, 6).setText('Waiting')
        self.refresh_button.setEnabled(False)
        self.update_summary()

    def consume(self, text):
        self.buffer += text.replace('\r', '')
        while '\n' in self.buffer:
            line, self.buffer = self.buffer.split('\n', 1)
            if line.startswith('[STUDIO_BATCH] '):
                event = json.loads(line[len('[STUDIO_BATCH] '):])
                if event['event'] == 'plan':
                    self.set_jobs(event['jobs'])
                else:
                    index = event['job']
                    if not 0 <= index < len(self.jobs):
                        continue
                    job = self.jobs[index]
                    job['state'] = event['state']
                    if event.get('error'):
                        job['error'] = event['error'] + '\n\n' + job.get('log', '')
                    self.table.item(index, 6).setText(event['state'])
                    self.current = index if event['state'] == 'Calculating' else None
                    self.update_summary()
                    self.show_details()
            elif self.current is not None:
                job = self.jobs[self.current]
                job['log'] = (job.get('log', '') + line + '\n')[-8000:]

    def update_summary(self):
        if self.started is not None:
            self.elapsed = time.monotonic() - self.started
        completed = sum(job['state'] == 'Completed' for job in self.jobs)
        failed = sum(job['state'] == 'Failed' for job in self.jobs)
        current = ''
        if self.current is not None:
            job = self.jobs[self.current]
            role = 'Strut' if job['role'] in ('solid', 'strut') else 'Sheet'
            current = f" · Current: row {job['row']} ({role})"
        self.summary.setText(f'Total: {len(self.jobs)} · Completed: {completed} · Failed: {failed} · Elapsed: {self.elapsed:.0f}s{current}')

    def finish(self, state='Stopped', error=''):
        self.update_summary()
        self.started = None
        for index, job in enumerate(self.jobs):
            if job['state'] in ('Waiting', 'Calculating'):
                job['state'] = 'Failed' if error and job['state'] == 'Calculating' else state
                job['error'] = error
                self.table.item(index, 6).setText(job['state'])
        self.current = None
        self.refresh_button.setEnabled(True)
        self.update_summary()
        self.show_details()

    def show_details(self):
        index = self.table.currentRow()
        if 0 <= index < len(self.jobs):
            job = self.jobs[index]
            self.details.setPlainText(job.get('error') or job.get('destination') or 'Calculation results will be recorded in this Excel row.')
