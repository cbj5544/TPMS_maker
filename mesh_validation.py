"""Conservative mesh validation and COMSOL-oriented decimation fallback."""

from __future__ import annotations

from dataclasses import dataclass
import os
import time
from pathlib import Path

import numpy as np
import trimesh


_OPEN3D_WARNING_SHOWN = False


def _separated_by_triangle_plane(a, b):
    """Prove strict separation using exact signs of binary vertex coordinates.

    Nearly coplanar triangles can be false positives in Open3D. Reject a
    reported pair only if all vertices lie strictly on one side of the other
    triangle's plane. No distance tolerance accepts crossings or contact.
    """
    from fractions import Fraction
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        return False
    exact = [[[Fraction.from_float(float(x)) for x in vertex] for vertex in triangle]
             for triangle in (a, b)]
    for plane, other in (exact, exact[::-1]):
        u = [plane[1][i] - plane[0][i] for i in range(3)]
        v = [plane[2][i] - plane[0][i] for i in range(3)]
        normal = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
        signs = [sum(normal[i] * (point[i] - plane[0][i]) for i in range(3)) for point in other]
        if all(sign > 0 for sign in signs) or all(sign < 0 for sign in signs):
            return True
    return False


def _separated_at_planar_cap(a, b):
    """Prove separation when one triangle is exactly on an axis-aligned plane.

    Open3D can report an intersection with almost collinear cap triangles.
    If the other triangle lies wholly on one side, only its vertices/edge
    exactly on the plane can intersect the cap. No tolerance discards contact.
    All other cases remain subject to the original conservative result.
    """
    from shapely.geometry import Polygon, Point, LineString
    for plane, other in ((a,b),(b,a)):
        for axis in range(3):
            value = plane[0,axis]
            if not np.all(plane[:,axis] == value):
                continue
            distance = other[:,axis]-value
            if not (np.all(distance>=0) or np.all(distance<=0)):
                continue
            contact = other[distance==0]
            if not len(contact):
                return True
            if len(contact)==3:
                continue
            cols = [i for i in range(3) if i!=axis]
            cap = Polygon(plane[:,cols])
            touch = Point(contact[0,cols]) if len(contact)==1 else LineString(contact[:,cols])
            if cap.is_valid and not cap.intersects(touch):
                return True
    return False


