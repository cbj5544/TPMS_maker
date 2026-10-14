# TPMS Maker

## Desktop Studio

Run `TPMS_Studio.bat`. The workspace starts empty; no calculation runs automatically.
On a new PC, install Python 3.12 and run `setup_studio.bat` first.

1. Choose a **Surface Type** and **Sheet** or **Strut** under **Design Settings**.
2. Set cell size, cell counts, density and resolution.
3. Click **Render** to inspect the shape, then **Generate Final** for export quality.
4. Click **Export STL** or **Export Excel** to save the validated result.

The numbered badges separate **01 Design Settings**, **02 3D Workspace** and **03 Results**.
All Studio labels, messages, exported worksheet names and structure values use English.
Older project files with `kind: solid` are loaded as `strut`; the existing calculation engine and legacy batch CLI remain compatible.

### Controls

- Wheel over a form field: scroll the form without changing its value, even when focused.
- **XY / XZ / YZ** beside the workspace title select orthographic plane views and reset zoom/pan. Drag to resume free rotation; **Reset View** restores the default 3D angle.
- Drag in the 3D workspace: rotate (reversed orbit direction). Wheel: zoom. Shift + drag: pan.
- **Save Image**, beside **Reset View**, saves the current workspace camera, mesh edges and Z section as PNG. Enable **Transparent Background** for an alpha background. Preview and final meshes can both be saved as images.
- **Mesh Edges** and **Z Section** affect only the display, not the exported geometry.
- **Show Advanced** exposes plates, overlap, margin, smoothing, target triangles and Strut region.
- **Save Settings** / **Open Settings** use `.tpms.json`. Projects store settings, including the Custom formula, but not the mesh.
- Changing settings disables export until the matching final mesh has been generated again.
- **Cancel Job** stops the separate worker process. Progress shows elapsed time and stage, not an estimated percentage.

### Custom implicit surfaces

Select **Custom** and enter an expression for `F(x, y, z) = 0`:

```text
sin(x)*cos(y) + sin(y)*cos(z) + sin(z)*cos(x)
```

Coordinates are radians: each cell spans `2*pi` on every axis. Cell Size scales the physical dimensions in millimetres.
Supported: `x`, `y`, `z`, `pi`, `e`, `+ - * / **`, `^` as a power alias, parentheses, and the single-argument functions `sin cos tan sqrt abs exp log`.
An optional trailing `= 0` is accepted. Use explicit multiplication (`2*cos(x)`), not `2cos(x)`.
Expressions are limited to 1,024 characters and numeric powers from -16 to 16.

**Validate Formula** checks syntax and a small sample of the selected core domain. It reports undefined values, constant fields and absence of a sampled zero crossing.
Generation repeats numeric checks on the actual mesh grid and performs the normal mesh validation. A sample check is not a guarantee of successful meshing at every resolution.
A mismatch between sampled opposite unit-cell faces produces a periodicity warning. Custom expressions are not certified minimal surfaces.
Only restricted mathematical AST nodes are interpreted; Python code, attribute access and imports are not supported.

### Results and performance

