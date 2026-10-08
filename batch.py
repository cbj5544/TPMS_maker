"""
TPMS 배치 러너 (개선판)

개선 사항:
- row 실패 시 중단하지 않고 계속 진행, 마지막에 요약 출력 (--stop-on-error로 기존처럼 즉시 중단)
- 출력 STL이 이미 존재하면 건너뛰기 (--skip-existing) → 중단 후 재시작 가능
- 자식 프로세스 출력을 실시간 스트리밍 + 로그 파일(batch_log_*.txt)에 동시 기록
- --timeout: 출력이 없어도 정확히 동작하는 스레드 기반 행별 시간 제한
- type 셀이 비어 있으면 'both'로 처리
- type=both 출력 자동 분리, 스크립트별 인자 필터링
- 엑셀 컬럼명/출력 경로 검증, --dry-run 지원
- row별 소요 시간 기록, --rows로 특정 행만 실행

사용 예:
  python batch.py
  python batch.py --skip-existing
  python batch.py --rows 3-8 --stop-on-error
  python batch.py --timeout 1800
  python batch.py --dry-run
"""

import argparse
import importlib.util
import os
import subprocess
import sys
import threading
import time
import tempfile
from datetime import datetime
from pathlib import Path

import pandas as pd
from tpms_defaults import COMMON_DEFAULTS
from variable_names import input_key

PY = sys.executable
BASE = Path(__file__).resolve().parent

XLSX_PATH = BASE / "variable.xlsx"
SHEET_SCRIPT = BASE / "sheet.py"
SOLID_SCRIPT = BASE / "solid.py"

COMMON_ARG_COLUMNS = (
    "tpms", "cell", "nx", "ny", "nz", "res", "rd", "level", "pad",
    "smooth", "faces", "stl_save", "stl_name", "stl_path", "result_out", "margin", "plate_top", "plate_top_overlap",
    "plate_bottom", "plate_bottom_overlap", "mc_sigma", "no_strict",
    "keep_largest", "custom_expression", "match_periodic_boundaries",
)
COMMON_ARGS = set(COMMON_ARG_COLUMNS) | {"out"}
SOLID_ONLY_COLUMNS = ("side",)
CONTROL_COLUMN_ORDER = ("type",)
INPUT_COLUMNS = COMMON_ARG_COLUMNS + SOLID_ONLY_COLUMNS + CONTROL_COLUMN_ORDER
SUPPORTED_ARGS = {
    "sheet.py": COMMON_ARGS,
    "solid.py": COMMON_ARGS | set(SOLID_ONLY_COLUMNS),
}
CONTROL_COLUMNS = set(CONTROL_COLUMN_ORDER)
KNOWN_COLUMNS = set().union(*SUPPORTED_ARGS.values()) | CONTROL_COLUMNS
FLAG_ARGS = {"no_strict"}


def is_blank(value) -> bool:
    return value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value))


def as_bool(value) -> bool:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off", ""}:
            return False
        raise ValueError(f"Boolean flag value is invalid: {value!r}")
    return bool(value)


def with_role_suffix(value: str, role: str) -> str:
    path = Path(value.strip())
    suffix = path.suffix or ".stl"
    return str(path.with_name(f"{path.stem}_{role}{suffix}"))


def prepare_row_for_script(row: pd.Series, script: Path, run_type: str) -> dict:
    data = row.to_dict()
    base_out = None if is_blank(data.get("out")) else str(data.get("out")).strip()
    if run_type == "both" and base_out:
        role = "sheet" if script == SHEET_SCRIPT else "solid"
        data["out"] = with_role_suffix(base_out, role)
    stl_name = None if is_blank(data.get("stl_name")) else str(data.get("stl_name")).strip()
    if run_type == "both" and stl_name:
        role = "sheet" if script == SHEET_SCRIPT else "solid"
        data["stl_name"] = with_role_suffix(stl_name, role)

    supported = SUPPORTED_ARGS[script.name]
    return {key: value for key, value in data.items() if key in supported}