def _separated_by_exact_axes(a, b):
    """Certify disjoint triangles, including skew edges, with exact arithmetic.

    Strict projection gaps only: crossings, coplanar overlaps and contact are
    never discarded. Fractions represent the actual binary mesh coordinates.
    This runs only on pairs reported by Open3D, not every triangle pair.
    """
    from fractions import Fraction
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        return False
    triangles = [[[Fraction.from_float(float(x)) for x in v] for v in t] for t in (a, b)]
    def cross(u, v):
        return [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
    edges = [[[t[(i+1)%3][j]-t[i][j] for j in range(3)] for i in range(3)] for t in triangles]
    normals = [cross(e[0], e[1]) for e in edges]
    axes = normals + [cross(u, v) for u in edges[0] for v in edges[1]]
    axes += [cross(n, e) for n, es in zip(normals, edges) for e in es]
    for axis in axes:
        projections = [[sum(x*n for x, n in zip(v, axis)) for v in t] for t in triangles]
        pa, pb = projections
        if max(pa) < min(pb) or max(pb) < min(pa):
            return True
    return False


def load_open3d_optional():
    try:
        import open3d as o3d
    except ModuleNotFoundError:
        return None
    return o3d


def warn_open3d_fallback() -> None:
    global _OPEN3D_WARNING_SHOWN
    if not _OPEN3D_WARNING_SHOWN:
        print(
            "[Warning] open3d is unavailable: decimation is skipped and "
            "triangle self-intersection cannot be certified."
        )
        _OPEN3D_WARNING_SHOWN = True


def _to_open3d(mesh: trimesh.Trimesh, o3d):
    return o3d.geometry.TriangleMesh(
        vertices=o3d.utility.Vector3dVector(
            np.asarray(mesh.vertices, dtype=np.float64)
        ),
        triangles=o3d.utility.Vector3iVector(
            np.asarray(mesh.faces, dtype=np.int32)
        ),
    )


@dataclass(frozen=True)
class MeshStatus:
    faces: int
    watertight: bool
    is_volume: bool
    winding_consistent: bool
    components: int
    non_manifold: bool
    non_manifold_edges: int | None
    non_manifold_vertices: int | None
    degenerate_triangles: int
    duplicate_triangles: int
    self_intersection: bool | None
    intersection_pairs: int | None
    valid: bool
    reasons: tuple[str, ...]
    intersection_face_pairs: tuple[tuple[int, int], ...] = ()


def inspect_mesh(
    mesh: trimesh.Trimesh,
    check_self_intersection: bool = True,
) -> MeshStatus:
    """Run the checks needed before COMSOL Create domains."""
    faces = np.asarray(mesh.faces)
    face_count = len(faces)

    if face_count:
        repeated_vertex = (
            (faces[:, 0] == faces[:, 1])
            | (faces[:, 1] == faces[:, 2])
            | (faces[:, 2] == faces[:, 0])
        )
        bounds = np.asarray(mesh.bounds, dtype=np.float64)
        diagonal = float(np.linalg.norm(bounds[1] - bounds[0])) if bounds.size else 0.0
        area_tolerance = max(np.finfo(np.float64).eps, diagonal * diagonal * 1e-14)
        degenerate_count = int(np.count_nonzero(repeated_vertex | (mesh.area_faces <= area_tolerance)))
        canonical_faces = np.sort(faces, axis=1)
        duplicate_count = int(face_count - len(np.unique(canonical_faces, axis=0)))
        components = len(
            trimesh.graph.connected_components(
                mesh.face_adjacency,
                nodes=np.arange(face_count),
                min_len=1,
            )
        )
    else:
        degenerate_count = 0
        duplicate_count = 0
        components = 0

    o3d = load_open3d_optional()
    remaining_pairs = ()
    if o3d is None:
        warn_open3d_fallback()
        non_manifold_edges = None
        non_manifold_vertices = None
        non_manifold = not bool(mesh.is_watertight)
        self_intersection = None
        intersection_pairs = None
    else:
        o3m = _to_open3d(mesh, o3d)
        bad_edges = np.asarray(o3m.get_non_manifold_edges(allow_boundary_edges=False))
        bad_vertices = np.asarray(o3m.get_non_manifold_vertices())
        non_manifold_edges = len(bad_edges)
        non_manifold_vertices = len(bad_vertices)
        non_manifold = bool(non_manifold_edges or non_manifold_vertices)
        if check_self_intersection:
            pairs = np.asarray(o3m.get_self_intersecting_triangles(),dtype=int).reshape(-1,2)
            triangles = np.asarray(mesh.triangles)
            remaining_pairs = tuple((int(a), int(b)) for a, b in pairs
                                    if not (_separated_by_triangle_plane(triangles[a], triangles[b])
                                            or _separated_at_planar_cap(triangles[a], triangles[b])
                                            or _separated_by_exact_axes(triangles[a], triangles[b])))
            separated = len(pairs)-len(remaining_pairs)
            intersection_pairs = len(pairs)-separated
            self_intersection = intersection_pairs>0
            if separated:
                print(f"[Intersection precision] {separated} reported pairs proved disjoint by exact separation tests")
        else:
            self_intersection = None
            intersection_pairs = None

    watertight = bool(mesh.is_watertight)
    is_volume = bool(mesh.is_volume)
    winding = bool(mesh.is_winding_consistent)
    reasons = []
    if not watertight:
        reasons.append("not watertight")
    if not is_volume:
        reasons.append("not a volume")
    if not winding:
        reasons.append("inconsistent winding")
    if non_manifold:
        reasons.append("non-manifold edges/vertices")
    if degenerate_count:
        reasons.append(f"{degenerate_count} degenerate triangles")
    if duplicate_count:
        reasons.append(f"{duplicate_count} duplicate triangles")
    if check_self_intersection and self_intersection is None:
        reasons.append("self-intersection check unavailable")
    elif self_intersection:
        reasons.append(f"{intersection_pairs} self-intersecting triangle pairs")

    return MeshStatus(
        faces=face_count,
        watertight=watertight,
        is_volume=is_volume,
        winding_consistent=winding,
        components=components,
        non_manifold=non_manifold,
        non_manifold_edges=non_manifold_edges,
        non_manifold_vertices=non_manifold_vertices,
        degenerate_triangles=degenerate_count,
        duplicate_triangles=duplicate_count,
        self_intersection=self_intersection,
        intersection_pairs=intersection_pairs,
        valid=not reasons,
        reasons=tuple(reasons),
        intersection_face_pairs=remaining_pairs,
    )


def log_mesh_status(
    label: str,
    mesh: trimesh.Trimesh,
    check_self_intersection: bool = True,
) -> MeshStatus:
    started = time.perf_counter()
    status = inspect_mesh(
        mesh,
        check_self_intersection=check_self_intersection,
    )
    pairs = "unavailable" if status.intersection_pairs is None else f"{status.intersection_pairs:,}"
    print(
        f"[Mesh validity:{label}] faces={status.faces:,} "
        f"watertight={status.watertight} is_volume={status.is_volume} "
        f"winding={status.winding_consistent} components={status.components} "
        f"non_manifold={status.non_manifold} "
        f"non_manifold_edges={status.non_manifold_edges} "
        f"non_manifold_vertices={status.non_manifold_vertices} "
        f"degenerate={status.degenerate_triangles} duplicate={status.duplicate_triangles} "
        f"self_intersection={status.self_intersection} intersection_pairs={pairs} "
        f"valid={status.valid} seconds={time.perf_counter()-started:.3f}"
    )
    if not check_self_intersection:
        print(f"[Mesh validity:{label}] exact self-intersection check skipped (basic validation only)")
    if status.reasons:
        print(f"[Mesh invalid:{label}] " + "; ".join(status.reasons))
    return status


def repair_mesh_basic(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Remove only redundant/degenerate data and repair orientation.

    This deliberately does not delete non-manifold edges or fill holes: both can
    change TPMS pores. Such defects are reported and rejected by validation.
    """
    out = mesh.copy()
    o3d = load_open3d_optional()
    if o3d is not None:
        o3m = _to_open3d(out, o3d)
        o3m.remove_degenerate_triangles()
        o3m.remove_duplicated_triangles()
        o3m.remove_duplicated_vertices()
        o3m.remove_unreferenced_vertices()
        out = trimesh.Trimesh(
            vertices=np.asarray(o3m.vertices),
            faces=np.asarray(o3m.triangles),
            process=False,
        )
    else:
        warn_open3d_fallback()

    out.process(validate=True)
    try:
        trimesh.repair.fix_winding(out)
        trimesh.repair.fix_normals(out)
    except Exception as error:
        print(f"[Repair warning] {error}")
    out.remove_unreferenced_vertices()
    out.metadata.update(mesh.metadata)
    if out.is_volume and out.volume < 0:
        out.invert()
    return out


def _decimation_targets(raw_faces: int, target_faces: int) -> list[int]:
    targets = []
    candidate = target_faces
    while candidate < raw_faces:
        targets.append(candidate)
        candidate = max(candidate + 1, int(np.ceil(candidate * 1.5)))
    return targets


def _simplify(mesh: trimesh.Trimesh, target_faces: int, o3d) -> trimesh.Trimesh:
    simplified = _to_open3d(mesh, o3d).simplify_quadric_decimation(
        target_number_of_triangles=int(target_faces)
    )
    return trimesh.Trimesh(
        vertices=np.asarray(simplified.vertices),
        faces=np.asarray(simplified.triangles),
        process=False,
    )


def _at_stl_precision(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Preview binary STL's float32 vertex quantization without filesystem I/O."""
    return trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices, dtype=np.float32).astype(np.float64),
        faces=np.asarray(mesh.faces).copy(),
        process=True,
    )


