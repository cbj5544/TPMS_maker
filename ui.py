"""Tkinter UI for choosing TPMS input and result columns."""

from __future__ import annotations

import json
import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from openpyxl import load_workbook

from batch import INPUT_COLUMNS, SUPPORTED_ARGS
from output_columns import (
    ALL_RESULT_COLUMNS,
    OUTPUT_CONFIG_PATH,
    SHEET_RESULT_COLUMNS,
    SOLID_RESULT_COLUMNS,
    selected_result_columns,
)
from tpms_defaults import display_default

BASE = Path(__file__).resolve().parent
VARIABLE_PATH = BASE / "variable.xlsx"

INPUT_DESCRIPTIONS = {
    "tpms": "TPMS 형상 종류", "cell": "단위 셀 크기 (mm)",
    "nx": "X 방향 셀 개수", "ny": "Y 방향 셀 개수", "nz": "Z 방향 셀 개수",
    "res": "셀 모서리당 샘플 해상도", "rd": "목표 상대밀도",
    "level": "암시적 곡면 레벨", "pad": "메시 경계 패딩",
    "smooth": "라플라시안 스무딩 반복 횟수", "faces": "목표 면 개수",
    "stl_save": "STL 저장 여부 (on/off)", "stl_name": "출력 STL 파일명",
    "stl_path": "STL 저장 폴더",
    "result_out": "통합 결과 Excel 파일 경로",
    "margin": "형상 외곽 여유 (mm)",
    "plate_top": "상단 보강판 두께", "plate_top_overlap": "상단 보강판 겹침 깊이",
    "plate_bottom": "하단 보강판 두께", "plate_bottom_overlap": "하단 보강판 겹침 깊이",
    "mc_sigma": "메시 전 가우시안 스무딩", "no_strict": "비수밀 메시도 저장",
    "keep_largest": "큰 연결 성분만 유지", "side": "Solid 영역 방향 (pos/neg)",
    "type": "실행 종류 (sheet/solid/both)",
}

OUTPUT_DESCRIPTIONS = {
    "type": "결과 종류 (sheet/solid)", "tpms": "TPMS 형상 종류",
    "cell_mm": "단위 셀 크기", "nx": "X 셀 개수",
    "ny": "Y 셀 개수", "nz": "Z 셀 개수", "res": "해상도",
    "target_rd": "목표 상대밀도", "achieved_rd": "계산된 상대밀도",
    "sheet_thickness_mm": "Sheet 두께", "side": "Solid 영역 방향",
    "level": "적용 레벨", "margin_mm": "외곽 여유",
    "plate_top_mm": "상단 보강판 두께", "plate_top_overlap_mm": "상단 겹침 깊이",
    "plate_bottom_mm": "하단 보강판 두께", "plate_bottom_overlap_mm": "하단 겹침 깊이",
    "faces_target": "목표 면 개수", "smooth_iters": "스무딩 반복 횟수",
    "output_stl": "생성된 STL 경로", "tpms_area": "TPMS 표면적",
    "tpms_volume": "TPMS 체적", "original_volume": "기준 체적",
    "specific_surface_area": "비표면적", "mesh_volume_ratio": "메시 체적비",
    "rd_abs_error": "상대밀도 절대오차", "watertight": "수밀 여부",
    "is_volume": "유효 체적 여부",
}
RESULT_DESCRIPTIONS = {**INPUT_DESCRIPTIONS, **OUTPUT_DESCRIPTIONS}


def input_scope(column: str) -> str:
    in_sheet = column in SUPPORTED_ARGS["sheet.py"] or column == "type"
    in_solid = column in SUPPORTED_ARGS["solid.py"] or column == "type"
    if in_sheet and in_solid:
        return "공통"
    return "Sheet" if in_sheet else "Solid"


def output_scope(column: str) -> str:
    in_sheet = column in SHEET_RESULT_COLUMNS
    in_solid = column in SOLID_RESULT_COLUMNS
    if in_sheet and in_solid:
        return "공통"
    return "Sheet" if in_sheet else "Solid"


def current_input_headers(path: Path = VARIABLE_PATH) -> list[str]:
    if not path.exists():
        return []
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        values = next(workbook.active.iter_rows(min_row=1, max_row=1, values_only=True), ())
        return [str(value).strip() for value in values if value is not None and str(value).strip() in INPUT_COLUMNS]
    finally:
        workbook.close()


def write_variable_headers(columns: list[str], path: Path = VARIABLE_PATH) -> None:
    workbook = load_workbook(path)
    worksheet = workbook.active
    worksheet.delete_rows(1, max(worksheet.max_row, 1))
    worksheet.append(columns)
    temp_path = path.with_name(f".{path.stem}.{os.getpid()}.tmp.xlsx")
    try:
        workbook.save(temp_path)
        os.replace(temp_path, path)
    finally:
        workbook.close()
        if temp_path.exists():
            temp_path.unlink()


