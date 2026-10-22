"""Portable orthographic triangle viewer using Qt's raster paint engine.

Rendering runs off the GUI thread. No VTK/OpenGL driver DLL is required.
This is a visual inspector; clipping never modifies the export mesh.
"""
import math
import numpy as np
from PySide6.QtCore import QObject, QPointF, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget
from .appearance import DEFAULT_MODEL_COLOR, model_color


def clip_triangles(triangles, height):
    """Clip against z <= height, preserving winding and interpolating cut edges."""
    inside = triangles[:, :, 2] <= height
    count = inside.sum(axis=1)
    output = [triangles[count == 3]]
    for number in (1, 2):
        selected = triangles[count == number]
        if not len(selected):
            continue
        flags = inside[count == number]
        # Rotate the lone inside/outside vertex to A without reversing winding.
        start = np.argmax(flags if number == 1 else ~flags, axis=1)
        indices = (start[:, None] + np.arange(3)) % 3
        rotated = selected[np.arange(len(selected))[:, None], indices]
        a, b, c = rotated[:, 0], rotated[:, 1], rotated[:, 2]
        ab = a + ((height - a[:, 2]) / (b[:, 2] - a[:, 2]))[:, None] * (b - a)
        ac = a + ((height - a[:, 2]) / (c[:, 2] - a[:, 2]))[:, None] * (c - a)
        if number == 1:
            output.append(np.stack((a, ab, ac), axis=1))
        else:
            output.extend((np.stack((ab, b, c), axis=1), np.stack((ab, c, ac), axis=1)))
    return np.concatenate(output)


class RenderSignals(QObject):
    done = Signal(object, int)


class Render(QRunnable):
    def __init__(self, triangles, width, height, yaw, pitch, zoom, pan, edges, clip, serial, color=DEFAULT_MODEL_COLOR):
        super().__init__()
        self.values = triangles, width, height, yaw, pitch, zoom, pan, edges, clip, serial
        self.signals = RenderSignals()
        self.model_color = model_color(color)

    def run(self):
        triangles, width, height, yaw, pitch, zoom, pan, edges, clip, serial = self.values
        image = QImage(width, height, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        try:
            gradient = QLinearGradient(0, 0, width, height)
            gradient.setColorAt(0, QColor("#203946"))
            gradient.setColorAt(1, QColor("#101e2a"))
            painter.fillRect(0, 0, width, height, gradient)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
            rotation = np.array([[cy, -sy, 0], [sy * sp, cy * sp, -cp], [sy * cp, cy * cp, sp]])
            if triangles is not None:
                bounds = np.array([triangles.min(axis=(0, 1)), triangles.max(axis=(0, 1))])
                center = bounds.mean(axis=0)
                scale = min(width, height) * 0.72 * zoom / max(np.linalg.norm(bounds[1] - bounds[0]), 1e-9)
                if clip is not None:
                    triangles = clip_triangles(triangles, bounds[0, 2] + (bounds[1, 2] - bounds[0, 2]) * clip)
                projected = (triangles - center) @ rotation.T
                normal = np.cross(projected[:, 1] - projected[:, 0], projected[:, 2] - projected[:, 0])
                norms = np.linalg.norm(normal, axis=1)
                valid = norms > 1e-14
                # Keep both sides so an open section remains visible.
                projected, normal, norms = projected[valid], normal[valid], norms[valid]
                normal = normal / norms[:, None]
                light = np.array([-0.35, -0.45, 0.82])
                light /= np.linalg.norm(light)
                intensity = 0.38 + 0.62 * np.abs(normal @ light)
                base_color = np.array(self.model_color.getRgb()[:3])
                colors = np.clip(base_color[None, :] * intensity[:, None], 0, 255).astype(int)
                depth = projected[:, :, 2].mean(axis=1)
                xy = projected[:, :, :2] * scale
                xy += np.array([width / 2 + pan[0], height / 2 + pan[1]])
                palette = [QColor(int(r), int(g), int(b)) for r, g, b in colors]
                # Painter sorting is a display approximation, never a mesh validation.
                for i in np.argsort(depth):
                    points = xy[i]
                    if points[:, 0].max() < 0 or points[:, 0].min() > width or points[:, 1].max() < 0 or points[:, 1].min() > height:
                        continue
                    color = palette[i]
                    painter.setBrush(color)
                    painter.setPen(QPen(QColor("#23505a") if edges else color, 0.65 if edges else 0.7))
                    painter.drawPolygon(QPolygonF([QPointF(float(x), float(y)) for x, y in points]))
                painter.setPen(QColor("#9db1c1"))
                dimensions = " × ".join(f"{v:.2f}" for v in bounds[1] - bounds[0])
                painter.drawText(18, height - 20, f"Mesh bounds   {dimensions} mm")
            else:
                painter.setPen(QColor("#9db1c1"))
                painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, "Generate a preview to display the mesh here.")
            origin = np.array([55., 60.])
            for axis, color, name in zip(np.eye(3), ("#ed958c", "#8cdb9a", "#7cb9ee"), "XYZ"):
                tip = origin + (axis @ rotation.T)[:2] * 31
                painter.setPen(QPen(QColor(color), 2))
                painter.drawLine(QPointF(*origin), QPointF(*tip))
                painter.drawText(QPointF(*(tip + [4, -4])), name)
        finally:
            painter.end()
            self.signals.done.emit(image, serial)