def _finish_candidate(mesh, smooth_iters: int, keep_largest: bool, label: str, check_self_intersection=True):
    repaired = repair_mesh_basic(mesh)
    repaired_status = log_mesh_status(f"{label}/repair", repaired, check_self_intersection=check_self_intersection)
    if not repaired_status.valid:
        return repaired, repaired_status

    if smooth_iters and smooth_iters > 0:
        smoothed = repaired.copy()
        if "clip_bounds" in repaired.metadata:
            bounds = np.asarray(repaired.metadata["clip_bounds"])
            on_plane = np.any(np.isclose(repaired.vertices[:,None,:],bounds[None,:,:],atol=1e-7,rtol=0),axis=(1,2))
            operator = trimesh.smoothing.laplacian_calculation(smoothed,pinned_vertices=np.flatnonzero(on_plane))
            trimesh.smoothing.filter_laplacian(smoothed,iterations=int(smooth_iters),
                                              volume_constraint=False,laplacian_operator=operator)
        else:
            smoothed = repaired.smoothed(filter="laplacian", iterations=int(smooth_iters))
        smoothed = repair_mesh_basic(smoothed)
        smooth_status = log_mesh_status(f"{label}/smooth-repair", smoothed, check_self_intersection=check_self_intersection)
        if not smooth_status.valid:
            print(f"[Fallback] smoothing made {label} invalid; using the unsmoothed valid mesh")
            return repaired, repaired_status
        repaired, repaired_status = smoothed, smooth_status

    if keep_largest and repaired_status.components > 1:
        parts = repaired.split(only_watertight=False)
        repaired = max(parts, key=lambda part: abs(part.volume) if part.is_volume else part.area)
        repaired = repair_mesh_basic(repaired)
        repaired_status = log_mesh_status(f"{label}/largest-repair", repaired, check_self_intersection=check_self_intersection)
    return repaired, repaired_status


