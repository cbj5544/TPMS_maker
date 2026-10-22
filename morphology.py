"""Morphometry of the final mesh. All lengths are millimetres.

The outer area is the solid on the six specimen envelope planes (including
plates); inner area is every remaining solid/void interface. Open pore walls
remain inner even when their void network is accessible from outside.
"""
import json
import numpy as np
from scipy import ndimage


METRIC_FIELDS = (
    ('total_surface_area_mm2', 'Total Surface Area (mm²)'),
    ('outer_surface_area_mm2', 'Outer Surface Area (mm²)'),
    ('inner_surface_area_mm2', 'Inner Surface Area (mm²)'),
    ('mean_pore_diameter_mm', 'Mean Pore Diameter (mm)'),
    ('maximum_inscribed_sphere_diameter_mm', 'Maximum Inscribed Sphere Diameter (mm)'),
    ('pore_diameter_std_mm', 'Pore Diameter Standard Deviation (mm)'),
    ('accessible_pore_volume_fraction_pct', 'Accessible Pore Volume Fraction (%)'),
    ('pore_connectivity_x', 'Pore Connectivity X'),
    ('pore_connectivity_y', 'Pore Connectivity Y'),
    ('pore_connectivity_z', 'Pore Connectivity Z'),
    ('mean_gaussian_curvature_per_mm2', 'Mean Gaussian Curvature (mm⁻²)'),
    ('mean_absolute_gaussian_curvature_per_mm2', 'Mean Absolute Gaussian Curvature (mm⁻²)'),
    ('gaussian_curvature_std_per_mm2', 'Gaussian Curvature Standard Deviation (mm⁻²)'),
    ('mean_local_thickness_mm', 'Mean Local Thickness (mm)'),
    ('minimum_local_thickness_mm', 'Minimum Local Thickness (mm)'),
    ('p05_local_thickness_mm', '5th Percentile Local Thickness (mm)'),
    ('analysis_voxel_size_mm', 'Analysis Voxel Size (mm)'),
    ('pore_diameter_histogram', 'Pore Diameter Distribution (JSON)'),
    ('gaussian_curvature_histogram', 'Gaussian Curvature Distribution (JSON)'),
    ('pore_networks', 'Pore Networks (JSON)'),
    ('analysis_metadata', 'Analysis Methods / Status (JSON)'),
)
METRIC_COLUMNS = tuple(key for key, _ in METRIC_FIELDS)
MAX_ANALYSIS_VOXELS = 24_000_000
MAX_SPHERE_WORK = 10_000_000_000


def encode(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':'))


def histogram(values, weights=None):
    counts, edges = np.histogram(values, bins=20, weights=weights)
    return {'bin_edges': edges.tolist(),
            'fraction_pct': (counts / counts.sum() * 100).tolist()}


def surface_partition(mesh, bounds):
    triangles = mesh.triangles
    tolerance = max(1e-7, float(np.max(np.ptp(bounds, axis=0))) * 1e-7)
    outer = np.zeros(len(triangles), dtype=bool)
    for axis in range(3):
        for end in range(2):
            outer |= np.all(np.abs(triangles[:, :, axis] - bounds[end, axis]) <= tolerance, axis=1)
    return outer