Density refers to core voxels. Mesh volume and area include plates and margins.
The engines sample a fixed extra **3h per face**, where h = cell size / resolution. This internal overscan is separate from the user Margin and is never adjusted during a job. They extract the oversized TPMS, clip triangles at the six exact physical planes, then triangulate all planar caps. Plates are extended for this calculation and cropped to their requested final thickness. Final size is cell size × cell counts, plus user margins and plates. The viewer shows actual STL bounds to three decimal places; Excel includes `mesh_size_x_mm`, `mesh_size_y_mm` and `mesh_size_z_mm`.
For axes spanning an integer number of cells, opposite caps use copied coordinates and triangle connectivity, including shared edges and corners. Periodic gradients and filtering prevent independent boundary artefacts. A Custom field is treated as periodic only when its actual sampled grid repeats; mismatched Custom contours are not forced into a different shape. Z periodicity is not certified when end plates are present. Arbitrary user margins can change the periodic span. The Results panel reports verified STL cap axes; these are surface checks, not a COMSOL volume-mesh guarantee.
Laplacian smoothing pins cut-boundary vertices. Triangle reduction is skipped, with a message, because unconstrained decimation would change cut edges and periodic caps. STL export rechecks periodic node/triangle correspondence after float32 serialization before publishing the file.
For Gyroid at 2.5 mm / 2×2×4 / density 20% / resolution 32, both Sheet and Strut STL bounds were verified as 5.000×5.000×10.000 mm. This boundary check does not imply 0.001 mm accuracy for the interior curved surface; that still depends on resolution and smoothing. Custom surfaces that do not reach every face can legitimately have smaller mesh bounds.
Render uses at most 32 samples per cell and omits smoothing and triangle reduction.
Render performs basic topology/volume checks and skips exact self-intersection checks; the result explicitly shows that intersections have not been checked and cannot be exported.
Generate Final retains strict exact validation on the serialized STL before publishing it. Intermediate topology checks skip expensive self-intersection scans; each candidate reaching export is checked once, and a local repair candidate receives its own full check (an explicit CLI raw-debug check also adds a scan). A rejected final STL triggers the existing smoothing/epsilon regeneration sequence, up to three candidates. Each candidate repeats physical clipping and any requested periodic matching; serialized periodic correspondence must still pass. A first-attempt success without repair adds no extra intersection scan. The worker reuses the accepted validation result. Stage durations and rejected attempts are written in the job log.
Thin sheets insert additional samples into the signed distance field before shell extraction (up to 4× per axis, within a 24-million-sample budget). This preserves sheets crossing between original grid nodes; physical bounds and the core density solve stay the same.
Sheet field smoothing is limited to a quarter of the solved thickness to avoid erasing thin sheets at low density. If the grid still cannot resolve the sheet, increase resolution or density.
Retries can change the interior surface and mesh volume, and do not guarantee success for thin or under-resolved structures. All failed strict candidates are discarded without replacing an existing output file. The CLI's explicit `--no-strict` option may publish the last topologically invalid/self-intersecting candidate for debugging, but never bypasses a serialized periodic mismatch. Render remains a basic-check preview and cannot be exported through Studio. The final success log is emitted only after final validation.
The final fixed-3h Gyroid Strut / 2.5 mm / 2×2×4 / density 20% / resolution 32 trial completed in 68.953 seconds, including 62.957 seconds for the final exact check. Render took 6.656 seconds. All three cap pairs had identical triangle connectivity and zero node mismatch after STL serialization. Timing is machine- and geometry-dependent.
Exact validation enumerates intersection pairs once for each candidate. Reported pairs are checked with exact binary-coordinate separating planes and projection axes, plus planar-cap contact tests. Only strict separation can discard a false positive; contact and actual crossings remain invalid. The Gyroid Strut / 2.5 mm / 2×2×4 / density 25% / resolution 32 case previously reported 15 pairs; all 15 have strict exact separation.

Final validation (both saved STL and calculations without STL output) now attempts one bounded automatic repair when a single otherwise valid component has remaining intersections. It collapses at most 32 tiny interior edges near those intersections, each no longer than 0.001 times the median edge length, while preserving the manifold link condition and local face orientation. Physical boundary vertices are pinned. Candidates are checked at binary STL precision and must preserve bounds, component count and enabled periodic cap correspondence, with relative volume change at most 0.000001 and relative area change at most 0.0001. A candidate is accepted only after full intersection/topology validation; otherwise the original failure is retained and strict export is blocked. Repair attempts and measured geometry changes appear in the Activity Log. This is local cleanup, not a general repair of overlapping solids or large folds. No overscan adjustment is performed on failure.
The default resolution is 32. High resolution can take minutes for exact self-intersection checks.
A 2×2×2 / resolution 64 trial was cancelled after more than three minutes; completion at that setting has not been verified.
Grid limits are 24 million samples for final generation and 3 million for preview.
Open3D validates watertightness, volume, self-intersections and other mesh properties before export.

