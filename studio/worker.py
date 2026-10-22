"""One disposable generation process; completion is an atomic report file."""
from dataclasses import asdict
import json
from pathlib import Path
import time

from .model import Design, atomic_json
from .formula import engine_function, validate_surface


def generate(request_path):
    request_path = Path(request_path)
    request = json.loads(request_path.read_text(encoding="utf-8"))
    requested = Design.from_dict(request["design"])
    preview = request["preview"]
    if type(preview) is not bool:
        raise ValueError("preview must be a boolean")
    design = requested.for_job(preview)
    warnings = validate_surface(design.custom_expression, (design.nx, design.ny, design.nz)) if design.tpms == "custom" else []
    directory = request_path.parent
    mesh_path = directory / "model.stl"
    started = time.monotonic()
    print(f"[Studio] {'Preview' if preview else 'Final'} / res={design.res} / voxels={design.voxels:,}", flush=True)
    import sheet
    import solid
    import trimesh

    result = {}
    status = None

    def collect_validation(value):
        nonlocal status
        status = value

    def collect(**values):
        for key, value in values.items():
            if key not in ("args", "out_path"):
                result[key] = value

    engine = sheet if design.kind == "sheet" else solid
    previous = engine.TPMS_FUNCS.get("custom")
    if design.tpms == "custom":
        engine.TPMS_FUNCS["custom"] = engine_function(design.custom_expression)
    try:
        engine.main(design.engine_args(mesh_path), result_callback=collect,
                    check_self_intersection=not preview, validation_callback=collect_validation,
                    detailed_analysis=not preview)
    finally:
        if design.tpms == "custom":
            if previous is None:
                engine.TPMS_FUNCS.pop("custom", None)
            else:
                engine.TPMS_FUNCS["custom"] = previous
    if not result or not mesh_path.is_file():
        raise RuntimeError("The generator produced no mesh result.")
    mesh = trimesh.load_mesh(mesh_path, process=True)
    from domain_geometry import domain_bounds, inspect_periodic_boundaries
    bounds = domain_bounds(design.cell,(design.nx,design.ny,design.nz),design.margin,design.plate_bottom,design.plate_top)
    widths = bounds[1]-bounds[0]
    axes = [axis for axis in range(3) if abs(widths[axis]/design.cell-round(widths[axis]/design.cell))<1e-9
            and (axis!=2 or not (design.plate_top or design.plate_bottom))]
    # Engines centre the physical envelope. Some Custom surfaces do not fill it.
    bounds -= bounds.mean(axis=0)
    periodic = inspect_periodic_boundaries(mesh,bounds,axes,tolerance=max(1e-6,design.cell*1e-5))
    if design.tpms == "custom" and any(not item["matched"] for item in periodic.values()):
        warnings.append("Custom boundary meshes do not match on every periodic axis.")
    if design.faces:
        warnings.append("Triangle reduction skipped to preserve cut boundaries.")
    if design.margin and len(axes)<2:
        warnings.append("Margin changes the period span; X/Y boundaries are not guaranteed periodic.")
    if status is None:
        raise RuntimeError("The generator did not return a validation result.")
    if not status.valid:
        raise RuntimeError("Saved mesh validation failed: " + "; ".join(status.reasons))
    result.update({
        "faces": len(mesh.faces), "mesh_volume_ratio": result["tpms_volume"] / result["original_volume"],
        "rd_abs_error": abs(result["achieved_rd"] - design.rd),
        "preview": preview, "requested": asdict(requested), "effective": asdict(design),
        "bounds": mesh.bounds.tolist(), "validation": asdict(status),
        "elapsed_seconds": time.monotonic() - started,
        "warnings": warnings,
        "periodic_boundaries": periodic,
        "overscan_voxels": 3,
        "overscan_mm_per_face": 3*design.cell/design.res,
    })
    for axis, length in zip("xyz", mesh.extents):
        result[f"mesh_size_{axis}_mm"] = float(length)
    atomic_json(directory / "report.json", result)
    print("[Studio] Complete", flush=True)