def gaussian_statistics(mesh, outer):
    """Angle deficit / barycentric area on complete interior vertex stars.

    Final processing and repair can change the implicit surface, so use the
    final mesh rather than derivatives of the original ideal TPMS function.
    Exclude cut vertices and their neighbouring stars to avoid crease defects.
    """
    faces = mesh.faces
    area = np.bincount(faces.ravel(), weights=np.repeat(mesh.area_faces / 3, 3),
                       minlength=len(mesh.vertices))
    angle = np.bincount(faces.ravel(), weights=mesh.face_angles.ravel(),
                        minlength=len(mesh.vertices))
    excluded = np.zeros(len(area), dtype=bool)
    excluded[np.unique(faces[outer])] = True
    excluded[np.unique(faces[np.any(excluded[faces], axis=1)])] = True
    valid = ~excluded & (area > 0)
    if not np.any(valid):
        raise ValueError('No complete interior surface stars remain after excluding cut edges.')
    k = (2 * np.pi - angle[valid]) / area[valid]
    w = area[valid]
    mean = float(np.average(k, weights=w))
    return {
        'mean_gaussian_curvature_per_mm2': mean,
        'mean_absolute_gaussian_curvature_per_mm2': float(np.average(np.abs(k), weights=w)),
        'gaussian_curvature_std_per_mm2': float(np.sqrt(np.average((k-mean)**2, weights=w))),
        'gaussian_curvature_histogram': encode(histogram(k, w)),
    }, float(w.sum())


def sample_mesh(mesh, bounds, requested_pitch):
    """Cell-centre parity sampling, with all closed cavities preserved."""
    extent = bounds[1] - bounds[0]
    pitch = float(requested_pitch)
    shape = np.maximum(1, np.ceil(extent / pitch).astype(int))
    if np.prod(shape, dtype=np.int64) > MAX_ANALYSIS_VOXELS:
        raise ValueError(f'Analysis needs {int(np.prod(shape)):,} voxels; limit '
                         f'{MAX_ANALYSIS_VOXELS:,}. Reduce generation resolution or specimen size. '
                         'No automatic coarsening was applied.')
    # Equal-volume cells tile the exact specimen envelope, including fractional margins.
    spacing = extent / shape
    axes = [bounds[0, a] + (np.arange(shape[a]) + .5) * spacing[a] for a in range(3)]
    solid = np.zeros(tuple(shape), dtype=bool)
    yy, zz = np.meshgrid(axes[1], axes[2], indexing='ij')
    yz = np.column_stack((yy.ravel(), zz.ravel()))
    # Off-grid rays avoid mesh vertex/edge coincidences; perturbation is sub-voxel.
    tolerance = float(np.min(spacing)) * 1e-7
    for start in range(0, len(yz), 256):
        points = yz[start:start+256]
        origins = np.column_stack((np.full(len(points), bounds[0, 0]-pitch),
                                   points + tolerance * np.array([.371, .613])))
        directions = np.zeros_like(origins); directions[:, 0] = 1
        locations, rays, _ = mesh.ray.intersects_location(origins, directions, multiple_hits=True)
        for ray in np.unique(rays):
            hits = np.sort(locations[rays == ray, 0])
            hits = hits[np.r_[True, np.diff(hits) > tolerance]]
            if len(hits) % 2:
                raise ValueError('Odd ray intersection count; final mesh cannot be sampled reliably.')
            inside = np.searchsorted(hits, axes[0], side='right') % 2 == 1
            j, k = np.unravel_index(start + int(ray), tuple(shape[1:]))
            solid[:, j, k] = inside
    return solid, spacing


def phase_radii(phase, spacing):
    # Digital EDT uses opposite-phase voxel centres; planar envelope distances
    # use exact half-cell offsets. These are voxel approximations, not mesh SDFs.
    radius = ndimage.distance_transform_edt(np.pad(phase, 1), sampling=spacing)[1:-1, 1:-1, 1:-1]
    for axis, step in enumerate(spacing):
        coordinates = (np.arange(phase.shape[axis]) + .5) * step
        distance = np.minimum(coordinates, phase.shape[axis]*step - coordinates)
        shape = [1, 1, 1]; shape[axis] = -1
        np.minimum(radius, distance.reshape(shape), out=radius)
    radius[~phase] = 0
    return radius