def postprocess_mesh(
    mesh: trimesh.Trimesh,
    smooth_iters: int,
    target_faces: int | None,
    keep_largest: bool = False,
    input_status: MeshStatus | None = None,
    check_self_intersection: bool = True,
):
    """Prefer a valid COMSOL mesh over the requested face count."""
    raw = mesh.copy()
    raw_status = input_status or log_mesh_status("postprocess-input", raw, check_self_intersection=check_self_intersection)
    o3d = load_open3d_optional()
    if target_faces and "clip_bounds" in raw.metadata:
        print("[Boundary protection] Triangle reduction skipped to preserve exact cut edges and periodic caps.")
        target_faces = None

    if target_faces is not None:
        target_faces = int(target_faces)
        if target_faces < 5000:
            raise ValueError("target_faces too low; increase it (>=5000).")
        if len(raw.faces) > target_faces and o3d is not None:
            for candidate_target in _decimation_targets(len(raw.faces), target_faces):
                print(f"[Decimation] trying soft target {candidate_target:,} faces")
                candidate = _simplify(raw, candidate_target, o3d)
                decimated_status = log_mesh_status(
                    f"decimation-{candidate_target}", candidate,
                    check_self_intersection=check_self_intersection,
                )
                if not decimated_status.valid:
                    print(
                        f"[Decimation warning] target {candidate_target:,}: "
                        + "; ".join(decimated_status.reasons)
                    )
                candidate, status = _finish_candidate(
                    candidate, smooth_iters, keep_largest,
                    f"decimation-{candidate_target}",
                    check_self_intersection=check_self_intersection,
                )
                if status.valid:
                    stl_preview = _at_stl_precision(candidate)
                    preview_status = log_mesh_status(
                        f"decimation-{candidate_target}/stl-float32-preview",
                        stl_preview,
                        check_self_intersection=check_self_intersection,
                    )
                    if not preview_status.valid:
                        print(
                            f"[Decimation fallback] target {candidate_target:,} "
                            "fails after STL float32 quantization: "
                            + "; ".join(preview_status.reasons)
                        )
                        continue
                    print(
                        f"[Decimation accepted] requested={target_faces:,}, "
                        f"actual={len(candidate.faces):,}"
                    )
                    return candidate
                print(
                    f"[Decimation fallback] target {candidate_target:,} failed after repair: "
                    + "; ".join(status.reasons)
                )
        elif len(raw.faces) > target_faces:
            warn_open3d_fallback()

    print("[Fallback] using the pre-decimation mesh")
    fallback, fallback_status = _finish_candidate(
        raw, smooth_iters, keep_largest, "pre-decimation", check_self_intersection=check_self_intersection,
    )
    if fallback_status.valid:
        preview_status = log_mesh_status(
            "pre-decimation/stl-float32-preview", _at_stl_precision(fallback),
            check_self_intersection=check_self_intersection,
        )
        if not preview_status.valid:
            print(
                "[Fallback invalid after STL float32 quantization] "
                + "; ".join(preview_status.reasons)
            )
            fallback_status = preview_status
            fallback = _at_stl_precision(fallback)
    if not fallback_status.valid and raw_status.valid:
        raw_preview_status = log_mesh_status(
            "untouched-pre-decimation/stl-float32-preview", _at_stl_precision(raw),
            check_self_intersection=check_self_intersection,
        )
        if raw_preview_status.valid:
            print("[Fallback] repair changed validity; using untouched pre-decimation mesh")
            return raw
    return fallback


class MeshValidationError(RuntimeError):
    """A geometric validation failure that regeneration may resolve."""


