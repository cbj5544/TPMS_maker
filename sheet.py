"""
TPMS -> COMSOL용 STL 생성기 (Python-only, 최소 버전)

핵심:
- 연속 스칼라필드 G = |F - level| - t 에서 isosurface(G=0) 추출 (계단감 감소)
- 경계 절단으로 watertight가 깨지는 경우를 줄이기 위해 G를 padding 후 추출
- 목표 RD(상대밀도 proxy)는 |F-level|<=t 점유율을 이분탐색으로 맞춤
- (선택) decimation/가벼운 smoothing 지원

설치:
  pip install numpy scikit-image trimesh

예:
  python TPMS_maker_min.py --tpms gyroid --cell 10 --nx 3 --ny 3 --nz 3 --res 100 --rd 0.30 --pad 3 --out tpms_sheet.stl
  python TPMS_maker_min.py --tpms diamond --cell 8 --nx 4 --ny 4 --nz 2 --res 120 --rd 0.25 --faces 300000 --out tpms_light.stl
"""

from __future__ import annotations
import pandas as pd
from pathlib import Path
import argparse
import os
import sys
import numpy as np
from skimage import measure
import trimesh
from scipy import ndimage as ndi
from output_columns import ALL_RESULT_COLUMNS, input_result_values, resolve_result_path, selected_result_columns
from tpms_defaults import COMMON_DEFAULTS, build_stl_output, parse_bool
from mesh_validation import (
    generate_validated_mesh,
    log_mesh_status,
    postprocess_mesh as validated_postprocess_mesh,
    repair_mesh_basic as conservative_repair_mesh_basic,
)

# ---------------------------
# TPMS implicit functions (F=0 minimal surface)
# Coordinates are in "cell units": one period per unit length when k=2π.
# ---------------------------
def f_gyroid(x, y, z, k=2 * np.pi):
    return (
        np.sin(k * x) * np.cos(k * y)
        + np.sin(k * y) * np.cos(k * z)
        + np.sin(k * z) * np.cos(k * x)
    )

def f_primitive(x, y, z, k=2 * np.pi):
    return np.cos(k * x) + np.cos(k * y) + np.cos(k * z)

def f_diamond(x, y, z, k=2 * np.pi):
    return (
        np.sin(k * x) * np.sin(k * y) * np.sin(k * z)
        + np.sin(k * x) * np.cos(k * y) * np.cos(k * z)
        + np.cos(k * x) * np.sin(k * y) * np.cos(k * z)
        + np.cos(k * x) * np.cos(k * y) * np.sin(k * z)
    )

def f_iwp(x, y, z, k=2 * np.pi):
    return (
        2 * (np.cos(k * x) * np.cos(k * y)
        + np.cos(k * y) * np.cos(k * z)
        + np.cos(k * z) * np.cos(k * x))
        - (np.cos(2*k*x)+np.cos(2*k*y)+np.cos(2*k*z))
    )

def f_neovius(x, y, z, k=2 * np.pi):
    return (
        3 * (np.cos(k*x) + np.cos(k*y) + np.cos(k*z))
        + 4 * np.cos(k*x) * np.cos(k*y) * np.cos(k*z)
    )


TPMS_FUNCS = {"g": f_gyroid, "p": f_primitive, "d": f_diamond, "i": f_iwp, "n": f_neovius, }

_OPEN3D_WARNING_SHOWN = False


def load_open3d_optional():
    """Open3D가 설치된 경우에만 반환한다."""
    try:
        import open3d as o3d
    except ModuleNotFoundError:
        return None
    return o3d


def warn_open3d_fallback() -> None:
    global _OPEN3D_WARNING_SHOWN
    if not _OPEN3D_WARNING_SHOWN:
        print(
            "[Warning] open3d가 없어 face decimation을 건너뛰고 "
            "trimesh 기본 repair를 사용합니다."
        )
        _OPEN3D_WARNING_SHOWN = True


def resolve_stl_path(value: str) -> Path:
    out_path = Path(value).expanduser()
    if not out_path.suffix:
        out_path = out_path.with_suffix(".stl")
    elif out_path.suffix.lower() != ".stl":
        raise ValueError(f"Output must be an .stl file: {out_path}")
    if not out_path.is_absolute():
        out_path = Path(__file__).resolve().parent / out_path
    return out_path.resolve()


def validate_args(args) -> None:
    if args.cell <= 0:
        raise ValueError("--cell must be > 0")
    if min(args.nx, args.ny, args.nz) <= 0:
        raise ValueError("--nx, --ny and --nz must be positive integers")
    if args.res < 10:
        raise ValueError("--res must be >= 10")
    if not (0.0 < args.rd < 1.0):
        raise ValueError("--rd must be in (0,1)")
    if args.margin < 0 or args.pad < 0 or args.smooth < 0 or args.mc_sigma < 0:
        raise ValueError("--margin, --pad, --smooth and --mc_sigma must be >= 0")
    if min(args.plate_top, args.plate_top_overlap, args.plate_bottom, args.plate_bottom_overlap) < 0:
        raise ValueError("plate thickness and overlap values must be >= 0")
    if args.faces != 0 and args.faces < 5000:
        raise ValueError("--faces must be 0 (disable) or >= 5000")


# ---------------------------
# Grid builder (mm -> cell coordinates)
# ---------------------------
def make_grid(cell_size_mm: float, n_cells: tuple[int, int, int], res_per_cell: int, margin_mm: float = 0.0):
    from domain_geometry import make_grid as make_domain_grid
    return make_domain_grid(cell_size_mm, n_cells, res_per_cell, margin_mm, overscan=3)