def local_thickness(phase, spacing, radius=None, work_limit=MAX_SPHERE_WORK):
    """Largest containing ball at every voxel, not twice the local EDT.

    Enumerate every digital ball in descending radius. A safe containment test
    prunes balls contained in an immediate neighbour's ball. Rasterization
    assigns the maximum diameter to all same-phase centres inside each ball.
    A work limit fails explicitly rather than returning a partial statistic.
    """
    radius = phase_radii(phase, spacing) if radius is None else radius
    candidates = phase.copy()
    for axis in range(3):
        for shift in (-1, 1):
            neighbour = np.roll(radius, shift, axis=axis)
            edge = [slice(None)] * 3; edge[axis] = 0 if shift == 1 else -1
            neighbour[tuple(edge)] = 0
            candidates &= neighbour + 1e-12 < radius + spacing[axis]
    centres = np.argwhere(candidates)
    radii = radius[tuple(centres.T)]
    order = np.argsort(-radii)
    output = np.zeros(phase.shape, dtype=np.float64)
    work = 0
    for index in order:
        centre, r = centres[index], radii[index]
        reach = np.floor(r / spacing + 1e-10).astype(int)
        lower = np.maximum(0, centre-reach)
        upper = np.minimum(phase.shape, centre+reach+1)
        work += int(np.prod(upper-lower))
        if work > work_limit:
            raise ValueError(f'Containing-sphere computation exceeded {work_limit:,} voxel visits. '
                             'No partial thickness statistics were reported.')
        box = tuple(slice(a, b) for a, b in zip(lower, upper))
        region = output[box]
        needed = phase[box] & (region == 0)
        if not needed.any():
            continue
        delta = [(np.arange(lower[a], upper[a])-centre[a])*spacing[a] for a in range(3)]
        d2 = delta[0][:, None, None]**2 + delta[1][None, :, None]**2 + delta[2][None, None, :]**2
        region[needed & (d2 <= r*r + 1e-12)] = 2*r
    if np.any(output[phase] == 0):
        raise ValueError('Containing-sphere map is incomplete.')
    return output


def connectivity(void):
    labels, count = ndimage.label(void, structure=ndimage.generate_binary_structure(3, 1))
    sizes = np.bincount(labels.ravel(), minlength=count+1); sizes[0] = 0
    accessible = set()
    spans = []
    for axis in range(3):
        low = set(np.unique(np.take(labels, 0, axis=axis))) - {0}
        high = set(np.unique(np.take(labels, -1, axis=axis))) - {0}
        accessible |= low | high
        spans.append(low & high)
    networks = [{'network_id': i, 'voxel_count': int(sizes[i]),
                 'pore_volume_fraction_pct': float(sizes[i]/void.sum()*100),
                 'accessible': i in accessible,
                 **{f'connectivity_{a}': i in span for a, span in zip('xyz', spans)}}
                for i in range(1, count+1)]
    return labels, networks, {
        'accessible_pore_volume_fraction_pct': float(sum(sizes[i] for i in accessible)/void.sum()*100),
        **{f'pore_connectivity_{a}': bool(span) for a, span in zip('xyz', spans)},
    }


