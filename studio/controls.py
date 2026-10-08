"""Form controls whose wheel gestures scroll the enclosing form."""
from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QSpinBox, QScrollArea, QPlainTextEdit


class ScrollFormWheel:
    def wheelEvent(self, event):
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            bar = parent.verticalScrollBar()
            pixels = event.pixelDelta().y()
            delta = pixels or event.angleDelta().y() / 120 * bar.singleStep() * QApplication.wheelScrollLines()
            bar.setValue(bar.value() - round(delta))
            event.accept()
        else:
            event.ignore()


class FormSpinBox(ScrollFormWheel, QSpinBox):
    pass


class FormDoubleSpinBox(ScrollFormWheel, QDoubleSpinBox):
    pass


class FormComboBox(ScrollFormWheel, QComboBox):
    pass


class FormulaEditor(ScrollFormWheel, QPlainTextEdit):
    def text(self):
        return self.toPlainText()

    def setText(self, text):
        self.setPlainText(text)