# ---------------------------
# Relative density proxy (voxel occupancy of band)
# ---------------------------
def rd_proxy(F: np.ndarray, t: float, level: float) -> float:
    return float((np.abs(F - level) <= t).mean())


# ---------------------------
# Solve thickness t for target RD via bisection
# ---------------------------
def solve_t_for_rd(F: np.ndarray, target_rd: float, level: float, iters: int = 24):
    if not (0.0 < target_rd < 1.0):
        raise ValueError("target_rd must be between 0 and 1 (e.g., 0.30).")

    lo = 1e-4
    hi = 0.05  # start modest; expand if needed

    # expand hi until RD(hi) >= target
    for _ in range(24):
        if rd_proxy(F, hi, level) >= target_rd:
            break
        hi *= 2.0
        if hi > 10.0:
            raise RuntimeError("Could not bracket t; target_rd may be too high for this grid/resolution.")

    best_t = hi
    best_err = 1e9

    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        rd_mid = rd_proxy(F, mid, level)
        err = abs(rd_mid - target_rd)

        if err < best_err:
            best_err = err
            best_t = mid

        if rd_mid < target_rd:
            lo = mid
        else:
            hi = mid

    achieved = rd_proxy(F, best_t, level)
    return best_t, achieved, best_err


# ---------------------------
# Continuous-field isosurface extraction with padding
# ---------------------------
def mesh_from_field_padded(
    F: np.ndarray,
    t: float,
    level: float,
    spacing,
    pad: int = 3,
):
    # Continuous scalar field: G=0 corresponds to |F-level| = t
    G = (np.abs(F - level) - t).astype(np.float32)

    if pad > 0:
        # Outside is positive -> no surface outside. Helps prevent boundary cuts.
        Gp = np.pad(G, pad_width=pad, mode="constant", constant_values=+1.0)
        verts, faces, _, _ = measure.marching_cubes(
            Gp, level=0.0, spacing=spacing, allow_degenerate=False, step_size=2)

        # Undo padding shift (mm)
        verts[:, 0] -= pad * spacing[0]
        verts[:, 1] -= pad * spacing[1]
        verts[:, 2] -= pad * spacing[2]
    else:
        verts, faces, _, _ = measure.marching_cubes(G, level=0.0, spacing=spacing)

    mesh = trimesh.Trimesh(verts, faces, process=True)
    mesh.process(validate=True)

    if mesh.is_volume and mesh.volume < 0:
        mesh.invert()

    return mesh


