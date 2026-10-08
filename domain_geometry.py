"""Cell-centred sampling and explicit physical clipping of TPMS domains."""
import numpy as np
from skimage import measure
import trimesh
from scipy import ndimage
from time import perf_counter


OVERSCAN_VOXELS = 3


def field_is_periodic(field, period):
    for axis in range(3):
        a = [slice(None)]*3; b = a.copy()
        a[axis] = slice(None,-period); b[axis] = slice(period,None)
        if not np.allclose(field[tuple(a)],field[tuple(b)],atol=1e-6,rtol=1e-6):
            return False
    return True


def periodic_gradient(field, steps, period=None):
    gradients = list(np.gradient(field, *steps, edge_order=1))
    if period:
        for axis, step in enumerate(steps):
            first = (np.take(field, 1, axis=axis) - np.take(field, period-1, axis=axis)) / (2*step)
            last = (np.take(field, -period, axis=axis) - np.take(field, -2, axis=axis)) / (2*step)
            index = [slice(None)]*3
            index[axis] = 0
            gradients[axis][tuple(index)] = first
            index[axis] = -1
            gradients[axis][tuple(index)] = last
    return gradients


def smooth_field(field, sigma, period=None, axes=(0, 1, 2)):
    if not sigma:
        return field
    # Periodic ghost samples for the filter do not change the 3h mesh envelope.
    radius = int(4 * sigma + .5)
    expanded = field
    if period:
        for axis in axes:
            n = expanded.shape[axis]
            index = np.arange(-radius, n+radius)
            index[index < 0] += period * int(np.ceil(radius/period))
            high = index >= n
            index[high] -= period * np.ceil((index[high]-n+1)/period).astype(int)
            expanded = np.take(expanded, index, axis=axis)
    expanded = ndimage.gaussian_filter(expanded, sigma=float(sigma)).astype(np.float32)
    if period and radius:
        selection = tuple(slice(radius, -radius) if axis in axes else slice(None) for axis in range(3))
        expanded = expanded[selection]
    return expanded


def make_grid(cell_size_mm, n_cells, res_per_cell, margin_mm=0.0, overscan=0):
    step = float(cell_size_mm) / int(res_per_cell)
    extra = (int(np.ceil(margin_mm / step)) if margin_mm > 0 else 0) + int(overscan)
    axes = []
    for cells in n_cells:
        count = int(res_per_cell * cells) + 2 * extra
        if count < 10:
            raise ValueError("Grid too small. Increase resolution or cell counts.")
        start = -0.5 * cell_size_mm * cells - extra * step + 0.5 * step
        axes.append((start + np.arange(count, dtype=np.float64) * step) / cell_size_mm)
    return (*np.meshgrid(*axes, indexing="ij"), (step, step, step))


def domain_bounds(cell, counts, margin=0.0, plate_bottom=0.0, plate_top=0.0):
    half = np.asarray(counts, dtype=np.float64) * float(cell) * 0.5 + float(margin)
    bounds = np.stack((-half, half))
    bounds[0, 2] -= float(plate_bottom)
    bounds[1, 2] += float(plate_top)
    return bounds


def mesh_in_domain(field, spacing, origin, bounds, pad=3, step_size=1):
    """Extract the oversized surface, then intersect triangles with six planes.

    The constant guard only closes the *oversized* mesh; all of that guard is
    discarded by exact plane clipping. Caps are triangulated planar polygons.
    """
    started = perf_counter()
    step_size = max(1, int(step_size))
    padding = max(step_size, int(pad))
    padding = int(np.ceil(padding / step_size)) * step_size
    origin = np.asarray(origin, dtype=np.float64) - padding * np.asarray(spacing)
    values = np.pad(field.astype(np.float32, copy=False), padding,
                    constant_values=float(np.max(np.abs(field))) + max(spacing))
    verts, faces, _, _ = measure.marching_cubes(
        values, level=0.0, spacing=spacing, allow_degenerate=False, step_size=step_size,
    )
    verts += origin
    plane_tol = max(1e-8, float(np.max(bounds[1]-bounds[0]))*1e-7)
    for axis in range(3):
        for end in (0,1):
            near = np.abs(verts[:,axis]-bounds[end,axis]) < plane_tol
            verts[near,axis] = bounds[end,axis]
    mesh = trimesh.Trimesh(verts, faces, process=True)
    oversized = mesh
    extracted = perf_counter()
    for axis in range(3):
        for end, direction in ((0, 1), (1, -1)):
            normal = np.zeros(3)
            normal[axis] = direction
            point = np.zeros(3)
            point[axis] = bounds[end, axis]
            mesh = mesh.slice_plane(point, normal, cap=False)
            for a in range(3):
                for e in (0,1):
                    near = np.abs(mesh.vertices[:,a]-bounds[e,a]) < plane_tol
                    mesh.vertices[near,a] = bounds[e,a]
            mesh.merge_vertices(digits_vertex=9)
            mesh.update_faces(np.all(np.diff(np.sort(mesh.faces,axis=1),axis=1)!=0,axis=1))
            mesh.remove_unreferenced_vertices()
    mesh = close_planar_cuts(mesh, oversized, bounds)
    print(f"[Timing] oversized extraction={extracted-started:.3f}s plane clipping={perf_counter()-extracted:.3f}s", flush=True)
    return mesh


