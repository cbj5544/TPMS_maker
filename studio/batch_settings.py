"""Multiple-design inputs and atomic updates of the existing batch workbook."""
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from itertools import product
import math
import os
from pathlib import Path
import re
import tempfile

from openpyxl import Workbook, load_workbook
from .model import Design, SHAPES
from variable_names import INPUT_NAMES, input_key, internal_inputs, is_storage_column

MAX_COMBINATIONS = 10000
# key, displayed name, kind, input hint
VARIABLES = (
    ('tpms', 'Surface Type', 'surface', 'Gyroid, Diamond'),
    ('kind', 'Structure Type', 'structure', 'Sheet, Strut'),
    ('cell', 'Cell Size (mm)', 'number', '2.5, 5.0'),
    ('nx', 'Cells along X', 'integer', '1, 2'),
    ('ny', 'Cells along Y', 'integer', '1, 2'),
    ('nz', 'Cells along Z', 'integer', '1, 2'),
    ('rd', 'Target Relative Density (%)', 'number', 'range(20, 10, 40)'),
    ('res', 'Resolution per Cell', 'integer', '32, 64'),
    ('plate_top', 'Top Plate Thickness (mm)', 'number', '0, 1'),
    ('plate_top_overlap', 'Top Plate Overlap (mm)', 'number', '0, 0.1'),
    ('plate_bottom', 'Bottom Plate Thickness (mm)', 'number', '0, 1'),
    ('plate_bottom_overlap', 'Bottom Plate Overlap (mm)', 'number', '0, 0.1'),
    ('margin', 'Margin (mm)', 'number', '0, 0.5'),
    ('smooth', 'Smoothing Steps', 'integer', '0, 1'),
    ('faces', 'Target Triangle Count', 'integer', '0, 5000'),
    ('side', 'Strut Region', 'region', 'neg, pos'),
    ('custom_expression', 'Custom Expression', 'expression', 'One formula; uses the default if omitted'),
)
SPECS = {key: (title, kind, hint) for key, title, kind, hint in VARIABLES}


def parse_values(key, text):
    title, kind, _ = SPECS[key]
    text = text.strip()
    if not text:
        raise ValueError(f'{title}: Enter at least one value.')
    if kind == 'expression':
        return [text]
    if kind not in ('number', 'integer'):
        aliases = ({**{name.lower(): code for code, name in SHAPES.items()},
                    **{code: code for code in SHAPES}} if kind == 'surface' else
                   {'sheet': 'sheet', 'strut': 'strut', 'solid': 'strut'} if kind == 'structure' else
                   {'neg': 'neg', 'negative': 'neg', 'pos': 'pos', 'positive': 'pos'})
        try:
            return list(dict.fromkeys(aliases[value.strip().lower()] for value in text.split(',')))
        except KeyError as error:
            raise ValueError(f'{title}: Unknown value {error.args[0]!r}.') from None
    try:
        match = re.fullmatch(r'range\s*\(\s*([^,]+),\s*([^,]+),\s*([^,]+)\s*\)', text, re.I)
        if match:
            start, step, end = (Decimal(value.strip()) for value in match.groups())
            if not all(value.is_finite() for value in (start, step, end)):
                raise ValueError('Use finite numbers.')
            if not step or (end - start) * step < 0:
                raise ValueError('The step must be nonzero and point toward the end.')
            count = int((end - start) / step) + 1
            if count > MAX_COMBINATIONS:
                raise ValueError(f'Use at most {MAX_COMBINATIONS:,} values.')
            values = [start + step * i for i in range(count)]
        else:
            values = [Decimal(re.sub(r'\s*(mm|%)\s*$', '', part.strip(), flags=re.I))
                      for part in text.split(',')]
        if not all(value.is_finite() for value in values):
            raise ValueError('Use finite numbers.')
        if kind == 'integer' and any(value != value.to_integral_value() for value in values):
            raise ValueError('Use whole numbers.')
        result = [int(value) if kind == 'integer' else float(value) for value in values]
        if key == 'rd':
            result = [value / 100 for value in result]
        return list(dict.fromkeys(result))
    except (InvalidOperation, OverflowError, ValueError) as error:
        message = 'Use comma-separated numbers or range(start, step, end).' if isinstance(error, InvalidOperation) else str(error)
        raise ValueError(f'{title}: {message}') from None


def combination_rows(inputs):
    if not inputs:
        raise ValueError('Select at least one variable.')
    keys = list(inputs)
    values = [parse_values(key, inputs[key]) for key in keys]
    count = math.prod(len(items) for items in values)
    if count > MAX_COMBINATIONS:
        raise ValueError(f'{count:,} combinations; use at most {MAX_COMBINATIONS:,}.')
    rows = []
    for combination in product(*values):
        selected = dict(zip(keys, combination))
        Design.from_dict(selected).for_job(False)
        row = dict(selected)
        row['type'] = 'solid' if row.pop('kind', 'sheet') == 'strut' else 'sheet'
        rows.append(row)
    return rows


