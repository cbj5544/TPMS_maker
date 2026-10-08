from __future__ import annotations
import pandas as pd
from pathlib import Path
import argparse
import os
import sys
import traceback
import numpy as np
from skimage import measure
import trimesh
from scipy import ndimage as ndi
from output_columns import ALL_RESULT_COLUMNS, input_result_values, resolve_result_path, selected_result_columns
from tpms_defaults import COMMON_DEFAULTS, build_stl_output, parse_bool
from mesh_validation import (
    export_validated_stl,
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

TPMS_FUNCS = {"g": f_gyroid, "p": f_primitive, "d": f_diamond, "i": f_iwp, "n": f_neovius}

_OPEN3D_WARNING_SHOWN = False


def load_open3d_optional():
    """Open3D가 설치된 경우에만 반환한다.

    Open3D는 감면(decimation) 품질을 높이는 선택 의존성이다. 설치되어 있지
    않아도 기본 trimesh repair 경로로 STL 생성은 계속할 수 있어야 한다.
    """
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
# Solid/domain RD from level
# ---------------------------
def rd_from_level(F: np.ndarray, level: float, side: str = "pos") -> float:
    if side == "pos":
        return float((F >= level).mean())
    elif side == "neg":
        return float((F < level).mean())
    else:
        raise ValueError("side must be 'pos' or 'neg'")

def solve_level_for_target_rd(
    F: np.ndarray,
    target_rd: float,
    side: str = "pos",
    iters: int = 50,
    lo_q: float = 0.1,
    hi_q: float = 99.9,
):
    if not (0.0 < target_rd < 1.0):
        raise ValueError("target_rd must be in (0,1).")

    f = F[np.isfinite(F)]
    if f.size == 0:
        raise RuntimeError("F has no finite values.")

    lo = float(np.percentile(f, lo_q))
    hi = float(np.percentile(f, hi_q))

    rd_lo = rd_from_level(F, lo, side)
    rd_hi = rd_from_level(F, hi, side)

    for _ in range(20):
        rmin, rmax = (min(rd_lo, rd_hi), max(rd_lo, rd_hi))
        if rmin <= target_rd <= rmax:
            break
        span = (hi - lo)
        lo -= span
        hi += span
        rd_lo = rd_from_level(F, lo, side)
        rd_hi = rd_from_level(F, hi, side)
    else:
        raise RuntimeError(f"Could not bracket target_rd={target_rd:.4f}. "
                           f"Got rd(lo)={rd_lo:.4f}, rd(hi)={rd_hi:.4f}.")

    best_level = None
    best_err = 1e18
    best_rd = None

    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        rd_mid = rd_from_level(F, mid, side)
        err = abs(rd_mid - target_rd)

        if err < best_err:
            best_err = err
            best_level = mid
            best_rd = rd_mid

        if side == "pos":
            if rd_mid > target_rd:
                lo = mid
            else:
                hi = mid
        else:
            if rd_mid < target_rd:
                lo = mid
            else:
                hi = mid

    return float(best_level), float(best_rd), float(best_err)


# ---------------------------
# SDF approximation for TPMS boundary in mm (needed for proper union with mm plate)
# ---------------------------
def build_sdf_mm_from_F_grad(
    F: np.ndarray,
    level: float,
    cell_size_mm: float,
    Xn: np.ndarray,
    Yn: np.ndarray,
    Zn: np.ndarray,
    grad_floor: float = 1e-3,
    cap_mm: float | None = None,
    period_voxels: int | None = None,
):
    dxn = float(Xn[1, 0, 0] - Xn[0, 0, 0])
    dyn = float(Yn[0, 1, 0] - Yn[0, 0, 0])
    dzn = float(Zn[0, 0, 1] - Zn[0, 0, 0])

    from domain_geometry import periodic_gradient
    dFdx_n, dFdy_n, dFdz_n = periodic_gradient(F - level, (dxn, dyn, dzn), period_voxels)
    grad_n = np.sqrt(dFdx_n**2 + dFdy_n**2 + dFdz_n**2)
    grad_n = np.maximum(grad_n, float(grad_floor))

    sdf_local = (F - level) * (cell_size_mm / grad_n)
    sdf_local = np.nan_to_num(sdf_local, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)

    if cap_mm is None:
        cap_mm = 0.5 * float(cell_size_mm)
    sdf_local = np.clip(sdf_local, -float(cap_mm), +float(cap_mm)).astype(np.float32)
    return sdf_local


# ---------------------------
# Signed distance for TOP slab plate (in mm), infinite in x/y
# ---------------------------
def sdf_top_slab_mm(Zmm: np.ndarray, z_top_mm: float, thickness_mm: float, overlap_mm: float) -> np.ndarray:
    t = float(thickness_mm)
    if t <= 0:
        # no plate: positive everywhere (outside)
        return np.full_like(Zmm, +1e9, dtype=np.float32)

    # slab occupies [z0, z1] with extra overlap downward into TPMS
    z1 = float(z_top_mm)
    z0 = float(z_top_mm - t - float(overlap_mm))

    z = Zmm.astype(np.float32, copy=False)

    # signed distance (negative inside slab)
    # inside: -min(z-z0, z1-z), outside: distance to nearest face
    inside = (z >= z0) & (z <= z1)
    d = np.empty_like(z, dtype=np.float32)

    d_out_low = (z0 - z)  # z < z0
    d_out_high = (z - z1) # z > z1
    d[~inside] = np.where(z < z0, d_out_low, d_out_high)[~inside]

    d_inside = np.minimum(z - z0, z1 - z)
    d[inside] = -d_inside[inside]
    return d


# ---------------------------
# Meshing a levelset field with padding (single marching cubes)
# ---------------------------
def mesh_levelset_padded(field: np.ndarray, level: float, spacing, pad: int = 3, pad_value: float = 1.0, step_size: int = 1, domain_bounds=None, origin=None):
    G = (field - level).astype(np.float32, copy=False)
    if domain_bounds is not None:
        from domain_geometry import mesh_in_domain
        return mesh_in_domain(G, spacing, origin, domain_bounds, pad=pad, step_size=step_size)

    if pad > 0:
        Gp = np.pad(G, pad_width=pad, mode="constant", constant_values=float(pad_value))
        verts, faces, _, _ = measure.marching_cubes(
            Gp, level=0.0, spacing=spacing, allow_degenerate=False, step_size=int(step_size)
        )
        verts[:, 0] -= pad * spacing[0]
        verts[:, 1] -= pad * spacing[1]
        verts[:, 2] -= pad * spacing[2]
    else:
        verts, faces, _, _ = measure.marching_cubes(G, level=0.0, spacing=spacing, allow_degenerate=False, step_size=int(step_size))

    mesh = trimesh.Trimesh(verts, faces, process=True)
    mesh.process(validate=True)
    if mesh.is_volume and mesh.volume < 0:
        mesh.invert()
    return mesh


# ---------------------------
# Postprocess (decimation + optional smoothing)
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

                o3m = o3m.simplify_quadric_decimation(
                    target_number_of_triangles=target_faces
                )

                o3m.remove_degenerate_triangles()
                o3m.remove_duplicated_triangles()
                o3m.remove_duplicated_vertices()
                o3m.remove_non_manifold_edges()
                o3m.remove_unreferenced_vertices()

                out = trimesh.Trimesh(
                    vertices=np.asarray(o3m.vertices),
                    faces=np.asarray(o3m.triangles),
                    process=False,
                )

    # decimation 이후 repair
    out = repair_mesh_basic(out)

    # smoothing 이후 다시 repair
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


def append_solid_result_excel(
    args, achieved_rd, level_value, out_path,
    tpms_area, tpms_volume, original_volume, specific_surface_area,
    watertight=None, is_volume=None,
):
    result_path = resolve_result_path(args.result_out)
    result_path.parent.mkdir(parents=True, exist_ok=True)

    row = {
        **input_result_values(args, "solid"),
        "type": "solid",
        "tpms": args.tpms,
        "cell_mm": args.cell,
        "nx": args.nx,
        "ny": args.ny,
        "nz": args.nz,
        "res": args.res,
        "target_rd": args.rd,
        "achieved_rd": achieved_rd,
        "side": args.side,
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
        df_old = public_result_frame(pd.read_excel(result_path)).reindex(columns=selected_columns)
        df_all = pd.concat([df_old, df_new], ignore_index=True)
    else:
        df_all = df_new

    # 임시 파일에 쓴 뒤 교체: 저장 도중 프로세스가 죽어도 기존 결과가 깨지지 않음
    tmp_path = result_path.with_name(f".{result_path.stem}.{os.getpid()}.tmp.xlsx")
    try:
        df_all.to_excel(tmp_path, index=False, engine="openpyxl")
        os.replace(tmp_path, result_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    print(f"[Excel saved] {result_path.resolve()}")

def main(argv=None, result_callback=None, check_self_intersection=True, validation_callback=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tpms", choices=TPMS_FUNCS.keys(), default=COMMON_DEFAULTS["tpms"])
    ap.add_argument("--cell", type=float, default=COMMON_DEFAULTS["cell"], help="unit cell size (mm)")
    ap.add_argument("--nx", type=int, default=COMMON_DEFAULTS["nx"])
    ap.add_argument("--ny", type=int, default=COMMON_DEFAULTS["ny"])
    ap.add_argument("--nz", type=int, default=COMMON_DEFAULTS["nz"])
    ap.add_argument("--res", type=int, default=COMMON_DEFAULTS["res"], help="samples per cell edge (80~120 recommended)")

    ap.add_argument("--rd", type=float, default=COMMON_DEFAULTS["rd"], help="target relative density (0~1) for SOLID/domain (CORE only)")
    ap.add_argument("--side", choices=["pos", "neg"], default="neg", help="solid side: pos=(F>=level), neg=(F<level)")
    ap.add_argument("--level", type=float, default=COMMON_DEFAULTS["level"], help="(optional) override level; if omitted, solve level from RD")

    ap.add_argument("--pad", type=int, default=COMMON_DEFAULTS["pad"], help="padding voxels for watertight robustness (0~5)")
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
    ap.add_argument("--margin", type=float, default=COMMON_DEFAULTS["margin"], help="geometric margin (mm) added on each side before meshing")

    ap.add_argument("--plate_top", type=float, default=COMMON_DEFAULTS["plate_top"], help="TOP plate thickness (mm)")
    ap.add_argument("--plate_top_overlap", type=float, default=COMMON_DEFAULTS["plate_top_overlap"], help="TOP overlap into TPMS (mm)")
    ap.add_argument("--plate_bottom", type=float, default=COMMON_DEFAULTS["plate_bottom"], help="BOTTOM plate thickness (mm)")
    ap.add_argument("--plate_bottom_overlap", type=float, default=COMMON_DEFAULTS["plate_bottom_overlap"], help="BOTTOM overlap into TPMS (mm)")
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

        
    # auto filename
    total_len = args.cell * args.nx
    out_path = None
    if args.stl_save:
        args.out = build_stl_output(
            args.out, args.stl_name, args.stl_path,
            f"Solid{total_len:.1f}_{args.cell:.1f}_{args.rd:.1f}_{args.side}.stl",
        )
        out_path = resolve_stl_path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        args.out = str(out_path)
    else:
        args.out = None

    validate_args(args)

    n_cells = (args.nx, args.ny, args.nz)

    # Grid + implicit field (FULL: includes margin)
    Xn, Yn, Zn, spacing = make_grid(args.cell, n_cells, args.res, margin_mm=args.margin)
    coords = (Xn, Yn, Zn) if args.tpms == "custom" else tuple(np.mod(v, 1.0) for v in (Xn, Yn, Zn))
    F_full = TPMS_FUNCS[args.tpms](*coords, k=2 * np.pi).astype(np.float32)
    from domain_geometry import field_is_periodic
    field_period = args.res if args.tpms != "custom" or field_is_periodic(F_full,args.res) else None

    # Core slice for RD/level solve (exclude margin voxels)
    dx0 = args.cell / float(args.res)
    add = (int(np.ceil(args.margin / dx0)) if args.margin > 0 else 0) + 3
    F_core = F_full[add:-add, add:-add, add:-add] if add > 0 else F_full

    print(f"[Core] margin={args.margin} mm  dx0={dx0:.6g} mm  add={add} vox  full_shape={F_full.shape}  core_shape={F_core.shape}")

    # Solve/choose level (CORE)
    if args.level is None:
        level, achieved_rd, err = solve_level_for_target_rd(F_core, target_rd=args.rd, side=args.side)
        print(f"[LevelSolve:CORE] side={args.side} target_rd={args.rd:.4f} achieved={achieved_rd:.4f} |err|={err:.4f} level={level:.6f}")
    else:
        level = float(args.level)
        achieved_rd = rd_from_level(F_core, level, side=args.side)
        print(f"[LevelOverride:CORE] side={args.side} level={level:.6f} achieved_rd={achieved_rd:.4f} (target={args.rd:.4f})")

    print(f"[TPMS] type={args.tpms}  cell={args.cell}mm  n_cells={n_cells}  res/cell={args.res}  pad={args.pad}")

    # Build TPMS boundary SDF in mm around F=level
    sdf_tpms_mm = build_sdf_mm_from_F_grad(
        F_full, level=level, cell_size_mm=args.cell, Xn=Xn, Yn=Yn, Zn=Zn, grad_floor=1e-3, cap_mm=0.5*args.cell,
        period_voxels=field_period,
    )

    # Make inside negative according to side:
    # - side='neg': inside is F<level => sdf already negative inside
    # - side='pos': inside is F>=level => flip sign so inside becomes negative
    if args.side == "pos":
        sdf_tpms_mm = (-sdf_tpms_mm).astype(np.float32, copy=False)

    # TOP slab SDF in mm (inside negative)
    # We want the plate to sit ABOVE the original TPMS domain:
    #   plate occupies z in [z_top - overlap, z_top + plate_top]
    # To mesh it in one shot, extend (pad) the TPMS SDF only in +Z.
    dz = float(spacing[2])
    if dz <= 0:
        raise ValueError("Invalid dz spacing.")

    nz0 = int(sdf_tpms_mm.shape[2])

    # make_grid() is centered at the origin and includes the margin on both sides.
    Lz = float(args.cell) * float(args.nz)
    z_start = -0.5 * Lz - float(add) * float(dx0) + 0.5 * dz

    # original domain top (before +Z padding)
    z_top_mm = 0.5 * Lz + float(args.margin)

    # --- Pad in Z to accommodate optional TOP and BOTTOM plates (single meshing pass)
    use_top = (args.plate_top is not None and float(args.plate_top) > 0.0)
    use_bot = (args.plate_bottom is not None and float(args.plate_bottom) > 0.0)

    n_add_top = int(np.ceil(float(args.plate_top) / dz)) + 2 if use_top else 0
    n_add_bot = int(np.ceil(float(args.plate_bottom) / dz)) + 2 if use_bot else 0

    if (n_add_top > 0) or (n_add_bot > 0):
        pad_val = float(np.max(sdf_tpms_mm)) + 1.0  # outside positive
        sdf_tpms2 = np.pad(
            sdf_tpms_mm, ((0, 0), (0, 0), (n_add_bot, n_add_top)),
            mode="constant", constant_values=pad_val
        )
        z_start2 = z_start - dz * n_add_bot
    else:
        sdf_tpms2 = sdf_tpms_mm
        z_start2 = z_start

    nz2 = int(sdf_tpms2.shape[2])
    z_coords2 = (z_start2 + dz * np.arange(nz2, dtype=np.float32))
    Zmm2 = np.broadcast_to(z_coords2, sdf_tpms2.shape).astype(np.float32, copy=False)

    def slab_sdf(Z, z0, z1):
        # Signed distance to slab [z0, z1] (negative inside)
        outside = np.maximum(z0 - Z, Z - z1)
        inside = -np.minimum(Z - z0, z1 - Z)
        return np.where((Z >= z0) & (Z <= z1), inside, outside).astype(np.float32, copy=False)

    sdf_union_mm = sdf_tpms2.astype(np.float32, copy=False)

    # TOP plate range: overlap downward, thickness upward
    if use_top:
        z0_top = z_top_mm - float(args.plate_top_overlap)
        z1_top = z_top_mm + float(args.plate_top) + 3*dz
        sdf_top = slab_sdf(Zmm2, z0_top, z1_top)
        sdf_union_mm = np.minimum(sdf_union_mm, sdf_top)

    # BOTTOM plate range: thickness downward, overlap upward
    if use_bot:
        z_bottom_mm = -0.5 * Lz - float(args.margin)
        z0_bot = z_bottom_mm - float(args.plate_bottom) - 3*dz
        z1_bot = z_bottom_mm + float(args.plate_bottom_overlap)
        sdf_bot = slab_sdf(Zmm2, z0_bot, z1_bot)
        sdf_union_mm = np.minimum(sdf_union_mm, sdf_bot)

    sdf_union_mm = sdf_union_mm.astype(np.float32, copy=False)
    from domain_geometry import domain_bounds
    physical_bounds = domain_bounds(args.cell, n_cells, args.margin, args.plate_bottom, args.plate_top)
    grid_origin = (-0.5*args.cell*args.nx - add*dx0 + 0.5*spacing[0],
                   -0.5*args.cell*args.ny - add*dx0 + 0.5*spacing[1], z_start2)

    # ------------------------------------------------------------
    # Meshing with watertight guarantee
    #
    # 핵심: marching cubes는 "모든 그리드 노드 값 != iso-level"일 때만
    # watertight 2-manifold를 보장한다. level=0 + 대칭 TPMS + 정합 해상도
    # + 복셀 정수배 플레이트 두께 조합에서는 노드 값이 정확히 0인 지점이
    # 수천 개 생기고, 거기서 만들어진 degenerate 삼각형을 후처리가 제거하며
    # 열린 loop가 된다. 해결: |field| < eps 인 노드를 -eps(내부)로 밀어내
    # 퇴화 조건을 원천 차단. (기하 이동량은 eps ~ 1e-4 voxel로 무시 가능,
    # 내부로 밀어야 접점이 끊기지 않고 재료로 연결되어 FEM에도 유리)
    # ------------------------------------------------------------
    def extract_and_post(base_field, sigma_vox: float, eps_scale: float):
        fld = base_field
        if sigma_vox and sigma_vox > 0:
            from domain_geometry import smooth_field
            fld = smooth_field(fld, sigma_vox, field_period,
                               axes=(0, 1) if use_top or use_bot else (0, 1, 2))
        eps = float(eps_scale) * float(min(spacing))
        fld = np.where(np.abs(fld) < eps, -eps, fld).astype(np.float32)

        pv = float(np.max(fld)) + 1.0
        m = mesh_levelset_padded(fld, level=0.0, spacing=spacing, pad=args.pad, pad_value=pv, step_size=1,
                                domain_bounds=physical_bounds, origin=grid_origin)
        from domain_geometry import finish_domain_mesh
        m = finish_domain_mesh(m, physical_bounds, args.cell, args.margin, args.plate_bottom, args.plate_top,
                               custom=args.tpms == "custom", match_periodic=args.match_periodic_boundaries)
        print(f"[Mesh:UNION] sigma={sigma_vox} eps={eps:.2e}")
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

    # 실패 시 스무딩/eps를 키워 자동 재시도 (decimation이 드물게 manifold를 깨는 경우 대비)
    attempts = [
        (float(args.mc_sigma), 1e-4),
        (float(args.mc_sigma) + 0.4, 1e-3),
        (float(args.mc_sigma) + 0.8, 1e-2),
    ]
    mesh_pp = None
    for k, (sig, esc) in enumerate(attempts):
        if k > 0:
            print(f"[Retry {k}] mesh validation failed; retrying with sigma={sig}, eps_scale={esc}")
        mesh_pp, final_status = extract_and_post(sdf_union_mm, sig, esc)
        if final_status.valid:
            break

    print("[Final validation] " + ("valid" if final_status.valid else "invalid"))
    if not final_status.valid:
        print("[ERROR] Mesh validation failed: " + "; ".join(final_status.reasons))
        if not args.no_strict:
            print("[STRICT] Invalid STL will not be saved.")
            sys.exit(2)
    '''
    # Normalize Z so the lowest point sits on the build plate (Z=0)
    min_z = float(mesh_pp.bounds[0][2])
    if min_z != 0.0:
        mesh_pp.apply_translation([0.0, 0.0, -min_z])
    '''
    # Center the final STL at the origin
    bbox_center = mesh_pp.bounds.mean(axis=0)
    mesh_pp.apply_translation(-bbox_center)
    mesh_pp.metadata["clip_bounds"] = (physical_bounds-bbox_center).tolist()
    
    if args.stl_save:
        print("[About to save] ->", out_path)
    else:
        print("[STL skipped] stl_save=off")
        final_status = log_mesh_status("final-unsaved",mesh_pp,check_self_intersection=check_self_intersection)

    try:
        if args.stl_save:
            mesh_pp, saved_status = export_validated_stl(
                mesh_pp, out_path, strict=not args.no_strict,
                check_self_intersection=check_self_intersection,
            )
            print("[Saved OK] ->", out_path)
            print("[Exists after save] ->", out_path.exists())
        
        if validation_callback is not None:
            validation_callback(saved_status if args.stl_save else final_status)
        tpms_area = mesh_pp.area
        tpms_volume = abs(mesh_pp.volume)
        original_volume = (args.cell ** 3) * args.nx * args.ny * args.nz
        specific_surface_area = tpms_area / original_volume
        
        (result_callback or append_solid_result_excel)(
            args=args,
            achieved_rd=achieved_rd,
            level_value=level,
            out_path=out_path,
            tpms_area=tpms_area,
            tpms_volume=tpms_volume,
            original_volume=original_volume,
            specific_surface_area=specific_surface_area,
            watertight=bool(mesh_pp.is_watertight),
            is_volume=bool(mesh_pp.is_volume),
        )   
    except Exception as e:
        print("[SAVE FAILED]", repr(e))
        traceback.print_exc()
        # 실패를 상위(배치 러너)에 알리도록 반드시 비정상 종료 코드로 끝냄
        sys.exit(1)


if __name__ == "__main__":
    main()