def close_planar_cuts(surface, oversized, bounds):
    """Cap all six planes after clipping, avoiding cap-diagonal edge artefacts."""
    from shapely.geometry import box, Polygon
    from trimesh.path.polygons import edges_to_polygons
    from scipy.spatial import cKDTree
    vertices = [np.asarray(surface.vertices)]
    faces = [np.asarray(surface.faces)]
    offset = len(vertices[0])
    tol = max(1e-8, float(np.max(bounds[1]-bounds[0])) * 1e-7)
    for axis in range(3):
        cols = [a for a in range(3) if a != axis]
        rectangle = box(bounds[0, cols[0]], bounds[0, cols[1]], bounds[1, cols[0]], bounds[1, cols[1]])
        for end in (0, 1):
            point = np.zeros(3); point[axis] = bounds[end, axis]
            normal = np.zeros(3); normal[axis] = 1
            section = oversized.section(plane_origin=point, plane_normal=normal)
            if section is None:
                continue
            edges = np.vstack([np.column_stack((e.points[:-1], e.points[1:])) for e in section.entities])
            polygons = edges_to_polygons(edges, section.vertices[:, cols])
            boundary = surface.vertices[np.abs(surface.vertices[:, axis]-point[axis]) < tol][:, cols]
            for polygon in polygons:
                clipped = polygon.intersection(rectangle)
                parts = list(clipped.geoms) if hasattr(clipped, "geoms") else [clipped]
                for part in parts:
                    if part.geom_type != "Polygon" or part.area < tol*tol:
                        continue
                    rings = [np.asarray(part.exterior.coords)[:-1]] + [np.asarray(r.coords)[:-1] for r in part.interiors]
                    rebuilt = []
                    for ring in rings:
                        # Keep every surface-edge vertex in the cap boundary (no T junctions).
                        a = ring; delta = np.roll(ring, -1, axis=0)-a
                        lengths = np.einsum("ij,ij->i", delta, delta)
                        if len(boundary):
                            # Avoid a dense boundary-vertex × segment matrix on large caps.
                            _, candidate = cKDTree(a+.5*delta).query(boundary,k=min(8,len(a)))
                            candidate = np.asarray(candidate).reshape(len(boundary),-1)
                            long = np.flatnonzero(lengths>np.median(lengths)*16)
                            if len(long):
                                candidate = np.column_stack((candidate,np.broadcast_to(long,(len(boundary),len(long)))))
                            start = a[candidate]; direction = delta[candidate]
                            t = np.einsum("nsi,nsi->ns", boundary[:,None,:]-start, direction)/lengths[candidate]
                            t = np.clip(t, 0, 1)
                            distance = np.linalg.norm(boundary[:,None,:]-(start+t[:,:,None]*direction), axis=2)
                            position = distance.argmin(axis=1)
                            nearest = candidate[np.arange(len(boundary)),position]
                            good = distance[np.arange(len(boundary)), position] < tol
                            additions_by_segment = {}
                            for i, vertex in zip(nearest[good],boundary[good]):
                                additions_by_segment.setdefault(int(i),[]).append(vertex)
                        sequence = []
                        for i in range(len(ring)):
                            additions = np.asarray(additions_by_segment.get(i,[])).reshape(-1,2) if len(boundary) else np.empty((0,2))
                            pts = np.vstack((a[i], additions))
                            order = ((pts-a[i]) @ delta[i] / lengths[i]).argsort()
                            sequence.extend(pts[order])
                        sequence = np.asarray(sequence)
                        keep = np.r_[True, np.linalg.norm(np.diff(sequence,axis=0),axis=1)>tol/10]
                        sequence = sequence[keep]
                        if len(sequence)>1 and np.linalg.norm(sequence[0]-sequence[-1])<tol/10:
                            sequence=sequence[:-1]
                        rebuilt.append(sequence)
                    polygon = Polygon(rebuilt[0], rebuilt[1:])
                    vv, ff = trimesh.creation.triangulate_polygon(polygon, engine="triangle", force_vertices=True)
                    v3 = np.empty((len(vv),3)); v3[:,cols] = vv; v3[:,axis] = point[axis]
                    # Project back to the exact existing surface boundary vertices.
                    if len(boundary):
                        distance, index = cKDTree(boundary).query(vv)
                        snap = distance < tol
                        v3[np.ix_(snap,cols)] = boundary[index[snap]]
                    tri = v3[ff]
                    signs = np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])[:,axis]
                    reverse = signs * (-1 if end==0 else 1) < 0
                    ff[reverse] = ff[reverse][:,::-1]
                    vertices.append(v3); faces.append(ff+offset); offset+=len(v3)
    mesh = trimesh.Trimesh(np.vstack(vertices),np.vstack(faces),process=False)
    mesh.merge_vertices(digits_vertex=7)
    mesh.remove_unreferenced_vertices()
    return mesh