def analyze_mesh(mesh, requested_pitch, detailed=True):
    result = {key: None for key in METRIC_COLUMNS}
    bounds = np.asarray(mesh.metadata.get('clip_bounds', mesh.bounds), dtype=float)
    metadata = {
        'status': {}, 'requested_voxel_size_mm': float(requested_pitch),
        'surface_definition': 'outer = solid faces on six envelope planes; inner = remaining solid/void interface; includes plates and margins',
        'voxel_method': 'final-mesh ray parity at equal-volume cell centres; no automatic coarsening',
        'sphere_method': 'Euclidean distance to opposite-phase voxel centres, limited by exact envelope; descending containing-ball rasterization',
        'boundary': 'finite specimen; balls clipped by six envelope planes for both phases; no periodic extension',
        'connectivity': '6-neighbour face connectivity inside specimen; no exterior bypass',
        'curvature_method': 'final-mesh angle deficit / barycentric vertex area; area-weighted; exclude cap vertices and one neighbouring ring',
        'implicit_curvature_fallback_reason': 'smoothing, clipping and mesh repair may change the original implicit boundary',
        'accuracy': 'voxel and mesh approximations; repeat at finer resolution to assess convergence; unresolved thin structures may disappear',
        'bounds_mm': bounds.tolist(),
    }
    outer = surface_partition(mesh, bounds)
    result.update(total_surface_area_mm2=float(mesh.area),
                  outer_surface_area_mm2=float(mesh.area_faces[outer].sum()),
                  inner_surface_area_mm2=float(mesh.area_faces[~outer].sum()))
    try:
        stats, used_area = gaussian_statistics(mesh, outer)
        result.update(stats)
        metadata['curvature_sample_area_mm2'] = used_area
        metadata['status']['curvature'] = 'ok'
    except (ValueError, RuntimeError) as error:
        metadata['status']['curvature'] = str(error)
    try:
        if not detailed:
            raise ValueError('Preview: pore and thickness analysis deferred until Generate Final.')
        if not mesh.is_watertight or not mesh.is_volume:
            raise ValueError('Final mesh must be watertight with consistent solid orientation.')
        print('[Analysis] Sampling final mesh', flush=True)
        solid, spacing = sample_mesh(mesh, bounds, requested_pitch)
        metadata['grid_shape'] = list(solid.shape)
        metadata['spacing_mm'] = spacing.tolist()
        metadata['sampled_solid_volume_mm3'] = float(solid.sum()*np.prod(spacing))
        metadata['mesh_volume_mm3'] = float(abs(mesh.volume))
        metadata['status']['sampling'] = 'ok'
        # Scalar reports the largest actual step; all three spacings are recorded.
        result['analysis_voxel_size_mm'] = float(max(spacing))
        void = ~solid
        if not void.any():
            metadata['status']['pores'] = 'No void voxels at this resolution.'
        else:
            labels, networks, stats = connectivity(void)
            result.update(stats)
            radii = phase_radii(void, spacing)
            result['maximum_inscribed_sphere_diameter_mm'] = float(2*radii.max())
            for item in networks:
                item['volume_mm3'] = float(item['voxel_count']*np.prod(spacing))
            try:
                print('[Analysis] Pore containing spheres', flush=True)
                thickness = local_thickness(void, spacing, radii)
                values = thickness[void]
                result.update(mean_pore_diameter_mm=float(values.mean()),
                              pore_diameter_std_mm=float(values.std()),
                              pore_diameter_histogram=encode(histogram(values)))
                for item in networks:
                    selected = labels == item['network_id']
                    values = thickness[selected]
                    item.update(mean_pore_diameter_mm=float(values.mean()),
                                pore_diameter_std_mm=float(values.std()),
                                maximum_inscribed_sphere_diameter_mm=float(2*radii[selected].max()),
                                pore_diameter_histogram=histogram(values))
                metadata['status']['pores'] = 'ok'
            except (ValueError, RuntimeError) as error:
                metadata['status']['pores'] = str(error)
                for item in networks:
                    item['diameter_status'] = str(error)
            result['pore_networks'] = encode(networks)
        if not solid.any():
            metadata['status']['thickness'] = 'No solid voxels at this resolution.'
        else:
            try:
                print('[Analysis] Solid containing spheres', flush=True)
                values = local_thickness(solid, spacing)[solid]
                result.update(mean_local_thickness_mm=float(values.mean()),
                              minimum_local_thickness_mm=float(values.min()),
                              p05_local_thickness_mm=float(np.percentile(values, 5)))
                metadata['status']['thickness'] = 'ok'
            except (ValueError, RuntimeError) as error:
                metadata['status']['thickness'] = str(error)
    except (ValueError, RuntimeError, MemoryError) as error:
        metadata['status']['sampling'] = str(error)
    result['analysis_metadata'] = encode(metadata)
    return result