def generate_validated_mesh(build_candidate, attempts, bounds, output_path=None,
                            strict=True, check_self_intersection=True):
    """Retry generation through final validation, publishing only an accepted STL.

    build_candidate reruns clipping and the requested periodic matching each time.
    I/O errors are not geometry failures and must not trigger regeneration.
    """
    for index, parameters in enumerate(attempts):
        last = index == len(attempts) - 1
        print(f"[Generation attempt {index + 1}/{len(attempts)}] parameters={parameters}")
        mesh, basic_status = build_candidate(*parameters)
        if not basic_status.valid and not last:
            print("[Retry] Basic validation failed: " + "; ".join(basic_status.reasons))
            continue
        if not basic_status.valid and strict:
            raise MeshValidationError("Mesh validation failed: " + "; ".join(basic_status.reasons))

        center = mesh.bounds.mean(axis=0)
        mesh.apply_translation(-center)
        mesh.metadata["clip_bounds"] = (np.asarray(bounds) - center).tolist()
        try:
            if output_path is not None:
                mesh, status = export_validated_stl(
                    mesh, output_path, strict=strict or not last,
                    check_self_intersection=check_self_intersection)
            else:
                mesh, status = validate_and_repair_mesh(mesh, "final-unsaved",
                                                        check_self_intersection=check_self_intersection)
                if not status.valid and (strict or not last):
                    raise MeshValidationError("Mesh validation failed: " + "; ".join(status.reasons))
        except MeshValidationError as error:
            print(f"[Attempt rejected] {error}")
            if last:
                raise
            print("[Retry] Regenerating with the next smoothing/epsilon settings.")
            continue

        label = "Final validation" if check_self_intersection else "Preview/basic validation"
        print(f"[{label}] {'valid' if status.valid else 'invalid'}")
        return mesh, status
    raise ValueError("At least one generation attempt is required")


def _collapse_short_intersection_edges(mesh, pairs, max_edges=32):
    """Try topology-preserving collapses of tiny interior edges near defects.

    No boundary vertices move. Each collapse must satisfy the manifold link
    condition; only the two incident faces disappear. Full validation is owned
    by validate_and_repair_mesh, which can reject the entire candidate.
    """
    vertices = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.faces).copy()
    lengths = np.asarray(mesh.edges_unique_length)
    scale = float(np.median(lengths[lengths > 0])) if np.any(lengths > 0) else 0.
    limit = scale * 1e-3
    bounds = np.asarray(mesh.metadata.get('clip_bounds', mesh.bounds))
    pinned = np.any(np.isclose(vertices[:, None, :], bounds[None, :, :], atol=1e-7, rtol=0), axis=(1, 2))
    targets = np.unique(np.asarray(pairs, dtype=int))
    target_vertices = np.unique(faces[targets])
    target_faces = faces[np.any(np.isin(faces, target_vertices), axis=1)]
    edges = np.unique(np.sort(np.vstack((target_faces[:, [0,1]], target_faces[:, [1,2]],
                                         target_faces[:, [2,0]])), axis=1), axis=0)
    distances = np.linalg.norm(vertices[edges[:,0]]-vertices[edges[:,1]], axis=1)
    edges = edges[np.argsort(distances)]
    changed = 0
    used = set()
    for a, b in edges:
        if changed >= max_edges:
            break
        if a in used or b in used or pinned[a] or pinned[b]:
            continue
        if np.linalg.norm(vertices[a]-vertices[b]) > limit:
            continue
        has_a = np.any(faces == a, axis=1); has_b = np.any(faces == b, axis=1)
        incident = has_a & has_b
        if np.count_nonzero(incident) != 2:
            continue
        opposite = set(faces[incident].ravel()) - {int(a), int(b)}
        common = (set(faces[has_a].ravel()) - {int(a)}) & (set(faces[has_b].ravel()) - {int(b)})
        if common != opposite:
            continue
        affected = has_b & ~incident
        old = vertices[faces[affected]]
        replacement = faces[affected].copy(); replacement[replacement == b] = a
        new = vertices[replacement]
        old_n = np.cross(old[:,1]-old[:,0],old[:,2]-old[:,0])
        new_n = np.cross(new[:,1]-new[:,0],new[:,2]-new[:,0])
        if np.any(np.einsum('ij,ij->i',old_n,new_n) <= 0):
            continue
        faces[affected] = replacement
        faces = faces[~incident]
        used.update((int(a), int(b)))
        changed += 1
    if not changed:
        return None
    candidate = trimesh.Trimesh(vertices.copy(), faces, process=False)
    candidate.remove_unreferenced_vertices()
    candidate.metadata.update(mesh.metadata)
    candidate.metadata['automatic_repair'] = {'method': 'short interior edge collapse', 'edges': changed}
    return candidate