class MeshViewer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 280)
        self.setMouseTracking(False)
        self.triangles = None
        self.yaw = -0.7
        self.pitch = 0.55
        self.zoom = 1.45
        self.pan = np.array([0., 0.])
        self.edges = False
        self.model_color = DEFAULT_MODEL_COLOR
        self.clip = None
        self.image = None
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._rendering = False
        self._serial = 0
        self._closed = False
        self._last_position = None

    def set_mesh(self, mesh):
        self.triangles = np.asarray(mesh.triangles, dtype=np.float32).copy()
        self.reset_view()

    def set_options(self, edges=False, clip=None):
        self.edges, self.clip = edges, clip
        self.request_render()

    def set_model_color(self, value):
        self.model_color = model_color(value).name()
        self.request_render()

    def reset_view(self):
        self.yaw, self.pitch, self.zoom = -0.7, 0.55, 1.45
        self.pan[:] = 0
        self.request_render()

    def set_plane_view(self, plane):
        """Align horizontal/vertical model axes for an orthographic plane view."""
        angles = {"XY": (0.0, -math.pi / 2), "XZ": (0.0, 0.0), "YZ": (-math.pi / 2, 0.0)}
        self.yaw, self.pitch = angles[plane]
        self.zoom = 1.45
        self.pan[:] = 0
        self.request_render()

    def request_render(self):
        self._serial += 1
        if not self._rendering and not self._closed:
            self._start_render()

    def _start_render(self):
        if self.width() < 2 or self.height() < 2:
            return
        self._rendering = True
        self._task = Render(self.triangles, self.width(), self.height(), self.yaw, self.pitch, self.zoom, self.pan.copy(), self.edges, self.clip, self._serial, self.model_color)
        self._task.signals.done.connect(self._done)
        self.pool.start(self._task)

    def _done(self, image, serial):
        self._rendering = False
        if self._closed:
            return
        self.image = image
        self.update()
        if serial != self._serial:
            self._start_render()

    def resizeEvent(self, event):
        self.request_render()
        super().resizeEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#172b38"))
        if self.image is not None:
            painter.drawImage(self.rect(), self.image)

    def mousePressEvent(self, event):
        self._last_position = event.position()

    def mouseMoveEvent(self, event):
        if self._last_position is None:
            return
        delta = event.position() - self._last_position
        self._last_position = event.position()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier or event.buttons() & Qt.MouseButton.MiddleButton:
            self.pan += [delta.x(), delta.y()]
        elif event.buttons() & Qt.MouseButton.LeftButton:
            self.yaw -= delta.x() * 0.009
            self.pitch = max(-math.pi / 2, min(math.pi / 2, self.pitch - delta.y() * 0.009))
        self.request_render()

    def mouseReleaseEvent(self, event):
        self._last_position = None

    def wheelEvent(self, event):
        self.zoom = max(0.2, min(8, self.zoom * 1.12 ** (event.angleDelta().y() / 120)))
        self.request_render()
        event.accept()

    def shutdown(self):
        self._closed = True
        self.pool.waitForDone()
