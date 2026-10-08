"""User-facing name tokens and collision-free STL destinations."""
from pathlib import Path
import re
from .batch_settings import VARIABLES, studio_defaults
from .model import SHAPES
from variable_names import INPUT_NAMES, internal_inputs

NAME_FIELDS = [(key, title) for key, title, _, _ in VARIABLES if key != 'custom_expression']
ALIASES = {}
for key, title in NAME_FIELDS:
    for alias in (key, title, re.sub(r'\s*\([^)]*\)', '', title)):
        ALIASES[' '.join(alias.lower().split())] = key


# Accept both canonical and previously used filename tokens.
for key, public in INPUT_NAMES.items():
    ALIASES[public] = 'kind' if key == 'type' else key
ALIASES['structure'] = 'kind'
ALIASES['target density'] = 'rd'
ALIASES['target density (%)'] = 'rd'
ALIASES['resolution / cell'] = 'res'
for old_title, key in [('Top Plate', 'plate_top'), ('Bottom Plate', 'plate_bottom'),
                       ('Top Overlap', 'plate_top_overlap'), ('Bottom Overlap', 'plate_bottom_overlap'),
                       ('Target Triangles', 'faces')]:
    ALIASES[old_title.lower()] = key
    ALIASES[(old_title + ' (mm)').lower()] = key

def render_name(template, inputs, role=None):
    inputs = internal_inputs(inputs)
    values = {**studio_defaults(), **inputs}
    def token(match):
        alias = ' '.join(match.group(1).lower().split())
        if alias not in ALIASES:
            raise ValueError(f'Unknown name variable: [{match.group(1)}]. Use Insert Variable.')
        key = ALIASES[alias]
        if key == 'kind':
            value = role or inputs.get('kind', values.get('type', 'sheet'))
            return 'Sheet' if value == 'sheet' else 'Strut' if value in ('solid', 'strut') else 'Both'
        value = values[key]
        if key == 'tpms':
            return SHAPES.get(value, str(value))
        if key == 'rd':
            value = float(value) * 100
        return f'{value:.10g}' if isinstance(value, (int, float)) else str(value)
    name = re.sub(r'\[([^\[\]]+)\]', token, template.strip())
    if '[' in name or ']' in name:
        raise ValueError('Incomplete name variable. Use Insert Variable.')
    if name.lower().endswith('.stl'):
        name = name[:-4]
    if not name or name.endswith((' ', '.')) or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise ValueError('Use a file name without path separators or Windows-invalid characters.')
    if name.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}:
        raise ValueError('This file name is reserved by Windows.')
    if len(name + '.stl') > 255:
        raise ValueError('The file name is too long.')
    return name


class NameAllocator:
    def __init__(self, directory):
        self.directory = Path(directory).expanduser().resolve()
        if self.directory.exists() and not self.directory.is_dir():
            raise ValueError('The save path must be a folder.')
        self.used = {item.name.lower() for item in self.directory.iterdir()} if self.directory.exists() else set()
        numbers = [int(match.group(1)) for name in self.used if (match := re.fullmatch(r'tpms(\d+)\.stl', name))]
        self.next_number = max(numbers, default=0) + 1

    def allocate(self, inputs, auto=True, template='', role=None):
        if auto:
            stem = f'tpms{self.next_number}'
            self.next_number += 1
        else:
            stem = render_name(template, inputs, role)
        name = stem + '.stl'
        suffix = 2
        while name.lower() in self.used:
            name = f'{stem}_{suffix}.stl'
            suffix += 1
        if len(name) > 255:
            raise ValueError('The file name is too long. Shorten the template.')
        self.used.add(name.lower())
        return self.directory / name