The GPU viewer uses Qt OpenGL with a persistent vertex buffer and a depth buffer.
Camera, section and edge-display changes only update shader uniforms. They do not recalculate or alter the mesh.
OpenGL 2.1+ is required. RTX 5060 Laptop GPU testing with 48,224 triangles measured about 1.5 ms median frame time; generation/validation time is separate.

Results are held in a temporary directory until exit. Export needed files before closing.
Studio supports multiple-design inputs and records selected results in `variable.xlsx`.
The legacy batch CLI remains available through `run_batch.bat`.

### Development

Run `.venv/Scripts/python.exe desktop.py`.
Test with `.venv/Scripts/python.exe -m unittest discover -s tests -v`.

- `studio/model.py`: settings and compatibility migration
- `studio/formula.py`: restricted formula interpreter and preflight checks
- `studio/controls.py`: form controls that forward wheel gestures to the form
- `studio/worker.py`, `studio/jobs.py`: generation adapter and process lifecycle
- `studio/window.py`, `studio/gpu_viewer.py`: desktop UI and GPU rendering
- `domain_geometry.py`: fixed overscan, periodic field handling, plane clipping/capping and periodic STL checks

The engine API remains `main(argv=None, result_callback=None)` for CLI compatibility.
References: [Qt QProcess](https://doc.qt.io/qtforpython-6/PySide6/QtCore/QProcess.html), [QOpenGLWidget](https://doc.qt.io/qt-6/qopenglwidget.html).

## Variable names and units

New Studio project settings and Excel columns use the same public names.
Existing project keys, workbook headers and CLI arguments remain readable.
Existing input columns are preserved; newly added columns use the public names.
No existing workbook is rewritten merely by opening Studio. Obsolete storage
columns are removed when Studio appends inputs or records results. The STL
save folder and filename are controlled by the export settings in Studio;
they are not design variables or result columns. `result_output_stl` is no
longer recorded. The legacy CLI still accepts explicit output arguments.

| Input name | Meaning / unit |
|---|---|
| `surface_type` | Surface code: `g`, `d`, `p`, `i`, `n`, `custom` |
| `structure_type` | `sheet`, `strut`; batch also accepts `both` |
| `cell_size_mm` | Unit cell size, mm |
| `cell_count_x`, `cell_count_y`, `cell_count_z` | Cell counts |
| `target_relative_density` | Core voxel relative density, fraction 0–1 |
| `resolution_per_cell` | Samples per cell edge |
| `top_plate_thickness_mm`, `bottom_plate_thickness_mm` | Plate thickness, mm |
| `top_plate_overlap_mm`, `bottom_plate_overlap_mm` | Plate overlap, mm |
| `margin_mm` | User margin, mm |
| `smoothing_iterations` | Smoothing iteration count |
| `target_triangle_count` | Requested triangle target; currently skipped to preserve boundaries |
| `strut_region` | `neg` / `pos` |

Results use `achieved_relative_density`, `triangle_count`, `mesh_area_mm2`,
`mesh_volume_mm3`, `core_envelope_volume_mm3`, and `specific_surface_area_per_mm`.
Specific surface area is mesh area / core envelope volume. Mesh area and volume
include plates and margins. `mesh_volume_ratio` is mesh volume / core envelope
volume, stored as a fraction and displayed as a percentage.
`relative_density_error_pp` is the absolute density difference × 100, in
percentage points. A target of 20% and achieved density of 21% gives 1 pp.
Single and multiple exports use identical units. Relative density cells are
stored as fractions with Excel percentage formatting in Studio exports.
Multiple results are prefixed with `result_`; when generating both structures,
use `result_sheet_` and `result_strut_`. Previous geometry result columns remain intact;
obsolete path and filename columns are removed on the next Studio write.
Legacy CLI result exports convert old result column names and density error
units when appending; conflicting aliases stop the write to preserve the file.

## 기존 Excel 일괄 생성 (호환용 변수명)

`variable.xlsx`의 각 행을 읽어 Sheet 또는 Solid TPMS STL을 생성하는 도구입니다.
Studio의 다중 생성 결과와 형상 지표는 `variable.xlsx`의 해당 입력 행에 기록됩니다.
단일 생성 결과는 **Export Excel**에서 선택한 파일로 저장됩니다.
`Sheet result.xlsx`와 `Solid result.xlsx`는 사용하지 않습니다.
호환용 CLI를 직접 실행하면 기본적으로 `out/result.xlsx`에 결과를 저장합니다.

## 개발환경 구축

Python 3.11 이상을 설치한 뒤 프로젝트 폴더에서 환경과 의존성을 준비합니다.

```bat
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

`run_batch.bat`은 프로젝트의 `.venv`를 우선 사용합니다. `.venv`가 없으면 이름이 `tpms`인 Conda 환경을 사용합니다. Conda를 사용하려면 다음처럼 준비합니다.

```bat
conda create -n tpms python=3.11
conda activate tpms
python -m pip install -r requirements.txt
```

Open3D는 삼각형 수 감면과 추가 mesh cleanup에만 쓰이는 선택 의존성입니다. 필요하면 별도로 `python -m pip install open3d`를 실행합니다.

## 빠른 실행

1. `variable.xlsx`에 생성 조건을 입력합니다.
2. 먼저 명령 프롬프트에서 실행 계획을 확인합니다.

   ```bat
   run_batch.bat --dry-run
   ```

3. 문제가 없으면 `run_batch.bat`을 더블클릭하거나 아래처럼 실행합니다.

   ```bat
   run_batch.bat
   ```

이미 생성된 STL을 건너뛰고 재시작하려면:

```bat
run_batch.bat --skip-existing
```

특정 데이터 행만 실행하려면 다음과 같이 0부터 시작하는 행 인덱스를 사용합니다.

```bat
run_batch.bat --rows 0,2,5
run_batch.bat --rows 3-8
```

## `variable.xlsx` 주요 열

| 열 | 의미 |
|---|---|
| `type` | `sheet`, `solid`, `both`; 빈 셀은 `both` |
| `tpms` | `g`, `p`, `d`, `i`, `n` |
| `cell` | 단위 셀 크기(mm) |
| `rd` | 목표 상대밀도, 0과 1 사이 |
| `nx`, `ny`, `nz` | 각 방향 셀 개수 |
| `res` | 셀 한 변당 샘플 수 |
| `out` | 단일 유형 출력 파일명 |
| `sheet_out`, `solid_out` | `both`일 때 유형별 출력명을 직접 지정할 경우 사용 |
| `plate_top`, `plate_bottom` | 상·하부 플레이트 두께(mm) |
| `plate_top_overlap`, `plate_bottom_overlap` | TPMS 안쪽으로 겹치는 깊이(mm) |
| `faces` | 목표 삼각형 수; `0`이면 감면 안 함 |
| `keep_largest` | `1`이면 가장 큰 연결 성분만 유지 |

`type=both`인데 `out`만 입력하면 덮어쓰기를 막기 위해 자동으로
`*_sheet.stl`과 `*_solid.stl`을 만듭니다. `side`는 Solid에만 전달됩니다.

## 결과 확인

- `achieved_rd`: 메시 생성 전 코어 복셀 기준으로 맞춘 상대밀도
- `mesh_volume_ratio`: 완성 STL 체적 / 플레이트를 제외한 기준 코어 체적
- `rd_abs_error`: `target_rd`와 `achieved_rd`의 절대 오차
- `watertight`, `is_volume`: COMSOL 가져오기 전에 확인할 핵심 메시 상태

플레이트를 사용하면 `mesh_volume_ratio`에는 플레이트 체적도 포함되므로 목표 RD보다
커질 수 있습니다. Open3D가 없으면 삼각형 감면은 건너뛰지만 STL 생성과 기본 repair는
계속 진행됩니다.

## GitHub에 변경사항 저장

`git_upload.bat`을 더블클릭하면 변경사항 확인, 커밋, `origin/main` 동기화, 업로드를 순서대로 진행합니다. 생성된 STL, 결과 Excel, 환경·cache·build 파일은 `.gitignore`로 제외됩니다.
