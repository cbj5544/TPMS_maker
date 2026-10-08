"""Public variable names; engine keys remain compatible with existing CLI calls.

Relative densities and volume ratios are fractions. Density error is explicitly
expressed in percentage points. Surface area includes plates and margins;
specific surface area uses the core envelope volume as its denominator.
"""
INPUT_NAMES = {
    'tpms': 'surface_type', 'kind': 'structure_type', 'type': 'structure_type',
    'cell': 'cell_size_mm', 'nx': 'cell_count_x', 'ny': 'cell_count_y', 'nz': 'cell_count_z',
    'rd': 'target_relative_density', 'res': 'resolution_per_cell',
    'plate_top': 'top_plate_thickness_mm', 'plate_bottom': 'bottom_plate_thickness_mm',
    'plate_top_overlap': 'top_plate_overlap_mm', 'plate_bottom_overlap': 'bottom_plate_overlap_mm',
    'margin': 'margin_mm', 'smooth': 'smoothing_iterations', 'faces': 'target_triangle_count',
    'side': 'strut_region',
}
RESULT_NAMES = {
    **INPUT_NAMES, 'cell_mm': 'cell_size_mm', 'target_rd': 'target_relative_density',
    'achieved_rd': 'achieved_relative_density', 'faces': 'triangle_count',
    'faces_target': 'target_triangle_count', 'smooth_iters': 'smoothing_iterations',
    'plate_top_mm': 'top_plate_thickness_mm', 'plate_bottom_mm': 'bottom_plate_thickness_mm',
    'plate_top_overlap_mm': 'top_plate_overlap_mm', 'plate_bottom_overlap_mm': 'bottom_plate_overlap_mm',
    'tpms_area': 'mesh_area_mm2', 'tpms_volume': 'mesh_volume_mm3',
    'original_volume': 'core_envelope_volume_mm3',
    'specific_surface_area': 'specific_surface_area_per_mm',
    'rd_abs_error': 'relative_density_error_pp',
}
INPUT_ALIASES = {public: old for old, public in INPUT_NAMES.items() if old != 'kind'}
STORAGE_COLUMNS = frozenset({'out', 'out_path', 'output_stl', 'stl_name', 'stl_path',
                             'result_out', 'stl_save'})


def is_storage_column(name):
    """Storage belongs to the export action, not a design or geometry metric."""
    name = str(name).strip()
    if name in STORAGE_COLUMNS:
        return True
    if name.startswith('result_'):
        name = name[len('result_'):]
        for role in ('sheet_', 'solid_', 'strut_'):
            if name.startswith(role):
                name = name[len(role):]
                break
        return name in STORAGE_COLUMNS
    return False


def input_key(name):
    return INPUT_ALIASES.get(name, name)


def public_inputs(values):
    return {INPUT_NAMES.get(key, key): 'strut' if key in ('kind', 'type') and value == 'solid' else value
            for key, value in values.items() if not is_storage_column(key)}


def internal_inputs(values, project=False):
    result = {}
    for key, value in values.items():
        key = input_key(key)
        if project and key == 'type':
            key = 'kind'
        if key in result:
            raise ValueError(f'Duplicate aliases for input variable: {key}')
        result[key] = value
    return result


def public_results(values):
    result = {}
    for key, value in values.items():
        if is_storage_column(key):
            continue
        if key == 'rd_abs_error' and value is not None:
            value = value * 100
        if key in ('kind', 'type') and value == 'solid':
            value = 'strut'
        result[RESULT_NAMES.get(key, key)] = value
    return result


def public_result_frame(frame):
    """Migrate legacy result columns without silently discarding conflicting data."""
    import pandas as pd
    result = pd.DataFrame(index=frame.index)
    for index, key in enumerate(frame.columns):
        if is_storage_column(key):
            continue
        values = frame.iloc[:, index]
        # The old engine result table stored the requested target in `faces`.
        name = 'target_triangle_count' if key == 'faces' else RESULT_NAMES.get(key, key)
        if key == 'rd_abs_error':
            values = values * 100
        if key in ('kind', 'type'):
            values = values.replace({'solid': 'strut'})
        if name in result:
            conflict = result[name].notna() & values.notna() & (result[name] != values)
            if conflict.any():
                raise ValueError(f'Conflicting legacy result columns for {name}; original file was preserved.')
            result[name] = result[name].combine_first(values)
        else:
            result[name] = values
    return result
