"""Display-only model colour preference, independent of geometry settings."""
import re
from PySide6.QtCore import QSettings, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QLineEdit, QPushButton, QColorDialog

DEFAULT_MODEL_COLOR = '#69e0c2'


def model_color(value):
    if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
        raise ValueError('색상은 #RRGGBB 형식으로 입력하세요. 예: #69E0C2')
    return QColor(value)


class ModelColorControl(QWidget):
    color_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings('TPMS Maker', 'Studio')
        saved = self.settings.value('appearance/model_color', DEFAULT_MODEL_COLOR)
        try:
            self.color = model_color(saved).name()
        except ValueError:
            self.color = DEFAULT_MODEL_COLOR
        layout = QHBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel('Model Color'))
        self.swatch = QPushButton('선택…'); self.swatch.setToolTip('모델의 색상을 선택합니다. 생성된 형상과 계산 결과에는 영향을 주지 않습니다.')
        self.swatch.clicked.connect(self.choose_color); layout.addWidget(self.swatch)
        self.hex_input = QLineEdit(); self.hex_input.setMaxLength(7); self.hex_input.setFixedWidth(90)
        self.hex_input.setToolTip('#RRGGBB 색상 코드 입력 (예: #FF8844)')
        self.hex_input.editingFinished.connect(self.apply_text); layout.addWidget(self.hex_input)
        self.reset_button = QPushButton('기본 민트')
        self.reset_button.clicked.connect(lambda: self.set_color(DEFAULT_MODEL_COLOR))
        layout.addWidget(self.reset_button); layout.addStretch()
        self.sync_controls()

    def sync_controls(self):
        self.hex_input.setText(self.color.upper())
        self.hex_input.setStyleSheet('')
        text_color = '#102a27' if QColor(self.color).lightness() > 128 else '#ffffff'
        self.swatch.setStyleSheet(f'QPushButton {{ background: {self.color}; color: {text_color}; border: 1px solid {self.color}; }}')

    def apply_text(self):
        try:
            self.set_color(self.hex_input.text().strip())
        except ValueError as error:
            self.hex_input.setStyleSheet('QLineEdit { border: 1px solid #ed958c; }')
            self.hex_input.setToolTip(str(error))

    def choose_color(self):
        color = QColorDialog.getColor(QColor(self.color), self, '모델 색상 선택')
        if color.isValid():
            self.set_color(color.name())

    def set_color(self, value):
        self.color = model_color(value).name()
        self.sync_controls()
        self.hex_input.setToolTip('#RRGGBB 색상 코드 입력 (예: #FF8844)')
        self.settings.setValue('appearance/model_color', self.color)
        self.settings.sync()
        self.color_changed.emit(self.color)