def boundary_pair(mesh, bounds, axis, tolerance):
    from scipy.spatial import cKDTree
    bounds = np.asarray(bounds)
    v = np.asarray(mesh.vertices)
    lower = np.flatnonzero(np.abs(v[:,axis]-bounds[0,axis]) < tolerance/10)
    upper = np.flatnonzero(np.abs(v[:,axis]-bounds[1,axis]) < tolerance/10)
    if not len(lower) and not len(upper):
        return lower, upper, np.empty(0,dtype=int), 0.0
    if len(lower) != len(upper):
        return None
    cols = [a for a in range(3) if a != axis]
    error, index = cKDTree(v[lower][:,cols]).query(v[upper][:,cols])
    if error.max() > tolerance or len(np.unique(index)) != len(lower):
        return None
    return lower, upper, index, float(error.max())


def match_periodic_boundaries(mesh, bounds, axes, cell):
    """Copy cap connectivity and coordinates, including shared edge/corner nodes."""
    tol = max(1e-7, float(cell)*1e-5)
    v = np.asarray(mesh.vertices).copy()
    parent = np.arange(len(v))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    pairs = {}
    for axis in axes:
        pair = boundary_pair(mesh, bounds, axis, tol)
        if pair is None:
            raise ValueError(f"Periodic {'XYZ'[axis]} boundary contours do not match. Check formula, resolution or plate geometry.")
        lower, upper, index, _ = pair
        pairs[axis] = pair
        for a,b in zip(lower[index], upper):
            parent[root(int(b))] = root(int(a))
    ids = np.unique(np.concatenate([np.r_[p[0],p[1]] for p in pairs.values()])) if pairs else []
    representatives = {}
    for i in ids:
        r = root(int(i))
        base = v[i].copy()
        for axis in axes:
            if abs(base[axis]-bounds[1,axis]) < tol:
                base[axis] = bounds[0,axis]
        representatives.setdefault(r,base)
    for i in ids:
        high = [axis for axis in axes if abs(v[i,axis]-bounds[1,axis]) < tol]
        v[i] = representatives[root(int(i))]
        for axis in high:
            v[i,axis] = bounds[1,axis]
    mesh.vertices = v
    f = np.asarray(mesh.faces).copy()
    for axis, (lower,upper,index,_) in pairs.items():
        low_mask = np.isin(f,lower).all(axis=1)
        high_mask = np.isin(f,upper).all(axis=1)
        mapping = np.full(len(v),-1,dtype=int)
        mapping[lower[index]] = upper
        copied = mapping[f[low_mask]][:,::-1]
        f = np.vstack((f[~high_mask],copied))
    mesh.faces = f
    mesh.metadata["clip_bounds"] = np.asarray(bounds).tolist()
    mesh.metadata["periodic_axes"] = list(axes)
    return mesh


def inspect_periodic_boundaries(mesh, bounds, axes, tolerance=1e-5):
    results = {}
    for axis in axes:
        pair = boundary_pair(mesh,bounds,axis,tolerance)
        if pair is None:
            results['XYZ'[axis]] = {"matched": False, "reason": "Boundary node sets differ"}
            continue
        lower,upper,index,error = pair
        mapping = np.full(len(mesh.vertices),-1,dtype=int); mapping[upper] = lower[index]
        f = np.asarray(mesh.faces)
        lo = f[np.isin(f,lower).all(axis=1)]
        hi = mapping[f[np.isin(f,upper).all(axis=1)]]
        same = {tuple(sorted(t)) for t in lo} == {tuple(sorted(t)) for t in hi}
        results['XYZ'[axis]] = {"matched":same,"nodes":len(lower),"triangles":len(lo),"max_node_error_mm":error}
    return results


def finish_domain_mesh(mesh, bounds, cell, margin, plate_bottom, plate_top, custom=False, match_periodic=False):
    if not match_periodic:
        mesh.metadata['clip_bounds'] = np.asarray(bounds).tolist()
        mesh.metadata['periodic_axes'] = []
        return mesh
    widths = np.diff(bounds,axis=0)[0]
    axes = [axis for axis in range(3) if abs(widths[axis]/cell-round(widths[axis]/cell))<1e-9
            and (axis!=2 or not (plate_top or plate_bottom))]
    if custom:
        # Custom may be non-periodic: do not deform its mismatched contours.
        axes = [axis for axis in axes if boundary_pair(mesh,bounds,axis,max(1e-7,cell*1e-5)) is not None]
    mesh.metadata["clip_bounds"] = np.asarray(bounds).tolist()
    mesh.metadata["periodic_axes"] = axes
    return match_periodic_boundaries(mesh,bounds,axes,cell)