def save_output_columns(columns: list[str], path: Path = OUTPUT_CONFIG_PATH) -> None:
    temp_path = path.with_name(f".{path.stem}.{os.getpid()}.tmp.json")
    try:
        temp_path.write_text(
            json.dumps({"columns": columns}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


class SelectorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("TPMS 변수 선택")
        root.geometry("1000x720")
        root.minsize(820, 560)

        input_selected = current_input_headers()
        if not input_selected:
            input_selected = list(INPUT_COLUMNS)
        output_selected = selected_result_columns(ALL_RESULT_COLUMNS)

        self.input_order = list(dict.fromkeys(input_selected))
        self.output_order = list(dict.fromkeys(output_selected))
        self.input_vars = {c: tk.BooleanVar(value=c in self.input_order) for c in INPUT_COLUMNS}
        self.output_vars = {c: tk.BooleanVar(value=c in self.output_order) for c in ALL_RESULT_COLUMNS}

        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=10, pady=(10, 4))
        self.input_list = self._build_tab(
            notebook, "입력 변수", INPUT_COLUMNS, self.input_vars, self.input_order,
            INPUT_DESCRIPTIONS, input_scope, display_default, self._input_changed,
        )
        self.output_list = self._build_tab(
            notebook, "출력 변수", ALL_RESULT_COLUMNS, self.output_vars, self.output_order,
            RESULT_DESCRIPTIONS, output_scope, lambda _column: "계산값", self._output_changed,
        )

        actions = ttk.Frame(root)
        actions.pack(fill="x", padx=10, pady=(4, 10))
        ttk.Label(actions, text="적용 시 variable.xlsx의 기존 입력 데이터가 삭제됩니다.").pack(side="left")
        ttk.Button(actions, text="취소", command=root.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(actions, text="확인 / 적용", command=self.apply).pack(side="right")
        self._refresh_lists()

    def _build_tab(self, notebook, title, columns, variables, order, descriptions, scope_fn, default_fn, callback):
        tab = ttk.Frame(notebook)
        notebook.add(tab, text=title)
        controls = ttk.Frame(tab)
        controls.pack(fill="x", padx=8, pady=8)
        ttk.Button(controls, text="전체 선택", command=lambda: self._set_all(columns, variables, order, True)).pack(side="left")
        ttk.Button(controls, text="전체 해제", command=lambda: self._set_all(columns, variables, order, False)).pack(side="left", padx=6)

        body = ttk.Panedwindow(tab, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        left = ttk.Frame(body)
        right = ttk.LabelFrame(body, text="현재 선택 (적용 순서)")
        body.add(left, weight=5)
        body.add(right, weight=2)

        canvas = tk.Canvas(left, highlightthickness=0)
        scrollbar = ttk.Scrollbar(left, orient="vertical", command=canvas.yview)
        rows = ttk.Frame(canvas)
        rows.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        window = canvas.create_window((0, 0), window=rows, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        def scroll_wheel(event):
            units = -int(event.delta / 120) if event.delta else 0
            if units == 0 and event.delta:
                units = -1 if event.delta > 0 else 1
            canvas.yview_scroll(units, "units")
            return "break"

        def scroll_button(event):
            canvas.yview_scroll(-1 if event.num == 4 else 1, "units")
            return "break"

        def bind_scroll(widget):
            widget.bind("<MouseWheel>", scroll_wheel, add="+")
            widget.bind("<Button-4>", scroll_button, add="+")
            widget.bind("<Button-5>", scroll_button, add="+")

        bind_scroll(canvas)
        bind_scroll(rows)
        headers = (
            ttk.Label(rows, text="변수", width=20),
            ttk.Label(rows, text="구분", width=8),
            ttk.Label(rows, text="설명", width=30),
            ttk.Label(rows, text="기본값", width=20),
        )
        for column_index, label in enumerate(headers):
            label.grid(row=0, column=column_index, sticky="w", padx=4, pady=4)
            bind_scroll(label)
        rows.columnconfigure(3, weight=1)
        for index, column in enumerate(columns, 1):
            check = ttk.Checkbutton(
                rows, text=column, variable=variables[column],
                command=lambda c=column: callback(c),
            )
            scope = ttk.Label(rows, text=scope_fn(column))
            description = ttk.Label(rows, text=descriptions[column])
            default = ttk.Label(rows, text=default_fn(column))
            check.grid(row=index, column=0, sticky="w", padx=4, pady=2)
            scope.grid(row=index, column=1, sticky="w", padx=4)
            description.grid(row=index, column=2, sticky="w", padx=4)
            default.grid(row=index, column=3, sticky="w", padx=4)
            for widget in (check, scope, description, default):
                bind_scroll(widget)

        selected_list = tk.Listbox(right, activestyle="none", exportselection=False)
        selected_list.pack(fill="both", expand=True, padx=6, pady=6)
        return selected_list

    def _set_all(self, columns, variables, order, selected):
        for column in columns:
            variables[column].set(selected)
        order[:] = list(columns) if selected else []
        self._refresh_lists()

    def _input_changed(self, column):
        self._update_order(column, self.input_vars, self.input_order)

    def _output_changed(self, column):
        self._update_order(column, self.output_vars, self.output_order)

    def _update_order(self, column, variables, order):
        if variables[column].get():
            if column not in order:
                order.append(column)
        elif column in order:
            order.remove(column)
        self._refresh_lists()

    def _refresh_lists(self):
        for widget, values in ((self.input_list, self.input_order), (self.output_list, self.output_order)):
            widget.delete(0, tk.END)
            for index, value in enumerate(values, 1):
                widget.insert(tk.END, f"{index}. {value}")

    def apply(self):
        if not self.input_order:
            messagebox.showerror("입력 오류", "입력 변수를 최소 1개 선택하세요.")
            return
        if not self.output_order:
            messagebox.showerror("출력 오류", "출력 변수를 최소 1개 선택하세요.")
            return
        if not messagebox.askyesno("적용 확인", "기존 variable.xlsx 입력 데이터를 지우고 선택한 헤더로 시작할까요?"):
            return
        try:
            write_variable_headers(self.input_order)
            save_output_columns(self.output_order)
        except Exception as error:
            messagebox.showerror("저장 실패", str(error))
            return
        messagebox.showinfo("저장 완료", "입력 헤더와 출력 컬럼 설정을 저장했습니다.")


def main() -> None:
    root = tk.Tk()
    SelectorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