def add_analysis_sheets(book, report, prefix=''):
    """Export distributions as numeric cells and native editable Excel charts."""
    from openpyxl.chart import BarChart, Reference
    for key, title, x_label, y_label in (
        ('pore_diameter_histogram', 'Pore Distribution', 'Pore Diameter (mm)', 'Pore Volume Fraction (%)'),
        ('gaussian_curvature_histogram', 'Curvature Distribution', 'Gaussian Curvature (mm⁻²)', 'Surface Area Fraction (%)'),
    ):
        if not report.get(key):
            continue
        data = json.loads(report[key])
        sheet_title = (prefix + title)[:31]
        if sheet_title in book.sheetnames:
            del book[sheet_title]
        page = book.create_sheet(sheet_title)
        page.append(['Bin Lower', 'Bin Upper', x_label, y_label])
        edges = data['bin_edges']
        for a, b, fraction in zip(edges[:-1], edges[1:], data['fraction_pct']):
            page.append([a, b, (a+b)/2, fraction])
        chart = BarChart(); chart.title = title
        chart.x_axis.title = x_label; chart.y_axis.title = y_label
        chart.add_data(Reference(page, min_col=4, min_row=1, max_row=page.max_row), titles_from_data=True)
        chart.set_categories(Reference(page, min_col=3, min_row=2, max_row=page.max_row))
        chart.gapWidth = 0
        page.add_chart(chart, 'F2')
    if report.get('pore_networks'):
        title = (prefix + 'Pore Networks')[:31]
        if title in book.sheetnames:
            del book[title]
        page = book.create_sheet(title)
        networks = json.loads(report['pore_networks'])
        keys = list(dict.fromkeys(key for item in networks for key in item if key != 'pore_diameter_histogram'))
        page.append(keys)
        for item in networks:
            page.append([encode(item.get(key)) if isinstance(item.get(key), (dict, list)) else item.get(key) for key in keys])
        # Network histograms remain numeric, including their independent bin edges.
        page.append([])
        page.append(['network_id', 'Pore Diameter Lower (mm)', 'Pore Diameter Upper (mm)', 'Pore Volume Fraction (%)'])
        for item in networks:
            data = item.get('pore_diameter_histogram')
            if data:
                edges = data['bin_edges']
                for a, b, fraction in zip(edges[:-1], edges[1:], data['fraction_pct']):
                    page.append([item['network_id'], a, b, fraction])
    if report.get('analysis_metadata'):
        title = (prefix + 'Analysis Methods')[:31]
        if title in book.sheetnames:
            del book[title]
        page = book.create_sheet(title)
        page.append(['Property', 'Value'])
        for key, value in json.loads(report['analysis_metadata']).items():
            page.append([key, encode(value) if isinstance(value, (list, dict)) else value])


def excel_value(book, value, reference):
    """Excel cells truncate at 32767 characters; retain long JSON in chunks."""
    if not isinstance(value, str) or len(value) <= 32767:
        return value
    name = 'Analysis JSON Data'
    if name in book.sheetnames:
        page = book[name]
    else:
        page = book.create_sheet(name)
        page.append(['Reference', 'Chunk Index', 'JSON Text (concatenate in order)'])
    for index, start in enumerate(range(0, len(value), 30000)):
        page.append([reference, index, value[start:start+30000]])
    return f'See {name}: {reference}'


def read_result_table(path):
    """Reassemble long JSON before rewriting the legacy combined results file."""
    import pandas as pd
    with pd.ExcelFile(path) as book:
        frame = pd.read_excel(book, sheet_name='Results' if 'Results' in book.sheet_names else 0)
        if 'Analysis JSON Data' in book.sheet_names:
            chunks = pd.read_excel(book, sheet_name='Analysis JSON Data')
            mapping = {}
            for reference, group in chunks.groupby('Reference', sort=False):
                mapping[f'See Analysis JSON Data: {reference}'] = ''.join(group.sort_values('Chunk Index')['JSON Text (concatenate in order)'].astype(str))
            for column in frame.columns:
                frame[column] = frame[column].map(lambda v: mapping.get(v, v) if isinstance(v, str) else v)
        return frame