def studio_defaults():
    defaults = asdict(Design())
    defaults['type'] = 'sheet'
    defaults.pop('kind')
    return defaults


def ensure_workbook_writable(path):
    """Check Windows sharing permissions without writing or changing the file."""
    path = Path(path)
    if os.name != 'nt' or not path.exists():
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    # Atomic replacement requires DELETE access as well as write access.
    handle = kernel.CreateFileW(str(path.resolve()), 0x40010000, 7, None, 3, 128, None)
    if handle == ctypes.c_void_p(-1).value:
        code = ctypes.get_last_error()
        raise PermissionError(f'Cannot update {path.name}. Close this workbook in Excel and other programs, then retry. '
                              f'If it is already closed, check that the file and folder are writable. (Windows error {code})')
    kernel.CloseHandle(handle)


def _save_atomic(workbook, path):
    try:
        ensure_workbook_writable(path)
    except Exception:
        workbook.close()
        raise
    fd, temporary = tempfile.mkstemp(prefix='.tpms-variables-', suffix='.xlsx', dir=path.parent)
    os.close(fd)
    try:
        workbook.save(temporary)
        workbook.close()
        os.replace(temporary, path)
    except PermissionError as error:
        raise PermissionError(f'Cannot update {path.name}. Close this workbook in Excel and other programs, '
                              'then retry. Check file and folder write permissions if it is already closed.') from error
    finally:
        workbook.close()
        if os.path.exists(temporary):
            os.unlink(temporary)


def workbook_columns(sheet):
    """Preserve column positions while ignoring empty/formatted Excel columns."""
    from openpyxl.utils import get_column_letter
    columns = {}
    blanks = []
    for index, cell in enumerate(next(sheet.iter_rows(min_row=1, max_row=1), ()), 1):
        name = input_key(str(cell.value).strip()) if cell.value is not None else ''
        if not name:
            blanks.append(index)
        elif name in columns.values():
            raise ValueError(f'variable.xlsx: Duplicate column name "{name}" at {get_column_letter(index)}1. Rename or remove it.')
        else:
            columns[index] = name
    if blanks:
        for row in sheet.iter_rows(min_row=2):
            for index in blanks:
                cell = row[index - 1]
                if cell.value is not None and str(cell.value).strip():
                    raise ValueError(f'variable.xlsx: Column {get_column_letter(index)} has data at row {cell.row} but no name. Add its variable name in row 1.')
    return columns


def remove_storage_columns(sheet):
    """Remove only obsolete storage columns; retain every other cell and sheet."""
    indexes = [cell.column for cell in sheet[1] if is_storage_column(cell.value)]
    for index in reversed(indexes):
        sheet.delete_cols(index)
    return len(indexes)


def append_rows(path, rows):
    path = Path(path)
    rows = [{key: value for key, value in internal_inputs(row).items()
             if not is_storage_column(key)} for row in rows]
    workbook = load_workbook(path) if path.exists() else Workbook()
    try:
        sheet = workbook.worksheets[0]
        remove_storage_columns(sheet)
        columns = workbook_columns(sheet)
        headers = [columns.get(index) for index in range(1, max(columns, default=0) + 1)]
        additions = list(dict.fromkeys(key for row in rows for key in row))
        for key in additions:
            if key not in headers:
                headers.append(key)
                name = INPUT_NAMES.get(key, key)
                sheet.cell(1, len(headers), name)
                sheet.column_dimensions[sheet.cell(1, len(headers)).column_letter].width = max(20, len(name) + 2)
        last = max((i for i, row in enumerate(sheet.iter_rows(values_only=True), 1)
                    if any(value is not None for value in row)), default=1)
        for index, row in enumerate(rows, 1):
            values = row
            for column, key in enumerate(headers, 1):
                if key is not None:
                    value = values.get(key)
                    if key == 'type' and value == 'solid':
                        value = 'strut'
                    cell = sheet.cell(last + index, column, value)
                    if key == 'rd':
                        cell.number_format = '0.00%'
        _save_atomic(workbook, path)
        return len(rows)
    except Exception:
        workbook.close()
        raise


def reset_rows(path):
    path = Path(path)
    if not path.exists():
        return
    workbook = load_workbook(path)
    try:
        sheet = workbook.worksheets[0]
        sheet.delete_rows(1, sheet.max_row)
        _save_atomic(workbook, path)
    except Exception:
        workbook.close()
        raise