def planned_output(row: dict) -> str | None:
    stl_save = row.get("stl_save")
    if not is_blank(stl_save) and not as_bool(stl_save):
        return None
    legacy_out = row.get("out")
    if not is_blank(legacy_out):
        return str(legacy_out).strip()
    stl_name = row.get("stl_name")
    if is_blank(stl_name):
        return None
    stl_path = row.get("stl_path")
    directory = Path(COMMON_DEFAULTS["stl_path"] if is_blank(stl_path) else str(stl_path).strip())
    return str(directory / str(stl_name).strip())


def build_cmd(script: Path, row: dict) -> list[str]:
    cmd = [PY, str(script)]
    for key, value in row.items():
        if key == 'custom_expression':
            continue  # Custom formulas run through Studio's existing worker.
        if is_blank(value):
            continue
        if key in FLAG_ARGS:
            if as_bool(value):
                cmd.append(f"--{key}")
            continue
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        cmd += [f"--{key}", str(value)]
    return cmd


def run_script(script: Path, row: dict, log, timeout: float | None) -> None:
    if row.get('tpms') == 'custom':
        from dataclasses import fields
        from studio.model import Design, atomic_json
        supported = {field.name for field in fields(Design)}
        values = {key: value for key, value in row.items() if key in supported and not is_blank(value)}
        values['kind'] = 'sheet' if script == SHEET_SCRIPT else 'strut'
        for key in ('nx', 'ny', 'nz', 'res', 'smooth', 'faces'):
            if key in values:
                if float(values[key]) != int(values[key]):
                    raise ValueError(f'{key}: Enter an integer.')
                values[key] = int(values[key])
        design = Design.from_dict(values)
        with tempfile.TemporaryDirectory(prefix='tpms-custom-batch-') as directory:
            request = Path(directory) / 'request.json'
            atomic_json(request, {'design': {field.name: getattr(design, field.name) for field in fields(Design)}, 'preview': False})
            command = [PY, '-u', str(BASE / 'desktop.py'), '--worker', str(request)]
            _run_script(script, row, log, timeout, command)
            destination = planned_output(row)
            if not destination:
                if not is_blank(row.get('stl_save')) and not as_bool(row['stl_save']):
                    return
                raise ValueError('Custom batch rows require an output STL file name.')
            path = resolved_output(destination)
            path.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            fd, temporary = tempfile.mkstemp(prefix='.tpms-', suffix='.stl', dir=path.parent)
            os.close(fd)
            try:
                shutil.copyfile(Path(directory) / 'model.stl', temporary)
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return
    _run_script(script, row, log, timeout)


def _run_script(script: Path, row: dict, log, timeout: float | None, command=None) -> None:
    cmd = command or build_cmd(script, row)
    line = "RUN: " + subprocess.list2cmdline(cmd)
    print(line)
    log.write(line + "\n")
    log.flush()

    p = subprocess.Popen(
        cmd,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=1,
        cwd=BASE,  # STL/결과 파일이 항상 스크립트 폴더에 생기도록 고정
        env={**os.environ, "PYTHONUTF8": "1"},
    )

    # 출력 스트리밍은 별도 스레드에서: 자식이 출력 없이 연산만 해도
    # 메인 스레드의 wait(timeout)이 정확히 시간 제한을 걸 수 있음
    def _pump():
        assert p.stdout is not None
        for out_line in p.stdout:
            sys.stdout.write(out_line)
            log.write(out_line)
        log.flush()

    t = threading.Thread(target=_pump, daemon=True)
    t.start()

    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        t.join(timeout=5)
        raise RuntimeError(f"{script.name} timed out after {timeout:.0f}s")

    t.join(timeout=5)

    if p.returncode != 0:
        raise RuntimeError(f"{script.name} failed with exit code {p.returncode}")


