"""Read-only morphology results and volume/area-weighted histograms."""
import json
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget, QLabel, QVBoxLayout, QPlainTextEdit
from morphology import METRIC_FIELDS
from .metric_help import METRIC_HELP


class Histogram(QWidget):
    def __init__(self, x_label, y_label, parent=None):
        super().__init__(parent)
        self.x_label, self.y_label = x_label, y_label
        self.data = None
        self.setMinimumHeight(205)

    def set_data(self, data):
        self.data = json.loads(data) if data else None
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor('#93a5b8'))
        painter.drawText(QRectF(0, 0, self.width(), 25), Qt.AlignmentFlag.AlignCenter, self.y_label)
        painter.drawText(QRectF(0, self.height()-25, self.width(), 25), Qt.AlignmentFlag.AlignCenter, self.x_label)
        if not self.data:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Unavailable / Generate Final')
            return
        plot = QRectF(44, 32, max(20, self.width()-58), self.height()-87)
        painter.drawLine(plot.bottomLeft(), plot.bottomRight())
        painter.drawLine(plot.topLeft(), plot.bottomLeft())
        values = self.data['fraction_pct']; edges = self.data['bin_edges']
        maximum = max(max(values), 1)
        width = plot.width()/len(values)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#5ed9bf'))
        for i, value in enumerate(values):
            height = plot.height()*value/maximum
            painter.drawRect(QRectF(plot.left()+i*width, plot.bottom()-height, max(1, width-1), height))
        painter.setPen(QColor('#93a5b8'))
        painter.drawText(QRectF(0, plot.top()-8, 40, 20), Qt.AlignmentFlag.AlignRight, f'{maximum:.1f}')
        painter.drawText(QRectF(0, plot.bottom()-12, 40, 20), Qt.AlignmentFlag.AlignRight, '0')
        painter.drawText(QRectF(plot.left(), plot.bottom()+3, plot.width()/2, 20), Qt.AlignmentFlag.AlignLeft, f'{edges[0]:.3g}')
        painter.drawText(QRectF(plot.center().x(), plot.bottom()+3, plot.width()/2, 20), Qt.AlignmentFlag.AlignRight, f'{edges[-1]:.3g}')


class MorphologyView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        self.values = {}
        for key, title in METRIC_FIELDS:
            if key.endswith(('histogram', 'networks', 'metadata')):
                continue
            label = QLabel(title + ': —')
            label.setWordWrap(True)
            label.setToolTip(METRIC_HELP[key])
            layout.addWidget(label)
            self.values[key] = (label, title)
        self.pore_histogram = Histogram('Pore Diameter (mm)', 'Pore Volume Fraction (%)')
        self.curvature_histogram = Histogram('Gaussian Curvature (mm⁻²)', 'Surface Area Fraction (%)')
        self.pore_histogram.setToolTip(METRIC_HELP['pore_diameter_histogram'])
        self.curvature_histogram.setToolTip(METRIC_HELP['gaussian_curvature_histogram'])
        layout.addWidget(self.pore_histogram)
        layout.addWidget(self.curvature_histogram)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setToolTip(METRIC_HELP['pore_networks'] + '\n\n' + METRIC_HELP['analysis_metadata'])
        self.details.setMinimumHeight(160)
        layout.addWidget(self.details)

    def set_report(self, report):
        for key, (label, title) in self.values.items():
            value = report.get(key)
            text = 'Unavailable' if value is None else str(value) if isinstance(value, bool) else f'{value:,.5g}'
            label.setText(f'{title}: {text}')
        self.pore_histogram.set_data(report.get('pore_diameter_histogram'))
        self.curvature_histogram.set_data(report.get('gaussian_curvature_histogram'))
        metadata = json.loads(report.get('analysis_metadata') or '{}')
        lines = ['Outer = solid on six envelope planes.', 'Inner = remaining solid/void interface.',
                 'Includes plates and margins. Finite specimen; no periodic extension.',
                 'Voxel estimates depend on resolution.']
        lines.extend(f'{key}: {value}' for key, value in metadata.get('status', {}).items())
        for item in json.loads(report.get('pore_networks') or '[]'):
            mean = item.get('mean_pore_diameter_mm')
            diameter = 'unavailable' if mean is None else f'{mean:.5g} mm'
            lines.append(f"Network {item['network_id']}: {item['pore_volume_fraction_pct']:.3f}% of void; "
                         f"accessible={item['accessible']}; mean diameter={diameter}")
        self.details.setPlainText('\n'.join(lines))
