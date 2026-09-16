# TPMS Maker

`variable.xlsx`의 각 행을 읽어 Sheet 또는 Solid TPMS STL을 생성하는 도구입니다.
생성 결과와 형상 지표는 `Sheet result.xlsx` 또는 `Solid result.xlsx`에 누적됩니다.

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