def parse_rows_arg(spec: str | None, n: int) -> list[int]:
    """--rows '3', '3-8', '0,2,5' 형식 지원. 미지정 시 전체."""
    if not spec:
        return list(range(n))
    idx: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if int(a) > int(b):
                raise ValueError(f"Invalid row range: {part}")
            idx.extend(range(int(a), int(b) + 1))
        else:
            idx.append(int(part))
    invalid = [i for i in idx if not 0 <= i < n]
    if invalid:
        raise ValueError(f"Row index out of range (0..{n - 1}): {invalid}")
    return list(dict.fromkeys(idx))


def scripts_for_type(run_type: str) -> list[Path]:
    if run_type == "sheet":
        return [SHEET_SCRIPT]
    if run_type in ("solid", "strut"):
        return [SOLID_SCRIPT]
    if run_type == "both":
        return [SHEET_SCRIPT, SOLID_SCRIPT]
    raise ValueError(f"structure_type must be 'sheet', 'strut', or 'both', but got '{run_type}'")


def resolved_output(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.suffix:
        path = path.with_suffix(".stl")
    elif path.suffix.lower() != ".stl":
        raise ValueError(f"출력 파일은 .stl이어야 합니다: {path}")
    if not path.is_absolute():
        path = BASE / path
    return path.resolve()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", type=Path, default=XLSX_PATH, help="변수 엑셀 파일 경로")
    ap.add_argument("--skip-existing", action="store_true",
                    help="out 컬럼의 STL이 이미 존재하면 해당 row를 건너뜀 (재시작용)")
    ap.add_argument("--stop-on-error", action="store_true",
                    help="row 실패 시 즉시 중단 (기본: 기록 후 다음 row 계속)")
    ap.add_argument("--rows", type=str, default=None,
                    help="실행할 row 지정: '3', '3-8', '0,2,5' (기본: 전체)")
    ap.add_argument("--timeout", type=float, default=None,
                    help="스크립트 1회당 최대 실행 시간(초). 초과 시 강제 종료 후 실패 처리")
    ap.add_argument("--dry-run", action="store_true",
                    help="실행하지 않고 각 row에서 사용할 명령과 출력 파일만 검증")
    ap.add_argument('--studio-defaults', action='store_true',
                    help='Use Studio defaults for blank input cells')
    args = ap.parse_args()

    if not args.xlsx.exists():
        raise FileNotFoundError(f"변수 파일을 찾을 수 없습니다: {args.xlsx}")
    if args.timeout is not None and args.timeout <= 0:
        raise ValueError("--timeout must be > 0")

    df = pd.read_excel(args.xlsx)
    df.columns = [input_key(str(column).strip()) for column in df.columns]
    df = df.loc[:, [not column.startswith('result_') or column in KNOWN_COLUMNS for column in df.columns]]
    if df.columns.duplicated().any():
        duplicates = df.columns[df.columns.duplicated()].tolist()
        raise ValueError(f"중복된 Excel 컬럼명이 있습니다: {duplicates}")

    unknown_columns = sorted(set(df.columns) - KNOWN_COLUMNS)
    if unknown_columns:
        raise ValueError(f"지원하지 않는 Excel 컬럼입니다: {unknown_columns}")

    if args.studio_defaults:
        from studio.batch_settings import studio_defaults
        for key, default in studio_defaults().items():
            if key not in KNOWN_COLUMNS:
                continue
            if key not in df:
                df[key] = default
            else:
                df[key] = df[key].map(lambda value, fallback=default: fallback if is_blank(value) else value)

    targets = parse_rows_arg(args.rows, len(df))

    # 실행 계획을 먼저 만들고 실제 최종 경로 기준(Windows 대소문자 무시)으로
    # 중복 출력을 검증한다. type=both이면 out에서 *_sheet/*_solid를 파생한다.
    plans: dict[int, tuple[str, list[tuple[Path, dict]]]] = {}
    output_owners: dict[str, tuple[int, str]] = {}
    for i in targets:
        row = df.iloc[i]
        raw_type = row.get("type")
        run_type = "both" if is_blank(raw_type) else str(raw_type).strip().lower()
        scripts = scripts_for_type(run_type)
        script_plans: list[tuple[Path, dict]] = []

        for script in scripts:
            prepared = prepare_row_for_script(row, script, run_type)
            out_value = planned_output(prepared)
            if not is_blank(out_value):
                out_path = resolved_output(str(out_value))
                key = os.path.normcase(str(out_path))
                if key in output_owners:
                    owner_row, owner_script = output_owners[key]
                    raise ValueError(
                        f"출력 파일이 중복됩니다: ROW {owner_row} {owner_script}와 "
                        f"ROW {i} {script.name} -> {out_path}"
                    )
                output_owners[key] = (i, script.name)
            script_plans.append((script, prepared))
        plans[i] = (run_type, script_plans)

    log_path = BASE / f"batch_log_{datetime.now():%Y%m%d_%H%M%S}.txt"
    failures: list[tuple[int, str, str, str]] = []
    skipped_rows: list[int] = []
    partial_skips = 0

    with open(log_path, "w", encoding="utf-8") as log:
        if importlib.util.find_spec("open3d") is None:
            warning = (
                "[Warning] open3d가 없어 목표 face 수로 감면하지 않습니다. "
                "큰 모델은 STL 파일이 커질 수 있습니다."
            )
            print(warning)
            log.write(warning + "\n")

        for i in targets:
            header = f"\n===== ROW {i} ====="
            print(header)
            log.write(header + "\n")

            _, script_plans = plans[i]
            t0 = time.monotonic()
            row_errors: list[str] = []
            skipped_scripts = 0

            for script, prepared in script_plans:
                out_value = planned_output(prepared)
                out_path = None if is_blank(out_value) else resolved_output(str(out_value))

                if args.skip_existing and out_path is not None and out_path.exists():
                    msg = f"[SKIP] {script.name}: {out_path.name} 이미 존재"
                    print(msg)
                    log.write(msg + "\n")
                    skipped_scripts += 1
                    continue

                if args.dry_run:
                    cmd = subprocess.list2cmdline(build_cmd(script, prepared))
                    msg = f"[DRY-RUN] {cmd}"
                    print(msg)
                    log.write(msg + "\n")
                    continue

                try:
                    run_script(script, prepared, log, args.timeout)
                except Exception as e:
                    out_label = str(out_path) if out_path is not None else "(auto)"
                    msg = f"{script.name}: {e}"
                    row_errors.append(msg)
                    failures.append((i, script.name, out_label, str(e)))
                    print("[FAIL]", msg)
                    log.write(f"[FAIL] {msg}\n")
                    if args.stop_on_error:
                        raise

            elapsed = time.monotonic() - t0
            if skipped_scripts == len(script_plans):
                skipped_rows.append(i)
                msg = f"[SKIP] ROW {i} 전체 건너뜀 ({elapsed:.1f}s)"
            elif row_errors:
                msg = f"[FAIL] ROW {i} ({elapsed:.1f}s): {'; '.join(row_errors)}"
            else:
                if skipped_scripts:
                    partial_skips += skipped_scripts
                label = "검증 완료" if args.dry_run else "완료"
                msg = f"[OK] ROW {i} {label} ({elapsed:.1f}s)"

            print(msg)
            log.write(msg + "\n")

        # ----- 요약 -----
        failed_rows = {item[0] for item in failures}
        ok_rows = len(targets) - len(failed_rows) - len(skipped_rows)
        summary = ["", "===== SUMMARY ====="]
        summary.append(
            f"rows: {len(targets)}, ok: {ok_rows}, skipped: {len(skipped_rows)}, "
            f"failed: {len(failed_rows)}, partially_skipped_scripts: {partial_skips}"
        )
        for i, script_name, out, err in failures:
            summary.append(f"  ROW {i} {script_name} ({out}): {err}")
        summary_text = "\n".join(summary)
        print(summary_text)
        log.write(summary_text + "\n")

    print(f"\n로그 저장: {log_path}")
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
