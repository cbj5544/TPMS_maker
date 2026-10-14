"""Validated project settings, legacy migration and project serialization."""
from dataclasses import asdict, dataclass, fields, replace
import json
import math
import os
from pathlib import Path
import tempfile
from .formula import DEFAULT_EXPRESSION, parse_expression
from variable_names import internal_inputs, public_inputs

SHAPES = {"g": "Gyroid", "d": "Diamond", "p": "Primitive", "i": "IWP", "n": "Neovius", "custom": "Custom"}
MAX_VOXELS = 24_000_000


@dataclass(frozen=True)
class Design:
    tpms: str = "g"
    kind: str = "sheet"
    cell: float = 5.0
    nx: int = 2
    ny: int = 2
    nz: int = 2
    rd: float = 0.4
    res: int = 32
    plate_top: float = 0.0
    plate_bottom: float = 0.0
    plate_top_overlap: float = 0.0
    plate_bottom_overlap: float = 0.0
    margin: float = 0.0
    smooth: int = 0
    faces: int = 0
    side: str = "pos"
    match_periodic_boundaries: bool = False
    custom_expression: str = DEFAULT_EXPRESSION

    def validate(self):
        if type(self.match_periodic_boundaries) is not bool:
            raise ValueError('Match Periodic Boundaries must be on or off.')
        if self.tpms not in SHAPES or self.kind not in ("sheet", "strut") or self.side not in ("neg", "pos"):
            raise ValueError("Invalid surface type, structure or region.")
        for name in ("nx", "ny", "nz", "res", "smooth", "faces"):
            value = getattr(self, name)
            if type(value) is not int:
                raise ValueError(f"{name}: Enter an integer.")
        for name in ("cell", "rd", "plate_top", "plate_bottom", "plate_top_overlap", "plate_bottom_overlap", "margin"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{name}: Enter a finite number.")
        if not 0.1 <= self.cell <= 1000 or not 0.01 <= self.rd <= 0.99:
            raise ValueError("Cell size must be 0.1–1000 mm and density must be 1–99%.")
        if not all(1 <= n <= 12 for n in (self.nx, self.ny, self.nz)) or not 16 <= self.res <= 192:
            raise ValueError("Cell counts must be 1–12 and resolution must be 16–192.")
        if not 0 <= self.smooth <= 5 or not (self.faces == 0 or 5000 <= self.faces <= 2_000_000):
            raise ValueError("Smoothing must be 0–5. Target triangles must be 0 or 5,000–2,000,000.")
        for name in ("plate_top", "plate_bottom", "plate_top_overlap", "plate_bottom_overlap", "margin"):
            if not 0 <= getattr(self, name) <= 100:
                raise ValueError(f"{name}: Use 0–100 mm.")
        for end in ("top", "bottom"):
            overlap = getattr(self, f"plate_{end}_overlap")
            if overlap > self.cell * self.nz:
                raise ValueError("Plate overlap must not exceed the core height.")
            if overlap and not getattr(self, f"plate_{end}"):
                raise ValueError("Set the plate thickness before adding overlap.")
        if not isinstance(self.custom_expression, str) or len(self.custom_expression) > 1024:
            raise ValueError("Custom expression must be text, at most 1,024 characters.")
        if self.tpms == "custom":
            parse_expression(self.custom_expression)
        return self

    @property
    def voxels(self):
        margin = 2 * math.ceil(self.margin * self.res / self.cell)
        plates = sum(math.ceil(t * self.res / self.cell) + 2 for t in (self.plate_top, self.plate_bottom) if t)
        return (self.nx * self.res + margin + 6) * (self.ny * self.res + margin + 6) * (self.nz * self.res + margin + plates + 6)

    def for_job(self, preview):
        self.validate()
        design = replace(self, res=min(self.res, 32), faces=0, smooth=0) if preview else self
        if preview:
            while design.voxels > 1_500_000 and design.res > 16:
                design = replace(design, res=design.res - 1)
        limit = 3_000_000 if preview else MAX_VOXELS
        if design.voxels > limit:
            raise ValueError(f"Grid too large ({design.voxels:,} samples / limit {limit:,}). Reduce cell counts, resolution, margin or plate thickness.")
        return design

    def engine_args(self, path):
        values = asdict(self)
        values.pop("kind")
        values.pop("custom_expression")
        if self.kind == "sheet":
            values.pop("side")
        args = [arg for key, value in values.items() for arg in (f"--{key}", str(value))]
        return args + ["--out", str(path)]

    @classmethod
    def from_dict(cls, values):
        if not isinstance(values, dict):
            raise ValueError("Design settings must be a JSON object.")
        values = internal_inputs(values, project=True)
        if values.get("kind") == "solid":
            values["kind"] = "strut"  # Read projects saved before the terminology update.
        unknown = set(values) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"Unsupported settings: {', '.join(sorted(unknown))}")
        return cls(**values).validate()


def atomic_json(path, data):
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix=".tpms-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def save_project(path, design):
    design.validate()
    atomic_json(path, {"format": "tpms-studio", "version": 1, "design": public_inputs(asdict(design))})


def load_project(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != "tpms-studio" or data.get("version") != 1:
        raise ValueError("Unsupported TPMS project format.")
    return Design.from_dict(data["design"])
