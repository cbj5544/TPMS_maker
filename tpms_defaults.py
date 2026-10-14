"""Shared, conservative defaults for a 1 x 1 x 1 TPMS model."""

from pathlib import Path

DEFAULT_OUTPUT_DIR = Path("out")

COMMON_DEFAULTS = {
    "tpms": "g",
    "cell": 5.0,
    "nx": 1,
    "ny": 1,
    "nz": 1,
    "res": 128,
    "rd": 0.4,
    "level": None,
    "pad": 3,
    "smooth": 0,
    "faces": 150000,
    "out": None,
    "stl_save": True,
    "stl_name": None,
    "stl_path": str(DEFAULT_OUTPUT_DIR),
    "result_out": str(DEFAULT_OUTPUT_DIR / "result.xlsx"),
    "margin": 0.0,
    "plate_top": 0.0,
    "plate_top_overlap": 0.0,
    "plate_bottom": 0.0,
    "plate_bottom_overlap": 0.0,
    "mc_sigma": 0.7,
    "no_strict": False,
    "keep_largest": 0,
}

INPUT_DEFAULTS = {
    **COMMON_DEFAULTS,
    "side": "pos",
    "type": "both",
}


def display_default(column: str) -> str:
    value = INPUT_DEFAULTS.get(column)
    if value is None:
        return "자동"
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"Expected on/off boolean value, got: {value!r}")


def build_stl_output(legacy_out, stl_name, stl_path, generated_name: str) -> str:
    """Combine the separated STL name/path while keeping --out compatibility."""
    if legacy_out is not None and str(legacy_out).strip():
        return str(legacy_out).strip()
    name = Path(str(stl_name).strip()) if stl_name is not None and str(stl_name).strip() else Path(generated_name)
    if name.is_absolute() or name.parent != Path("."):
        raise ValueError("--stl_name must be a file name without a directory")
    if not name.suffix:
        name = name.with_suffix(".stl")
    elif name.suffix.lower() != ".stl":
        raise ValueError(f"--stl_name must use the .stl extension: {name}")
    directory = Path(str(stl_path).strip()) if stl_path is not None and str(stl_path).strip() else DEFAULT_OUTPUT_DIR
    return str(directory / name)
