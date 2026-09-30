"""Conservative mesh validation and COMSOL-oriented decimation fallback."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

import numpy as np
import trimesh


_OPEN3D_WARNING_SHOWN = False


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
            self_intersection = bool(o3m.is_self_intersecting())
            intersection_pairs = (
                len(np.asarray(o3m.get_self_intersecting_triangles()))
                if self_intersection
                else 0
            )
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
    )


def log_mesh_status(
    label: str,
    mesh: trimesh.Trimesh,
    check_self_intersection: bool = True,
) -> MeshStatus:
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
        f"valid={status.valid}"
    )
    if not check_self_intersection:
        print(f"[Mesh validity:{label}] self-intersection exact check skipped (fast raw validation)")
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


def _finish_candidate(mesh, smooth_iters: int, keep_largest: bool, label: str):
    repaired = repair_mesh_basic(mesh)
    repaired_status = log_mesh_status(f"{label}/repair", repaired)
    if not repaired_status.valid:
        return repaired, repaired_status

    if smooth_iters and smooth_iters > 0:
        smoothed = repaired.smoothed(filter="laplacian", iterations=int(smooth_iters))
        log_mesh_status(f"{label}/smooth", smoothed)
        smoothed = repair_mesh_basic(smoothed)
        smooth_status = log_mesh_status(f"{label}/smooth-repair", smoothed)
        if not smooth_status.valid:
            print(f"[Fallback] smoothing made {label} invalid; using the unsmoothed valid mesh")
            return repaired, repaired_status
        repaired, repaired_status = smoothed, smooth_status

    if keep_largest and repaired_status.components > 1:
        parts = repaired.split(only_watertight=False)
        repaired = max(parts, key=lambda part: abs(part.volume) if part.is_volume else part.area)
        repaired = repair_mesh_basic(repaired)
        repaired_status = log_mesh_status(f"{label}/largest-repair", repaired)
    return repaired, repaired_status


def postprocess_mesh(
    mesh: trimesh.Trimesh,
    smooth_iters: int,
    target_faces: int | None,
    keep_largest: bool = False,
    input_status: MeshStatus | None = None,
):
    """Prefer a valid COMSOL mesh over the requested face count."""
    raw = mesh.copy()
    raw_status = input_status or log_mesh_status("postprocess-input", raw)
    o3d = load_open3d_optional()

    if target_faces is not None:
        target_faces = int(target_faces)
        if target_faces < 5000:
            raise ValueError("target_faces too low; increase it (>=5000).")
        if len(raw.faces) > target_faces and o3d is not None:
            for candidate_target in _decimation_targets(len(raw.faces), target_faces):
                print(f"[Decimation] trying soft target {candidate_target:,} faces")
                candidate = _simplify(raw, candidate_target, o3d)
                decimated_status = log_mesh_status(
                    f"decimation-{candidate_target}", candidate
                )
                if not decimated_status.valid:
                    print(
                        f"[Decimation warning] target {candidate_target:,}: "
                        + "; ".join(decimated_status.reasons)
                    )
                candidate, status = _finish_candidate(
                    candidate, smooth_iters, keep_largest,
                    f"decimation-{candidate_target}",
                )
                if status.valid:
                    stl_preview = _at_stl_precision(candidate)
                    preview_status = log_mesh_status(
                        f"decimation-{candidate_target}/stl-float32-preview",
                        stl_preview,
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
        raw, smooth_iters, keep_largest, "pre-decimation"
    )
    if fallback_status.valid:
        preview_status = log_mesh_status(
            "pre-decimation/stl-float32-preview", _at_stl_precision(fallback)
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
            "untouched-pre-decimation/stl-float32-preview", _at_stl_precision(raw)
        )
        if raw_preview_status.valid:
            print("[Fallback] repair changed validity; using untouched pre-decimation mesh")
            return raw
    return fallback


def export_validated_stl(
    mesh: trimesh.Trimesh,
    output_path,
    strict: bool = True,
) -> tuple[trimesh.Trimesh, MeshStatus]:
    """Validate the float32 STL representation before atomically publishing it."""
    path = Path(output_path)
    temporary = path.with_name(f".{path.stem}.{os.getpid()}.tmp.stl")
    try:
        mesh.export(str(temporary), file_type="stl")
        reloaded = trimesh.load_mesh(str(temporary), file_type="stl", process=True)
        if not isinstance(reloaded, trimesh.Trimesh):
            raise RuntimeError("STL round-trip did not produce a triangle mesh")
        status = log_mesh_status("stl-roundtrip", reloaded)
        if strict and not status.valid:
            raise RuntimeError(
                "serialized STL failed strict validation: "
                + "; ".join(status.reasons)
            )
        os.replace(temporary, path)
        return reloaded, status
    finally:
        if temporary.exists():
            temporary.unlink()
