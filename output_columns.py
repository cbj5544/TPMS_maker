"""Shared result-column definitions and selection loading."""

from __future__ import annotations

import json
from pathlib import Path
from tpms_defaults import INPUT_DEFAULTS
from variable_names import RESULT_NAMES, is_storage_column
from morphology import METRIC_COLUMNS

# Legacy engine Excel exports contain a requested target, not an actual count.
LEGACY_RESULT_NAMES = {**RESULT_NAMES, "faces": "target_triangle_count"}

BASE = Path(__file__).resolve().parent
OUTPUT_CONFIG_PATH = BASE / "output_columns.json"
DEFAULT_RESULT_PATH = BASE / "out" / "result.xlsx"

INPUT_RESULT_COLUMNS = tuple(column for column in INPUT_DEFAULTS if not is_storage_column(column))
SHEET_INPUT_COLUMNS = tuple(column for column in INPUT_RESULT_COLUMNS if column != "side")

SHEET_METRIC_COLUMNS = (
    "type", "tpms", "cell_mm", "nx", "ny", "nz", "res", "target_rd", "achieved_rd",
    "sheet_thickness_mm", "level", "margin_mm", "plate_top_mm",
    "plate_top_overlap_mm", "plate_bottom_mm", "plate_bottom_overlap_mm",
    "faces_target", "smooth_iters", "tpms_area", "tpms_volume",
    "original_volume", "specific_surface_area", "mesh_volume_ratio",
    "rd_abs_error", "watertight", "is_volume",
)

SOLID_METRIC_COLUMNS = (
    "type", "tpms", "cell_mm", "nx", "ny", "nz", "res", "target_rd", "achieved_rd",
    "side", "level", "margin_mm", "plate_top_mm", "plate_top_overlap_mm",
    "plate_bottom_mm", "plate_bottom_overlap_mm", "faces_target", "smooth_iters",
    "tpms_area", "tpms_volume", "original_volume",
    "specific_surface_area", "mesh_volume_ratio", "rd_abs_error", "watertight",
    "is_volume",
)

SHEET_RESULT_COLUMNS = tuple(dict.fromkeys(SHEET_INPUT_COLUMNS + SHEET_METRIC_COLUMNS + METRIC_COLUMNS))
SOLID_RESULT_COLUMNS = tuple(dict.fromkeys(INPUT_RESULT_COLUMNS + SOLID_METRIC_COLUMNS + METRIC_COLUMNS))
ALL_RESULT_COLUMNS = tuple(dict.fromkeys(INPUT_RESULT_COLUMNS + SHEET_RESULT_COLUMNS + SOLID_RESULT_COLUMNS))


def input_result_values(args, result_type: str) -> dict:
    values = {column: getattr(args, column, None) for column in INPUT_RESULT_COLUMNS}
    values["type"] = result_type
    return values


def resolve_result_path(value) -> Path:
    if value is None or not str(value).strip():
        return DEFAULT_RESULT_PATH
    path = Path(str(value).strip()).expanduser()
    if not path.suffix:
        path = path.with_suffix(".xlsx")
    elif path.suffix.lower() != ".xlsx":
        raise ValueError(f"Result output must be an .xlsx file: {path}")
    if not path.is_absolute():
        path = BASE / path
    return path.resolve()


def selected_result_columns(available, config_path: Path | None = None) -> list[str]:
    """Return configured columns in saved order; missing/invalid config means all."""
    if config_path is None:
        config_path = OUTPUT_CONFIG_PATH
    available = tuple(dict.fromkeys(LEGACY_RESULT_NAMES.get(key, key) for key in available
                                    if not is_storage_column(key)))
    if not config_path.exists():
        return list(available)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        selected = data["columns"]
        if not isinstance(selected, list) or not all(isinstance(v, str) for v in selected):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        print(f"[Warning] Invalid output column config; saving all columns: {config_path}")
        return list(available)
    selected = list(dict.fromkeys(LEGACY_RESULT_NAMES.get(key, key) for key in selected))
    return [column for column in selected if column in available]