# ---------------------------
# Postprocess for COMSOL friendliness
# ---------------------------
def repair_mesh_basic(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """
    COMSOL STL import 안정화를 위한 기본 mesh repair.
    SpaceClaim 수준의 완전한 facet repair는 아니지만,
    중복 삼각형, degenerate triangle, non-manifold edge, normal 문제를 줄임.
    """
    o3d = load_open3d_optional()
    if o3d is None:
        warn_open3d_fallback()
        out = mesh.copy()
        out.process(validate=True)
        try:
            trimesh.repair.fix_normals(out)
            trimesh.repair.fix_winding(out)
            trimesh.repair.fill_holes(out)
        except Exception as e:
            print(f"[Repair warning] {e}")
        out.remove_unreferenced_vertices()
        if out.is_volume and out.volume < 0:
            out.invert()
        return out

    v = np.asarray(mesh.vertices, dtype=np.float64)
    f = np.asarray(mesh.faces, dtype=np.int32)

    o3m = o3d.geometry.TriangleMesh(
        vertices=o3d.utility.Vector3dVector(v),
        triangles=o3d.utility.Vector3iVector(f),
    )

    o3m.remove_degenerate_triangles()
    o3m.remove_duplicated_triangles()
    o3m.remove_duplicated_vertices()
    o3m.remove_non_manifold_edges()
    o3m.remove_unreferenced_vertices()
    o3m.compute_vertex_normals()
    o3m.compute_triangle_normals()

    out = trimesh.Trimesh(
        vertices=np.asarray(o3m.vertices),
        faces=np.asarray(o3m.triangles),
        process=True,
    )

    out.process(validate=True)

    try:
        trimesh.repair.fix_normals(out)
        trimesh.repair.fix_winding(out)
        trimesh.repair.fill_holes(out)
    except Exception as e:
        print(f"[Repair warning] {e}")

    out.remove_unreferenced_vertices()

    if out.is_volume and out.volume < 0:
        out.invert()

    return out

def postprocess_mesh(mesh: trimesh.Trimesh, smooth_iters: int, target_faces: int | None, keep_largest: bool = False):
    out = mesh

    # (A) Decimation 먼저 (가장 중요)
    if target_faces is not None:
        target_faces = int(target_faces)
        if target_faces < 5000:
            raise ValueError("target_faces too low; increase it (>=5000).")

        if len(out.faces) > target_faces:
            o3d = load_open3d_optional()
            if o3d is None:
                warn_open3d_fallback()
            else:
                v = np.asarray(out.vertices, dtype=np.float64)
                f = np.asarray(out.faces, dtype=np.int32)

                o3m = o3d.geometry.TriangleMesh(
                    vertices=o3d.utility.Vector3dVector(v),
                    triangles=o3d.utility.Vector3iVector(f),
                )
                o3m = o3m.simplify_quadric_decimation(target_number_of_triangles=target_faces)
                o3m.remove_degenerate_triangles()
                o3m.remove_duplicated_triangles()
                o3m.remove_duplicated_vertices()
                o3m.remove_non_manifold_edges()

                out = trimesh.Trimesh(
                    vertices=np.asarray(o3m.vertices),
                    faces=np.asarray(o3m.triangles),
                    process=False,
                )


    # (B) decimation 이후 기본 repair
    out = repair_mesh_basic(out)
    
    # (C) smoothing은 repair 이후 선택적으로 수행
    if smooth_iters and smooth_iters > 0:
        out = out.smoothed(filter="laplacian", iterations=int(smooth_iters))
        out = repair_mesh_basic(out)

    if out.is_volume and out.volume < 0:
        out.invert()

    # Optional cleanup: keep only the largest connected component
    if keep_largest:
        components = out.split(only_watertight=False)
        
        print(f"[Cleanup] Components = {len(components)}")

        if len(components) > 1:
            print(f"[Cleanup] {len(components)} components detected. Keeping largest.")

            out = max(
                components,
                key=lambda m: abs(m.volume) if m.is_volume else m.area
            )

            out.process(validate=True)

            if out.is_volume and out.volume < 0:
                out.invert()

            print(
                f"[Cleanup] Largest component kept: "
                f"faces={len(out.faces):,}, volume={abs(out.volume):.6g}"
            )

    return out

# Use the shared policy while retaining the existing public function names.
repair_mesh_basic = conservative_repair_mesh_basic
postprocess_mesh = validated_postprocess_mesh


def estimate_thickness_mm(F, Xn, Yn, Zn, t, cell_size_mm, level=0.0):
    # grid spacing in normalized (cell) coordinates
    dx = float(Xn[1,0,0] - Xn[0,0,0])
    dy = float(Yn[0,1,0] - Yn[0,0,0])
    dz = float(Zn[0,0,1] - Zn[0,0,0])

    # gradient (cell unit)
    dFdx, dFdy, dFdz = np.gradient(F - level, dx, dy, dz, edge_order=1)
    grad_norm = np.sqrt(dFdx**2 + dFdy**2 + dFdz**2) + 1e-12

    # minimal surface 근처에서만 계산 (|F| small)
    mask = np.abs(F - level) < 0.01
    local_thickness_cell = (2.0 * t) / grad_norm[mask]

    # mm 변환
    local_thickness_mm = local_thickness_cell * cell_size_mm

    return float(np.median(local_thickness_mm))

def surface_boundary_mask(F: np.ndarray, level: float) -> np.ndarray:
    """
    Build a voxel mask that approximates the F=level surface location
    using sign-region morphological gradient.
    """
    A = (F - level) >= 0  # one labyrinth region
    # boundary voxels where A changes to not-A
    er = ndi.binary_erosion(A, structure=np.ones((3,3,3), dtype=bool), iterations=1)
    boundary = A ^ er
    return boundary

def solve_w_for_rd_offset(F: np.ndarray, target_rd: float, level: float, spacing, iters: int = 30):
    """
    Find constant wall thickness w_mm such that solid = {dist_to_surface <= w_mm/2}
    matches target RD (voxel occupancy).
    """
    if not (0.0 < target_rd < 1.0):
        raise ValueError("target_rd must be between 0 and 1 (e.g., 0.30).")

    boundary = surface_boundary_mask(F, level=level)

    # Distance to boundary in mm (sampling uses spacing in mm)
    dist_mm = ndi.distance_transform_edt(~boundary, sampling=spacing).astype(np.float32)

    # Bisection on w_mm
    lo = 1e-6
    hi = float(dist_mm.max() * 2.0)  # w/2 can reach dist max

    def rd_from_w(w_mm: float) -> float:
        return float((dist_mm <= (0.5 * w_mm)).mean())

    # ensure bracket
    if rd_from_w(hi) < target_rd:
        raise RuntimeError("Could not reach target RD with offset thickness. Increase grid/resolution or check field.")

    best_w = hi
    best_err = 1e9

    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        rd_mid = rd_from_w(mid)
        err = abs(rd_mid - target_rd)
        if err < best_err:
            best_err = err
            best_w = mid

        if rd_mid < target_rd:
            lo = mid
        else:
            hi = mid

    achieved = rd_from_w(best_w)
    return best_w, achieved, best_err, dist_mm

def mesh_from_solid_mask(solid: np.ndarray, spacing, pad: int = 3):
    """
    Extract a watertight surface mesh from a boolean solid mask using marching cubes.
    Produces both inner & outer surfaces (closed) for a constant-thickness shell.
    """
    vol = solid.astype(np.float32)
    if pad > 0:
        vol = np.pad(vol, pad_width=pad, mode="constant", constant_values=0.0)
        verts, faces, _, _ = measure.marching_cubes(vol, level=0.5, spacing=spacing)
        # undo padding shift (mm)
        verts[:, 0] -= pad * spacing[0]
        verts[:, 1] -= pad * spacing[1]
        verts[:, 2] -= pad * spacing[2]
    else:
        verts, faces, _, _ = measure.marching_cubes(vol, level=0.5, spacing=spacing)

    mesh = trimesh.Trimesh(verts, faces, process=True)
    mesh.process(validate=True)
    if mesh.is_volume and mesh.volume < 0:
        mesh.invert()
    return mesh

def build_sdf_mm_from_F_grad(
    F: np.ndarray,
    level: float,
    cell_size_mm: float,
    Xn: np.ndarray,
    Yn: np.ndarray,
    Zn: np.ndarray,
    spacing,
    grad_floor: float = 1e-3,
    cap_mm: float | None = None,
    period_voxels: int | None = None,
):
    """
    Smooth SDF approximation (in mm) using:
        sdf_local ≈ (F-level) * cell_mm / |∇F|   (∇F in normalized cell coordinates)

    + robustification:
      - floor gradient to avoid blow-up
      - nan/inf cleanup
      - optional clipping (recommended)
      - (optional) EDT-based signed distance fallback can be used, but for shell extraction
        we can usually rely on sdf_local near the surface.

    Returns:
        sdf_mm (float32): signed distance field in mm (approx)
    """
    # grid step in normalized (cell) coordinates
    dxn = float(Xn[1, 0, 0] - Xn[0, 0, 0])
    dyn = float(Yn[0, 1, 0] - Yn[0, 0, 0])
    dzn = float(Zn[0, 0, 1] - Zn[0, 0, 0])

    # gradient in normalized coordinates (per cell-unit)
    from domain_geometry import periodic_gradient
    dFdx_n, dFdy_n, dFdz_n = periodic_gradient(F - level, (dxn, dyn, dzn), period_voxels)
    grad_n = np.sqrt(dFdx_n**2 + dFdy_n**2 + dFdz_n**2)

    # floor to avoid blow-up
    grad_n = np.maximum(grad_n, float(grad_floor))

    # local SDF in mm
    sdf_local = (F - level) * (cell_size_mm / grad_n)

    # cleanup
    sdf_local = np.nan_to_num(sdf_local, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)

    # clipping (strongly recommended): outliers are meaningless for shell extraction anyway
    if cap_mm is None:
        cap_mm = 0.5 * float(cell_size_mm)  # half-cell cap is a good default
    sdf_local = np.clip(sdf_local, -float(cap_mm), +float(cap_mm)).astype(np.float32)

    return sdf_local

def solve_w_for_target_rd_from_sdf(
    sdf_mm: np.ndarray,
    target_rd: float,
    iters: int = 40,
    hi_percentile: float = 99.5,
    hi_min_mm: float = 0.05,
):
    """
    Find constant wall thickness w_mm such that:
        RD(w) = mean( |sdf_mm| <= w/2 )  ~= target_rd

    Robust upper bound:
      hi = 2 * percentile(|sdf|, hi_percentile)   (NOT max)

    Returns:
      w_mm, achieved_rd, abs_err
    """
    if not (0.0 < target_rd < 1.0):
        raise ValueError("target_rd must be between 0 and 1 (e.g., 0.10, 0.30).")

    abs_sdf = np.abs(sdf_mm)
    abs_sdf = abs_sdf[np.isfinite(abs_sdf)]
    if abs_sdf.size == 0:
        raise RuntimeError("sdf_mm is all non-finite. Check SDF generation.")

    def rd_from_w(w_mm: float) -> float:
        return float((abs_sdf <= 0.5 * w_mm).mean())

    lo = 1e-9
    hi = float(2.0 * np.percentile(abs_sdf, hi_percentile))
    hi = max(hi, float(hi_min_mm))

    # Ensure hi actually brackets the target (RD increases with w)
    # If RD(hi) is still too small, expand hi gently.
    for _ in range(10):
        if rd_from_w(hi) >= target_rd:
            break
        hi *= 1.5

    if rd_from_w(hi) < target_rd:
        raise RuntimeError(
            "Could not reach target RD with current sdf range. "
            "Increase res, or increase SDF cap_mm, or check TPMS field."
        )

    best_w = hi
    best_err = 1e18

    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        rd_mid = rd_from_w(mid)
        err = abs(rd_mid - target_rd)

        if err < best_err:
            best_err = err
            best_w = mid

        if rd_mid < target_rd:
            lo = mid
        else:
            hi = mid

    achieved = rd_from_w(best_w)
    return float(best_w), float(achieved), float(abs(achieved - target_rd))

def refine_sheet_sampling(sdf_mm, spacing, thickness_mm, max_samples=24_000_000):
    """Resolve both sides of thin sheets before taking the absolute SDF.

    Interpolating abs(sdf) cannot recover a sheet crossing between grid nodes.
    Preserve the signed field and the original sample-to-sample extent instead.
    Limit temporary memory for large specimens.
    """
    requested = max(1, int(np.ceil(2.0 * max(spacing) / float(thickness_mm))))
    factor = min(requested, 4)
    while factor > 1 and np.prod([(n - 1) * factor + 1 for n in sdf_mm.shape]) > max_samples:
        factor -= 1
    if factor < requested:
        print("[Sheet sampling] refinement limited by grid budget; increase input resolution for better thin-sheet accuracy.")
    if factor == 1:
        return sdf_mm, spacing, factor
    shape = tuple((n - 1) * factor + 1 for n in sdf_mm.shape)
    refined = ndi.zoom(sdf_mm, tuple(n / old for n, old in zip(shape, sdf_mm.shape)),
                       order=1, prefilter=False)
    print(f"[Sheet sampling] signed-field refinement x{factor}: {sdf_mm.shape} -> {shape}")
    return refined, tuple(float(h) / factor for h in spacing), factor


def mesh_offset_shell_from_sdf(sdf_mm, w_mm, spacing, pad=3, sdf_smooth_sigma_vox=0.0, mc_step_size=2):
    """
    Make a closed (watertight) constant-thickness sheet:
      solid = {|sdf| <= w/2}
      boundary surface: H = |sdf| - w/2 = 0

    Key fix:
      pad with a strictly positive value so the 0-isosurface cannot run out of the domain.
      This forces the surface to "cap" and remain closed instead of being cut at the boundary.

    Notes (memory/perf):
      - Use marching_cubes(step_size>1) to reduce initial triangle explosion.
      - Build Trimesh with process=False here; run decimation + process() later in postprocess_mesh().
    """
    s = sdf_mm.astype(np.float32, copy=False)

    if sdf_smooth_sigma_vox and sdf_smooth_sigma_vox > 0:
        s = ndi.gaussian_filter(s, sigma=float(sdf_smooth_sigma_vox))

    H = (np.abs(s) - 0.5 * float(w_mm)).astype(np.float32, copy=False)

    # must contain 0 to extract isosurface
    hmin, hmax = float(H.min()), float(H.max())
    if not (hmin <= 0.0 <= hmax):
        raise ValueError(
            f"H range [{hmin:.4g}, {hmax:.4g}] does not contain 0. "
            "w_mm is out of range or sdf_mm got clipped too hard."
        )

    step = int(mc_step_size) if mc_step_size else 1
    step = max(step, 1)

    if pad > 0:
        # IMPORTANT: force outside to be strictly positive (no surface outside),
        # so the surface closes instead of being cut by the boundary.
        pad_val = float(hmax) + 1.0
        Hp = np.pad(H, pad_width=pad, mode="constant", constant_values=pad_val)

        verts, faces, _, _ = measure.marching_cubes(
            Hp,
            level=0.0,
            spacing=spacing,
            allow_degenerate=False,
            step_size=step,
        )

        # undo padding shift (mm)
        verts[:, 0] -= pad * spacing[0]
        verts[:, 1] -= pad * spacing[1]
        verts[:, 2] -= pad * spacing[2]
    else:
        verts, faces, _, _ = measure.marching_cubes(
            H,
            level=0.0,
            spacing=spacing,
            allow_degenerate=False,
            step_size=step,
        )

    # IMPORTANT: do NOT process here (it can blow up memory on huge meshes)
    mesh = trimesh.Trimesh(verts, faces, process=False)

    # Do NOT fill holes / invert here. Do it after decimation + process() in postprocess_mesh().
    return mesh


def mesh_from_signed_field_padded(
    H: np.ndarray,
    spacing,
    pad: int = 3,
    mc_step_size: int = 2,
    domain_bounds=None,
    origin=None,
):
    """
    Extract isosurface H=0 from a signed field where:
      H < 0 : inside solid
      H > 0 : outside
    Uses padding with strictly positive values to force capping (avoid boundary cuts).
    """
    H = H.astype(np.float32, copy=False)
    if domain_bounds is not None:
        from domain_geometry import mesh_in_domain
        return mesh_in_domain(H, spacing, origin, domain_bounds, pad=pad, step_size=mc_step_size)

    hmin, hmax = float(H.min()), float(H.max())
    if not (hmin <= 0.0 <= hmax):
        raise ValueError(
            f"H range [{hmin:.4g}, {hmax:.4g}] does not contain 0. "
            "Field is out of range for isosurface extraction."
        )

    step = int(mc_step_size) if mc_step_size else 1
    step = max(step, 1)

    if pad > 0:
        pad_val = float(hmax) + 1.0  # strictly outside
        Hp = np.pad(H, pad_width=pad, mode="constant", constant_values=pad_val)

        verts, faces, _, _ = measure.marching_cubes(
            Hp,
            level=0.0,
            spacing=spacing,
            allow_degenerate=False,
            step_size=step,
        )
        # undo padding shift (mm)
        verts[:, 0] -= pad * spacing[0]
        verts[:, 1] -= pad * spacing[1]
        verts[:, 2] -= pad * spacing[2]
    else:
        verts, faces, _, _ = measure.marching_cubes(
            H,
            level=0.0,
            spacing=spacing,
            allow_degenerate=False,
            step_size=step,
        )

    return trimesh.Trimesh(verts, faces, process=False)


def append_sheet_result_excel(
    args, achieved_rd, w_mm, level_value, out_path,
    tpms_area, tpms_volume, original_volume, specific_surface_area,
    watertight=None, is_volume=None, **analysis,
):
    result_path = resolve_result_path(args.result_out)
    result_path.parent.mkdir(parents=True, exist_ok=True)

    row = {
        **input_result_values(args, "sheet"),
        "type": "sheet",
        "tpms": args.tpms,
        "cell_mm": args.cell,
        "nx": args.nx,
        "ny": args.ny,
        "nz": args.nz,
        "res": args.res,
        "target_rd": args.rd,
        "achieved_rd": achieved_rd,
        "sheet_thickness_mm": w_mm,
        "level": level_value,
        "margin_mm": args.margin,
        "plate_top_mm": args.plate_top,
        "plate_top_overlap_mm": args.plate_top_overlap,
        "plate_bottom_mm": args.plate_bottom,
        "plate_bottom_overlap_mm": args.plate_bottom_overlap,
        "faces_target": args.faces,
        "smooth_iters": args.smooth,
        "tpms_area": tpms_area,
        "tpms_volume": tpms_volume,
        "original_volume": original_volume,
        "specific_surface_area": specific_surface_area,
        "mesh_volume_ratio": tpms_volume / original_volume,
        "rd_abs_error": abs(float(achieved_rd) - float(args.rd)),
        "watertight": watertight,
        "is_volume": is_volume,
    }

    from variable_names import public_results, public_result_frame
    row.update(analysis)
    row.pop("faces", None)  # Legacy input target, not an actual mesh triangle count.
    row = public_results(row)
    selected_columns = selected_result_columns(ALL_RESULT_COLUMNS)
    if not selected_columns:
        raise ValueError("No output columns are selected in output_columns.json")
    df_new = pd.DataFrame(
        [{column: row.get(column) for column in selected_columns}],
        columns=selected_columns,
    )

    if result_path.exists():
        from morphology import read_result_table
        df_old = public_result_frame(read_result_table(result_path)).reindex(columns=selected_columns)
        df_all = pd.concat([df_old, df_new], ignore_index=True)
    else:
        df_all = df_new

    # 임시 파일에 쓴 뒤 교체: 저장 도중 프로세스가 죽어도 기존 결과가 깨지지 않음
    tmp_path = result_path.with_name(f".{result_path.stem}.{os.getpid()}.tmp.xlsx")
    try:
        from morphology import add_analysis_sheets, excel_value
        with pd.ExcelWriter(tmp_path, engine="openpyxl") as writer:
            writer.book.create_sheet('Results')
            # Keep complete serialized distributions even for many pore networks.
            safe = df_all.copy()
            for column in safe.columns:
                safe[column] = [excel_value(writer.book, value, f'row {i+2}: {column}')
                                for i, value in enumerate(safe[column])]
            safe.to_excel(writer, index=False, sheet_name='Results')
            add_analysis_sheets(writer.book, analysis)
        os.replace(tmp_path, result_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    print(f"[Excel saved] {result_path.resolve()}")

def main(argv=None, result_callback=None, check_self_intersection=True, validation_callback=None, detailed_analysis=True):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tpms", choices=TPMS_FUNCS.keys(), default=COMMON_DEFAULTS["tpms"])
    ap.add_argument("--cell", type=float, default=COMMON_DEFAULTS["cell"], help="unit cell size (mm)")
    ap.add_argument("--nx", type=int, default=COMMON_DEFAULTS["nx"])
    ap.add_argument("--ny", type=int, default=COMMON_DEFAULTS["ny"])
    ap.add_argument("--nz", type=int, default=COMMON_DEFAULTS["nz"])
    ap.add_argument("--res", type=int, default=COMMON_DEFAULTS["res"], help="samples per cell edge (80~120 recommended)")
    ap.add_argument("--rd", type=float, default=COMMON_DEFAULTS["rd"], help="target relative density proxy (0~1) [CORE 기준]")
    ap.add_argument("--level", type=float, default=COMMON_DEFAULTS["level"], help="offset of implicit surface (default: 0)")
    ap.add_argument("--pad", type=int, default=COMMON_DEFAULTS["pad"], help="padding cells for watertight robustness (0~5)")
    ap.add_argument("--smooth", type=int, default=COMMON_DEFAULTS["smooth"], help="laplacian smoothing iterations (0~5 recommended)")
    ap.add_argument("--faces", type=int, default=COMMON_DEFAULTS["faces"], help="target face count (decimation), e.g., 150000")
    ap.add_argument("--out", type=str, default=COMMON_DEFAULTS["out"],
                    help="legacy full STL path")
    ap.add_argument("--stl_save", type=parse_bool, default=COMMON_DEFAULTS["stl_save"],
                    help="save STL file (on/off)")
    ap.add_argument("--stl_name", type=str, default=COMMON_DEFAULTS["stl_name"],
                    help="output STL file name; omit to auto-generate")
    ap.add_argument("--stl_path", type=str, default=COMMON_DEFAULTS["stl_path"],
                    help="directory for the output STL")
    ap.add_argument("--result_out", type=str, default=COMMON_DEFAULTS["result_out"],
                    help="combined Sheet/Solid result Excel path")

    ap.add_argument(
        "--margin", type=float, default=COMMON_DEFAULTS["margin"],
        help="geometric margin (mm) added on each side before meshing; used to cut in COMSOL"
    )
    ap.add_argument("--plate_top", type=float, default=COMMON_DEFAULTS["plate_top"],
                help="top reinforcement plate thickness (mm); 0 disables")
    ap.add_argument("--plate_top_overlap", type=float, default=COMMON_DEFAULTS["plate_top_overlap"],
                    help="overlap depth into TPMS from TOP plate (mm)")
    ap.add_argument("--plate_bottom", type=float, default=COMMON_DEFAULTS["plate_bottom"],
                    help="bottom reinforcement plate thickness (mm); 0 disables")
    ap.add_argument("--plate_bottom_overlap", type=float, default=COMMON_DEFAULTS["plate_bottom_overlap"],
                    help="overlap depth into TPMS from BOTTOM plate (mm)")
    ap.add_argument("--mc_sigma", type=float, default=COMMON_DEFAULTS["mc_sigma"],
                    help="meshing 직전 필드 가우시안 스무딩 sigma (voxel 단위); non-manifold 방지. 0이면 비활성")
    ap.add_argument("--no-strict", action="store_true",
                    help="최종 메쉬가 watertight가 아니어도 실패(exit 2) 대신 저장하고 계속")
    ap.add_argument("--debug-raw-exact", action="store_true",
                    help="run the expensive exact self-intersection check on raw marching-cubes mesh")
    ap.add_argument('--match_periodic_boundaries', type=parse_bool, default=False,
                    help='match opposite periodic boundary nodes and cap triangles (default: off)')
    ap.add_argument(
        "--keep_largest",
        type=int,
        choices=[0, 1],
        default=COMMON_DEFAULTS["keep_largest"],
        help="0: keep all components, 1: keep only the largest connected component."
    )
    
    args = ap.parse_args(argv)
    level = 0.0 if args.level is None else float(args.level)
    
    # ===== 자동 저장 파일명 생성: S{cell*nx}_{cell}_{rd}.stl =====
    total_len = args.cell * args.nx
    out_path = None
    if args.stl_save:
        args.out = build_stl_output(
            args.out, args.stl_name, args.stl_path,
            f"S{total_len:.1f}_{args.cell:.1f}_{args.rd:.1f}.stl",
        )
        out_path = resolve_stl_path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        args.out = str(out_path)
    else:
        args.out = None

    validate_args(args)

    # ------------------------------------------------------------
    # (1) Grid / Implicit field
    # ------------------------------------------------------------
    n_cells = (args.nx, args.ny, args.nz)
    Xn, Yn, Zn, spacing = make_grid(args.cell, n_cells, args.res, margin_mm=float(args.margin))
    spacing_for_mesh = spacing  # mm spacing for marching cubes

    coords = (Xn, Yn, Zn) if args.tpms == "custom" else tuple(np.mod(v, 1.0) for v in (Xn, Yn, Zn))
    F_full = TPMS_FUNCS[args.tpms](*coords, k=2 * np.pi).astype(np.float32)
    from domain_geometry import field_is_periodic
    field_period = args.res if args.tpms != "custom" or field_is_periodic(F_full,args.res) else None

    # ------------------------------------------------------------
    # (2) Build approximate signed-distance field in mm for F=level
    #     sdf_for_mesh: mm 단위 signed distance (F-level 기준)
    # ------------------------------------------------------------
    sdf_mm_full = build_sdf_mm_from_F_grad(
        F_full, level=level,
        cell_size_mm=float(args.cell),
        Xn=Xn, Yn=Yn, Zn=Zn,
        spacing=spacing_for_mesh,   # ← 이 줄 추가 (또는 spacing=spacing)
        grad_floor=1e-3,
        cap_mm=0.5 * float(args.cell),
        period_voxels=field_period,
    ).astype(np.float32)

    sdf_for_mesh = sdf_mm_full  # meshing은 full domain(=margin 포함)에서

    # ------------------------------------------------------------
    # (3) Solve sheet thickness w_mm to match target RD on CORE
    #     CORE = margin 제외 영역
    # ------------------------------------------------------------
    dx0 = float(args.cell) / float(args.res)
    add = (int(np.ceil(float(args.margin) / dx0)) if args.margin > 0 else 0) + 3
    sdf_core = sdf_mm_full[add:-add, add:-add, add:-add] if add > 0 else sdf_mm_full

    if not (0.0 < float(args.rd) < 1.0):
        raise ValueError("--rd must be in (0,1)")

    # RD proxy: sheet volume fraction ~ mean(|sdf| <= w/2)
    abs_core = np.abs(sdf_core).astype(np.float32)

    def rd_from_w(w_mm: float) -> float:
        return float((abs_core <= (0.5 * float(w_mm))).mean())

    # bracket w: [w_lo, w_hi]
    w_lo = 0.0
    # upper bound: 안전하게 cell 정도까지 (너무 크면 거의 solid가 됨)
    w_hi = float(args.cell)
    rd_lo = rd_from_w(w_lo)  # ~0
    rd_hi = rd_from_w(w_hi)

    if rd_hi < float(args.rd) - 1e-6:
        # 이 경우는 거의 없지만 (cap_mm/gradient 등으로 sdf 범위가 작게 잘렸을 때) 발생 가능
        raise RuntimeError(
            f"Could not reach target rd={args.rd:.4f} with w_hi={w_hi:.3f}mm (rd_hi={rd_hi:.4f}). "
            f"Try increasing cap_mm or res."
        )

    # bisection
    w_mm = None
    for _ in range(50):
        mid = 0.5 * (w_lo + w_hi)
        rd_mid = rd_from_w(mid)
        if rd_mid >= float(args.rd):
            w_hi = mid
        else:
            w_lo = mid
        w_mm = w_hi
        if abs(rd_mid - float(args.rd)) < 5e-4:
            break

    achieved = rd_from_w(w_mm)
    print(f"[SheetSolve:CORE] target_rd={args.rd:.4f} achieved={achieved:.4f} w_mm={w_mm:.4f}  margin={args.margin}mm add={add}")

    # ------------------------------------------------------------
    # (4) Meshing (single pass) with optional top/bottom plates
    # ------------------------------------------------------------
    # Retain the original physical origin when inserting samples between nodes.
    mesh_origin = tuple(-0.5 * args.cell * count - add * dx0 + 0.5 * spacing_for_mesh[axis]
                        for axis, count in enumerate(n_cells))
    sdf_for_mesh, spacing_for_mesh, refinement = refine_sheet_sampling(
        sdf_for_mesh, spacing_for_mesh, w_mm)
    if field_period:
        field_period *= refinement

    use_top = (args.plate_top is not None and float(args.plate_top) > 0)
    use_bot = (args.plate_bottom is not None and float(args.plate_bottom) > 0)
    
    if use_top or use_bot:
        H_tpms = (np.abs(sdf_for_mesh) - 0.5 * float(w_mm)).astype(np.float32, copy=False)
    
        dz = float(spacing_for_mesh[2])
        if dz <= 0:
            raise ValueError("Invalid dz spacing.")
    
        nz0 = int(H_tpms.shape[2])
    
        # 원래 도메인 경계(= margin 포함된 도메인)
        dx0 = float(args.cell) / float(args.res)
        add_dom = add
        Lz = float(args.cell) * float(args.nz)
        z_start = mesh_origin[2]
        z_bottom = -0.5 * Lz - float(args.margin)
        z_top = 0.5 * Lz + float(args.margin)
    
        # 양쪽 padding
        n_add_top = int(np.ceil(float(args.plate_top) / dz)) + 2 if use_top else 0
        n_add_bot = int(np.ceil(float(args.plate_bottom) / dz)) + 2 if use_bot else 0
    
        pad_val = float(H_tpms.max()) + 1.0  # outside positive
        H_tpms2 = np.pad(H_tpms, ((0,0),(0,0),(n_add_bot, n_add_top)),
                         mode="constant", constant_values=pad_val)
    
        # padded 좌표계: z_start2는 아래로 확장된 만큼 내려감
        z_start2 = z_start - dz * n_add_bot
        nz2 = int(H_tpms2.shape[2])
        z_coords2 = (z_start2 + dz * np.arange(nz2, dtype=np.float32))
        Zmm2 = np.broadcast_to(z_coords2, H_tpms2.shape).astype(np.float32, copy=False)
    
        H_union2 = H_tpms2
    
        # TOP plate
        if use_top:
            z0_top = z_top - float(args.plate_top_overlap)
            z1_top = z_top + float(args.plate_top) + 3*dz
            H_top = np.maximum(z0_top - Zmm2, Zmm2 - z1_top).astype(np.float32, copy=False)
            H_union2 = np.minimum(H_union2, H_top)
    
        # BOTTOM plate
        if use_bot:
            z0_bot = z_bottom - float(args.plate_bottom) - 3*dz
            z1_bot = z_bottom + float(args.plate_bottom_overlap)
            H_bot = np.maximum(z0_bot - Zmm2, Zmm2 - z1_bot).astype(np.float32, copy=False)
            H_union2 = np.minimum(H_union2, H_bot)
    
        H_for_mesh = H_union2

    else:
        # 플레이트 없는 경우도 동일한 가드/재시도 경로를 타도록 H 필드를 직접 구성
        H_for_mesh = (np.abs(sdf_for_mesh) - 0.5 * float(w_mm)).astype(np.float32, copy=False)
    from domain_geometry import domain_bounds
    physical_bounds = domain_bounds(args.cell, n_cells, args.margin, args.plate_bottom, args.plate_top)
    grid_origin = (mesh_origin[0], mesh_origin[1], mesh_origin[2]
                   - (n_add_bot*spacing_for_mesh[2] if use_top or use_bot else 0))

    # ------------------------------------------------------------
    # (5) Meshing with watertight guarantee + Postprocess
    #
    # marching cubes는 "모든 그리드 노드 값 != iso-level"일 때만 watertight
    # 2-manifold를 보장한다. 대칭 TPMS + 정합 해상도 + 복셀 정수배 플레이트
    # 조합에서는 노드 값이 정확히 0인 지점이 다수 생기고, 거기서 만들어진
    # degenerate 삼각형을 후처리가 제거하며 열린 loop가 된다.
    # 해결: |field| < eps 노드를 -eps(내부)로 밀어 퇴화 조건을 원천 차단.
    # ------------------------------------------------------------
    def extract_and_post(base_field, sigma_vox: float, eps_scale: float, step: int):
        fld = base_field
        # Smoothing |sdf|-w/2 over a wider radius can erase a thin sheet.
        # Keep the radius below a quarter of its thickness, including retries.
        safe_sigma = float(w_mm) / (4.0 * float(min(spacing_for_mesh)))
        if sigma_vox > safe_sigma:
            print(f"[Sheet smoothing] limited sigma {sigma_vox:.3g} to {safe_sigma:.3g} for thickness {w_mm:.4g} mm")
            sigma_vox = safe_sigma
        if sigma_vox and sigma_vox > 0:
            from domain_geometry import smooth_field
            fld = smooth_field(fld, sigma_vox, field_period,
                               axes=(0, 1) if use_top or use_bot else (0, 1, 2))
        eps = float(eps_scale) * float(min(spacing_for_mesh))
        fld = np.where(np.abs(fld) < eps, -eps, fld).astype(np.float32)

        if not np.any(fld < 0):
            raise ValueError("The sheet is too thin to resolve at this resolution. Increase Resolution per Cell or Target Relative Density.")

        m = mesh_from_signed_field_padded(fld, spacing_for_mesh, pad=args.pad, mc_step_size=step,
                                          domain_bounds=physical_bounds, origin=grid_origin)
        from domain_geometry import finish_domain_mesh
        m = finish_domain_mesh(m, physical_bounds, args.cell, args.margin, args.plate_bottom, args.plate_top,
                               custom=args.tpms == "custom", match_periodic=args.match_periodic_boundaries)
        print(f"[Mesh] sigma={sigma_vox} eps={eps:.2e} step={step}")
        raw_status = log_mesh_status(
            "marching-cubes", m,
            check_self_intersection=bool(args.debug_raw_exact) and check_self_intersection,
        )
        target_faces = None if args.faces == 0 else args.faces
        mp = postprocess_mesh(
            m, args.smooth, target_faces,
            keep_largest=bool(args.keep_largest), input_status=raw_status,
            check_self_intersection=False,
        )
        post_status = log_mesh_status("postprocess-result", mp, check_self_intersection=False)
        return mp, post_status

    # Use every sample for accurate boundary caps, including thin sheets.
    # Failed validation retries with increased smoothing and epsilon.
    attempts = [
        (float(args.mc_sigma), 1e-4, 1),
        (float(args.mc_sigma) + 0.4, 1e-3, 1),
        (float(args.mc_sigma) + 0.8, 1e-2, 1),
    ]
    mesh_pp, final_status = generate_validated_mesh(
        lambda *parameters: extract_and_post(H_for_mesh, *parameters),
        attempts, physical_bounds, out_path if args.stl_save else None,
        strict=not args.no_strict, check_self_intersection=check_self_intersection,
    )
    if args.stl_save:
        print(f"[Saved] {out_path}")
    else:
        print("[STL skipped] stl_save=off")

    if validation_callback is not None:
        validation_callback(final_status)
    tpms_area = mesh_pp.area
    tpms_volume = abs(mesh_pp.volume)
    original_volume = (args.cell ** 3) * args.nx * args.ny * args.nz
    specific_surface_area = tpms_area / original_volume
    from morphology import analyze_mesh
    analysis = analyze_mesh(mesh_pp, args.cell / args.res, detailed=detailed_analysis)
    
    (result_callback or append_sheet_result_excel)(
        args=args,
        achieved_rd=achieved,
        w_mm=w_mm,
        level_value=level,
        out_path=out_path,
        tpms_area=tpms_area,
        tpms_volume=tpms_volume,
        original_volume=original_volume,
        specific_surface_area=specific_surface_area,
        watertight=bool(mesh_pp.is_watertight),
        is_volume=bool(mesh_pp.is_volume),
        **analysis,
    )

if __name__ == "__main__":
    main()
