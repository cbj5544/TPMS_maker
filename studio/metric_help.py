"""Korean metric descriptions shared by Single and Multiple results."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLineEdit, QTextBrowser, QDialogButtonBox
from morphology import METRIC_FIELDS
from html import escape

METRIC_HELP = {
    'total_surface_area_mm2': '전체 표면적: 최종 모델의 모든 고체 표면 면적입니다. 절단면·마진·플레이트를 포함하며 기존 Surface Area와 같습니다. 바깥쪽 + 안쪽 = 전체입니다.',
    'outer_surface_area_mm2': '바깥쪽 표면적: 시편을 둘러싸는 직육면체의 6개 경계면에 놓인 고체 면적입니다. 절단면과 플레이트 외곽면을 포함합니다. 외부에서 접근 가능한 모든 면을 뜻하지는 않습니다.',
    'inner_surface_area_mm2': '안쪽 표면적: 외곽 6개 경계면을 제외한 고체–공극 경계면의 면적입니다. 외부와 연결된 열린 공극의 벽도 포함합니다.',
    'mean_pore_diameter_mm': '평균 공극 직경: 공극의 각 위치를 포함하면서 공극 안에 들어가는 최대 구의 직경을 구하고, 공극 부피로 가중 평균한 값입니다. 단순히 각 위치에서 벽까지 거리의 2배를 평균한 값과 다릅니다.',
    'maximum_inscribed_sphere_diameter_mm': '최대 내접구 직경: 시편 내부 공극에 들어갈 수 있는 가장 큰 구의 직경입니다. 평균 공극 크기가 아니라 가장 넓은 공극 공간을 나타냅니다.',
    'pore_diameter_std_mm': '공극 직경 표준편차: 위치별 공극 직경의 부피 가중 표준편차입니다. 작을수록 크기가 균일하고, 클수록 다양한 크기의 공극이 섞여 있습니다.',
    'accessible_pore_volume_fraction_pct': '외부 접근 가능 공극 비율: 전체 공극 부피 중 외곽 경계면 하나 이상과 연결된 공극 부피의 비율입니다. 100%이면 폐쇄 공극이 검출되지 않았다는 뜻이며, 유체나 세포가 충분히 통과한다는 보장은 아닙니다.',
    'pore_connectivity_x': 'X축 관통 연결성: 시편의 X축 양쪽 경계면을 같은 공극 네트워크가 연결하면 True입니다. False이면 해당 방향을 관통하는 경로가 검출되지 않았습니다.',
    'pore_connectivity_y': 'Y축 관통 연결성: 시편의 Y축 양쪽 경계면을 같은 공극 네트워크가 연결하면 True입니다. 외부와 연결되는 것과 시편 전체를 관통하는 것은 다릅니다.',
    'pore_connectivity_z': 'Z축 관통 연결성: 시편의 Z축 양쪽 경계면을 같은 공극 네트워크가 연결하면 True입니다. 플레이트가 공극 입구를 막으면 결과가 달라질 수 있습니다.',
    'mean_gaussian_curvature_per_mm2': '평균 가우스 곡률: 두 주곡률의 곱 K=k₁×k₂를 표면적으로 가중 평균합니다. 구처럼 두 방향이 함께 휘면 양수, 안장 형태면 음수입니다. 양수와 음수가 상쇄될 수 있습니다. 단위는 mm⁻²입니다.',
    'mean_absolute_gaussian_curvature_per_mm2': '가우스 곡률 절댓값 평균: 각 위치의 |K|를 표면적으로 가중 평균합니다. 양·음 곡률의 상쇄를 없앤 크기 지표입니다. 모든 의미의 휘어짐을 단독으로 나타내지는 않습니다.',
    'gaussian_curvature_std_per_mm2': '가우스 곡률 표준편차: 부호를 포함한 K값의 표면적 가중 표준편차입니다. 클수록 표면에서 곡률의 변화가 큽니다.',
    'mean_local_thickness_mm': '평균 구조 두께: 고체의 각 위치를 포함하면서 고체 안에 들어가는 최대 구의 직경을 고체 부피로 가중 평균합니다. Sheet의 벽과 Strut의 골격에 같은 정의를 사용하며, 연결부에서는 직관적인 벽 두께와 다를 수 있습니다.',
    'minimum_local_thickness_mm': '최소 구조 두께: 고체 위치별 Local Thickness의 최솟값입니다. 얇은 부분을 찾는 지표이며, 복셀 해상도와 시편 절단 경계의 영향을 크게 받습니다.',
    'p05_local_thickness_mm': '구조 두께 하위 5백분위: 고체 부피 기준 두께 분포에서 하위 5% 위치의 두께값입니다. 극단적인 최솟값보다 얇은 영역의 대표값으로 사용하기 좋습니다.',
    'analysis_voxel_size_mm': '분석 복셀 크기: 형상을 분석할 때 사용하는 작은 격자의 실제 간격 중 가장 큰 값입니다. 작을수록 일반적으로 세밀하지만 계산량이 늘어납니다. 세 축별 간격은 계산 조건에 저장합니다.',
    'pore_diameter_histogram': '공극 직경 분포: X축은 공극 직경(mm), Y축은 그 직경 구간이 차지하는 공극 부피 비율(%)입니다. 막대 비율의 합은 100%입니다. Multiple의 JSON은 분포를 저장하는 데이터 형식입니다.',
    'gaussian_curvature_histogram': '가우스 곡률 분포: X축은 K(mm⁻²), Y축은 해당 곡률 구간이 차지하는 표면적 비율(%)입니다. 막대 비율의 합은 100%이며 양·음 곡률의 분포를 보여줍니다.',
    'pore_networks': '공극 네트워크별 결과: 서로 연결되지 않은 공극을 각각 분리해 부피, 외부 접근성, 축별 관통 여부와 직경 분포를 저장합니다. 네트워크 ID는 이번 계산의 구분 번호이며 다른 설계와 동일한 위치를 의미하지 않습니다.',
    'analysis_metadata': '계산 방법·상태: 복셀 해상도, 알고리즘, 시편 경계 처리와 계산 실패 사유를 저장합니다. Unavailable은 0이 아니라 계산값이 없다는 뜻입니다. 상세 공극·두께 계산은 Generate Final에서 수행합니다.',
}

CONDITIONS = ('공극 지표는 빈 공간(Void), 두께 지표는 고체(Solid)를 분석합니다. '
              '마진과 플레이트를 포함한 최종 형상을 사용합니다. 내접구는 시편 외곽을 넘지 않으며 주기 연장하지 않습니다. '
              '공극 연결성은 면을 맞댄 6방향 복셀 연결로 판정합니다. 곡률은 최종 메시에서 계산하고 외부 평면과 그 가장자리 주변을 제외합니다. '
              '복셀·메시 기반 근삿값이므로 미세한 형상과 결과 차이는 더 높은 해상도에서 비교하세요.')


def show_metric_guide(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle('변수 설명 · Metric Guide')
    dialog.resize(740, 640)
    layout = QVBoxLayout(dialog)
    search = QLineEdit(); search.setPlaceholderText('변수명 또는 설명 검색 (예: 공극, thickness, 곡률)')
    layout.addWidget(search)
    browser = QTextBrowser(); layout.addWidget(browser)
    def refresh(query=''):
        query = query.strip().casefold()
        blocks = [f'<h3>공통 계산 조건</h3><p>{escape(CONDITIONS)}</p>']
        for key, title in METRIC_FIELDS:
            explanation = METRIC_HELP[key]
            if not query or query in (key+' '+title+' '+explanation).casefold():
                blocks.append(f'<h3>{escape(title)}</h3><p>{escape(explanation)}</p><p><small>{escape(key)}</small></p>')
        browser.setHtml(''.join(blocks))
    search.textChanged.connect(refresh); refresh()
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
    dialog.exec()