def _periodic_mesh_valid(mesh):
    if 'clip_bounds' not in mesh.metadata:
        return True
    from domain_geometry import inspect_periodic_boundaries
    periodic = inspect_periodic_boundaries(mesh, mesh.metadata['clip_bounds'],
                                          mesh.metadata.get('periodic_axes', []),
                                          tolerance=max(1e-6, float(np.max(mesh.extents))*1e-6))
    mesh.metadata['periodic_boundaries'] = periodic
    return all(item['matched'] for item in periodic.values())


def validate_and_repair_mesh(mesh, label='final', check_self_intersection=True):
    """One bounded repair attempt; return the original if any acceptance check fails."""
    status = log_mesh_status(label, mesh, check_self_intersection=check_self_intersection)
    if status.valid or not status.self_intersection or status.components != 1:
        return mesh, status
    if any('self-intersecting triangle pairs' not in reason for reason in status.reasons):
        return mesh, status
    print(f'[Auto repair] attempting local cleanup for {status.intersection_pairs} intersection pairs', flush=True)
    candidate = _collapse_short_intersection_edges(mesh, status.intersection_face_pairs)
    if candidate is None:
        print('[Auto repair] no safe short interior edges; original mesh rejected', flush=True)
        return mesh, status
    repair_details = dict(candidate.metadata['automatic_repair'])
    candidate = _at_stl_precision(candidate)
    candidate.metadata.update(mesh.metadata)
    basic = inspect_mesh(candidate, check_self_intersection=False)
    volume_delta = abs(candidate.volume-mesh.volume) / max(abs(mesh.volume), np.finfo(float).eps)
    area_delta = abs(candidate.area-mesh.area) / max(mesh.area, np.finfo(float).eps)
    if (not basic.valid or basic.components != status.components
            or not np.array_equal(candidate.bounds, mesh.bounds)
            or volume_delta > 1e-6 or area_delta > 1e-4 or not _periodic_mesh_valid(candidate)):
        print('[Auto repair] candidate violates topology, boundary or geometry limits; discarded', flush=True)
        return mesh, status
    repaired_status = log_mesh_status(label+'-repair', candidate, check_self_intersection=True)
    if not repaired_status.valid:
        print('[Auto repair] exact validation still fails; candidate discarded', flush=True)
        return mesh, status
    candidate.metadata['automatic_repair'] = {**repair_details, 'volume_relative_change': volume_delta,
                                              'area_relative_change': area_delta}
    print(f'[Auto repair] accepted; volume change={volume_delta:.3g}, area change={area_delta:.3g}', flush=True)
    return candidate, repaired_status


def export_validated_stl(
    mesh: trimesh.Trimesh,
    output_path,
    strict: bool = True,
    check_self_intersection: bool = True,
) -> tuple[trimesh.Trimesh, MeshStatus]:
    """Validate the float32 STL representation before atomically publishing it."""
    path = Path(output_path)
    temporary = path.with_name(f".{path.stem}.{os.getpid()}.tmp.stl")
    try:
        mesh.export(str(temporary), file_type="stl")
        reloaded = trimesh.load_mesh(str(temporary), file_type="stl", process=True)
        if not isinstance(reloaded, trimesh.Trimesh):
            raise RuntimeError("STL round-trip did not produce a triangle mesh")
        reloaded.metadata.update(mesh.metadata)
        if "clip_bounds" in mesh.metadata:
            from domain_geometry import inspect_periodic_boundaries
            periodic = inspect_periodic_boundaries(reloaded, mesh.metadata["clip_bounds"],
                                                  mesh.metadata.get("periodic_axes", []),
                                                  tolerance=max(1e-6,float(np.max(reloaded.extents))*1e-6))
            reloaded.metadata["periodic_boundaries"] = periodic
            if any(not item["matched"] for item in periodic.values()):
                raise MeshValidationError("Serialized STL periodic boundaries do not match")
            print(f"[Periodic STL] {periodic}", flush=True)
        validated, status = validate_and_repair_mesh(reloaded, "stl-roundtrip", check_self_intersection)
        if validated is not reloaded:
            reloaded = validated
            reloaded.export(str(temporary), file_type='stl')
        if strict and not status.valid:
            raise MeshValidationError(
                "serialized STL failed strict validation: "
                + "; ".join(status.reasons)
            )
        os.replace(temporary, path)
        return reloaded, status
    finally:
        if temporary.exists():
            temporary.unlink()
