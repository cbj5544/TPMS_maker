"""Calculate selected metrics and write them back to their original Excel rows."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from openpyxl import load_workbook
from .model import atomic_json
from variable_names import RESULT_NAMES, public_results, is_storage_column
from morphology import METRIC_FIELDS
from .batch_settings import (_save_atomic, studio_defaults, workbook_columns,
                             ensure_workbook_writable, remove_storage_columns)

RESULT_FIELDS = (
    ('achieved_rd', 'Achieved Relative Density (%)'),
    ('tpms_volume', 'Mesh Volume (mm³)'),
    ('tpms_area', 'Surface Area (mm²)'),
    ('faces', 'Triangle Count'),
    ('original_volume', 'Core Envelope Volume (mm³)'),
    ('specific_surface_area', 'Specific Surface Area (1/mm)'),
    ('mesh_volume_ratio', 'Mesh Volume Ratio (%)'),
    ('rd_abs_error', 'Relative Density Error (pp)'),
    ('sheet_thickness_mm', 'Sheet Thickness (mm)'),
    ('level', 'Level'),
    ('watertight', 'Watertight'),
    ('is_volume', 'Valid Volume'),
) + METRIC_FIELDS
DEFAULT_RESULTS = ('achieved_rd', 'tpms_volume', 'tpms_area', 'faces')


def progress_event(**values):
    print('[STUDIO_BATCH] ' + json.dumps(values, ensure_ascii=True), flush=True)


def result_column(metric, role, both=False):
    metric = RESULT_NAMES.get(metric, metric)
    role = 'strut' if role == 'solid' else role
    return f'result_{role}_{metric}' if both else f'result_{metric}'


def record_results(path, row_number, values, expected):
    path = Path(path)
    if path.read_bytes() != expected:
        raise ValueError('variable.xlsx changed during generation. Stop and restart using the updated file.')
    book = load_workbook(path)
    try:
        sheet = book.worksheets[0]
        remove_storage_columns(sheet)
        columns = workbook_columns(sheet)
        headers = [columns.get(index) for index in range(1, max(columns, default=0) + 1)]
        for key, value in values.items():
            if is_storage_column(key):
                continue
            if key not in headers:
                headers.append(key)
                sheet.cell(1, len(headers), key)
                sheet.column_dimensions[sheet.cell(1, len(headers)).column_letter].width = 25
            cell = sheet.cell(row_number, headers.index(key) + 1)
            from morphology import excel_value
            cell.value = excel_value(book, value, f'row {row_number}: {key}')
            if key.endswith(('achieved_rd', 'achieved_relative_density', 'mesh_volume_ratio')):
                cell.number_format = '0.00%'
            elif isinstance(value, float):
                cell.number_format = '0.0000'
        # Distributions selected for this row also receive numeric chart sheets.
        from morphology import add_analysis_sheets, METRIC_COLUMNS
        roles = ('sheet', 'strut') if any(k.startswith('result_sheet_') or k.startswith('result_strut_') for k in values) else ('',)
        for role in roles:
            start = f'result_{role}_' if role else 'result_'
            report = {key[len(start):]: value for key, value in values.items()
                      if key.startswith(start) and key[len(start):] in METRIC_COLUMNS}
            add_analysis_sheets(book, report, prefix=f'R{row_number}{role[:1]} ')
        if path.read_bytes() != expected:
            raise ValueError('variable.xlsx changed during generation. Results were not written.')
        _save_atomic(book, path)
        return path.read_bytes()
    except Exception:
        book.close()
        raise


def calculate_row(request_path):
    """Numerical child process; use engine callbacks instead of separate result.xlsx."""
    import sheet
    import solid
    import batch
    from .formula import engine_function, DEFAULT_EXPRESSION
    data = json.loads(Path(request_path).read_text(encoding='utf-8'))
    engine = sheet if data['role'] == 'sheet' else solid
    row = dict(data['inputs'])
    if row.get('tpms') == 'custom':
        engine.TPMS_FUNCS['custom'] = engine_function(row.get('custom_expression') or DEFAULT_EXPRESSION)
    # Save mode is controlled by the GUI; never overwrite an existing STL.
    row.pop('stl_name', None)
    row.pop('stl_path', None)
    row['out'] = data['destination']
    row['stl_save'] = 'on' if data['save_stl'] else 'off'
    result = {}
    statuses = []
    def collect(**values):
        result.update({key: value for key, value in values.items() if key not in ('args', 'out_path')})
    script = batch.SHEET_SCRIPT if data['role'] == 'sheet' else batch.SOLID_SCRIPT
    engine.main(batch.build_cmd(script, row)[2:], result_callback=collect,
                validation_callback=statuses.append, check_self_intersection=True)
    if not result or not statuses or not statuses[-1].valid:
        raise ValueError('Mesh validation failed; no calculation results were recorded.')
    result['faces'] = int(statuses[-1].faces)
    result['sheet_thickness_mm'] = result.pop('w_mm', None)
    result['level'] = result.pop('level_value', None)
    result['mesh_volume_ratio'] = result['tpms_volume'] / result['original_volume']
    result['rd_abs_error'] = abs(result['achieved_rd'] - float(row['rd']))
    # Engine callback values can contain NumPy scalar types.
    result = {key: bool(value) if key in ('watertight', 'is_volume') else
              int(value) if key == 'faces' else value if isinstance(value, (str, bool)) else float(value) if value is not None else None
              for key, value in result.items()}
    atomic_json(Path(request_path).with_name('metrics.json'), result)


def run_request(request_path):
    import batch
    request = json.loads(Path(request_path).read_text(encoding='utf-8'))
    path = Path(request['workbook'])
    selected = request['metrics']
    if not selected or set(selected) - {key for key, _ in RESULT_FIELDS}:
        raise ValueError('Select at least one valid calculation result.')
    ensure_workbook_writable(path)
    expected = path.read_bytes()
    book = load_workbook(path, read_only=True)
    try:
        sheet = book.worksheets[0]
        columns = workbook_columns(sheet)
        headers = list(columns.values())
        unknown = {key for key in headers if key not in batch.KNOWN_COLUMNS and not key.startswith('result_')}
        if unknown:
            raise ValueError(f'Unsupported input columns: {sorted(unknown)}')
        entries = [(number, {key: values[index - 1] for index, key in columns.items()}) for number, values in
                   enumerate(sheet.iter_rows(min_row=2, values_only=True), 2)
                   if any(values[index - 1] is not None for index, key in columns.items()
                          if not key.startswith('result_') and not is_storage_column(key))]
    finally:
        book.close()
    if not entries:
        raise ValueError('variable.xlsx has no input rows.')
    defaults = studio_defaults()
    failures = 0
    owners = set()
    plans = []
    naming = request.get('naming') if request['save_stl'] else None
    allocator = None
    if naming:
        from .file_names import NameAllocator
        allocator = NameAllocator(naming['directory'])
    for number, raw in entries:
        inputs = {key: value for key, value in raw.items()
                  if key in batch.KNOWN_COLUMNS and not is_storage_column(key) and not batch.is_blank(value)}
        inputs = {**{key: value for key, value in defaults.items() if key in batch.KNOWN_COLUMNS}, **inputs}
        run_type = str(inputs.pop('type')).lower()
        for script in batch.scripts_for_type(run_type):
            role = 'sheet' if script == batch.SHEET_SCRIPT else 'solid'
            prepared = batch.prepare_row_for_script(batch.pd.Series(inputs), script, run_type)
            output = batch.planned_output(prepared)
            destination = batch.resolved_output(output) if output else path.parent / 'out' / f'row_{number:04d}_{role}.stl'
            key = os.path.normcase(str(destination))
            save = request['save_stl']
            if allocator and save:
                destination = allocator.allocate(inputs, naming['auto'], naming['template'], role)
                key = os.path.normcase(str(destination))
            if save and key in owners:
                raise ValueError(f'Duplicate STL destination: {destination}')
            if save:
                owners.add(key)
            plans.append((number, role, run_type == 'both', prepared, destination, save))
    progress_event(event='plan', jobs=[{'row': number, 'role': role,
                   'tpms': str(inputs['tpms']), 'cell': float(inputs['cell']), 'rd': float(inputs['rd']),
                   'destination': str(destination) if save else '', 'state': 'Waiting'}
                   for number, role, both, inputs, destination, save in plans])
    for job_id, (number, role, both, inputs, destination, save) in enumerate(plans):
        if path.read_bytes() != expected:
            raise ValueError('variable.xlsx changed during generation. Stop and restart.')
        print(f'[ROW {number}] {role}: calculating selected results', flush=True)
        progress_event(event='state', job=job_id, state='Calculating')
        try:
            keep_existing = save and destination.exists()
            if keep_existing:
                print(f'[KEEP] {destination} already exists; recalculating results only.', flush=True)
            with tempfile.TemporaryDirectory(prefix='tpms-multiple-row-') as directory:
                row_request = Path(directory) / 'request.json'
                atomic_json(row_request, {'role': role, 'inputs': inputs, 'destination': str(destination),
                                         'save_stl': bool(save and not keep_existing)})
                command = [sys.executable, '-u', str(Path(__file__).resolve().parents[1] / 'desktop.py'),
                           '--batch-row', str(row_request)]
                subprocess.run(command, check=True, cwd=path.parent)
                metrics = json.loads(row_request.with_name('metrics.json').read_text(encoding='utf-8'))
                public_metrics = public_results(metrics)
                keys = list(dict.fromkeys([*selected, 'analysis_metadata']))
                values = {result_column(key, role, both): public_metrics.get(RESULT_NAMES.get(key, key)) for key in keys}
                expected = record_results(path, number, values, expected)
            print(f'[OK] Excel row {number}: selected results recorded' + (f'; STL: {destination}' if save else ''), flush=True)
            progress_event(event='state', job=job_id, state='Completed')
        except OSError as error:
            saved = f'\nSTL was saved successfully: {destination}\nExcel results were not recorded.' if save and destination.is_file() else ''
            progress_event(event='state', job=job_id, state='Failed', error=str(error) + saved)
            raise OSError('Cannot complete the export or update variable.xlsx. Close Excel and check folder permissions, then retry. ' + str(error)) from error
        except (Exception, SystemExit) as error:
            failures += 1
            print(f'[FAIL] Excel row {number}, {role}: {error}', flush=True)
            progress_event(event='state', job=job_id, state='Failed', error=str(error))
            if path.read_bytes() != expected:
                raise ValueError('variable.xlsx was edited during generation. Remaining jobs stopped.') from error
    print(f'[SUMMARY] jobs={len(plans)}, completed={len(plans)-failures}, failed={failures}', flush=True)
    if failures:
        raise SystemExit(1)
