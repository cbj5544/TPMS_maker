"""GPU mesh viewer: upload once; camera and clipping change shader uniforms only."""
import math
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QMatrix4x4, QPainter, QPen, QSurfaceFormat
from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from .viewer import MeshViewer as RasterViewer
from .appearance import DEFAULT_MODEL_COLOR, model_color

VERTEX = """#version 120
attribute vec3 position;
attribute vec3 normal;
attribute vec3 barycentric;
uniform mat4 mvp;
uniform mat4 rotation;
varying vec3 vNormal;
varying vec3 vBarycentric;
varying float vHeight;
void main() {
    gl_Position = mvp * vec4(position, 1.0);
    vNormal = (rotation * vec4(normal, 0.0)).xyz;
    vBarycentric = barycentric;
    vHeight = position.z;
}
"""
FRAGMENT = """#version 120
uniform float clipEnabled;
uniform float clipHeight;
uniform float showEdges;
uniform vec3 modelColor;
varying vec3 vNormal;
varying vec3 vBarycentric;
varying float vHeight;
void main() {
    if (clipEnabled > 0.5 && vHeight > clipHeight) discard;
    float light = 0.38 + 0.62 * abs(dot(normalize(vNormal), normalize(vec3(-0.35, -0.45, 0.82))));
    vec3 color = modelColor * light;
    if (showEdges > 0.5) {
        vec3 edge = smoothstep(vec3(0.0), fwidth(vBarycentric) * 1.0, vBarycentric);
        color = mix(vec3(0.137, 0.314, 0.353), color, min(min(edge.x, edge.y), edge.z));
    }
    gl_FragColor = vec4(color, 1.0);
}
"""


def vertex_data(mesh):
    """Interleaved position, flat normal and wireframe barycentric coordinates."""
    triangles = np.asarray(mesh.triangles, dtype=np.float32)
    data = np.empty((len(triangles), 3, 9), dtype=np.float32)
    data[:, :, :3] = triangles
    data[:, :, 3:6] = np.asarray(mesh.face_normals, dtype=np.float32)[:, None, :]
    data[:, :, 6:9] = np.eye(3, dtype=np.float32)[None, :, :]
    return data


class MeshViewer(QOpenGLWidget):
    # Preserve the same orbit / pan / zoom interaction as the original viewer.
    mousePressEvent = RasterViewer.mousePressEvent
    mouseMoveEvent = RasterViewer.mouseMoveEvent
    mouseReleaseEvent = RasterViewer.mouseReleaseEvent
    wheelEvent = RasterViewer.wheelEvent
    set_plane_view = RasterViewer.set_plane_view
    reset_view = RasterViewer.reset_view
    set_options = RasterViewer.set_options

    def __init__(self, parent=None):
        super().__init__(parent)
        fmt = QSurfaceFormat()
        fmt.setVersion(2, 1)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.NoProfile)
        fmt.setDepthBufferSize(24)
        fmt.setAlphaBufferSize(8)
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.setMinimumSize(300, 280)
        self.yaw, self.pitch, self.zoom = -0.7, 0.55, 1.45
        self.pan = np.array([0., 0.])
        self.edges = False
        self.model_color = DEFAULT_MODEL_COLOR
        self.clip = None
        self.bounds = None
        self._last_position = None
        self._pending = None
        self._data = None
        self._count = 0
        self._program = None
        self._buffer = None
        self._error = None
        self.upload_count = 0
        self._transparent_export = False

    def initializeGL(self):
        self._error = None
        self.context().aboutToBeDestroyed.connect(self._cleanup)
        self._program = QOpenGLShaderProgram(self)
        for stage, source in ((QOpenGLShader.ShaderTypeBit.Vertex, VERTEX), (QOpenGLShader.ShaderTypeBit.Fragment, FRAGMENT)):
            if not self._program.addShaderFromSourceCode(stage, source):
                self._error = self._program.log()
                return
        for index, name in enumerate(("position", "normal", "barycentric")):
            self._program.bindAttributeLocation(name, index)
        if not self._program.link():
            self._error = self._program.log()
            return
        self._uniforms = {name: self._program.uniformLocation(name) for name in ("mvp", "rotation", "clipEnabled", "clipHeight", "showEdges", "modelColor")}
        self._buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        if not self._buffer.create():
            self._error = "Could not create the graphics memory buffer."
        else:
            self._buffer.setUsagePattern(QOpenGLBuffer.UsagePattern.StaticDraw)
            self._pending = self._data

    def set_mesh(self, mesh):
        self.bounds = np.asarray(mesh.bounds, dtype=np.float64).copy()
        self._data = vertex_data(mesh)
        self._pending = self._data
        self._count = len(mesh.faces) * 3
        self.reset_view()

    def request_render(self):
        # Qt coalesces mouse events; no stale CPU render jobs are queued.
        self.update()

    def set_model_color(self, value):
        self.model_color = model_color(value).name()
        self.request_render()

    def paintGL(self):
        painter = QPainter(self)
        painter.beginNativePainting()
        gl = self.context().functions()
        if self._transparent_export:
            gl.glClearColor(0.0, 0.0, 0.0, 0.0)
        else:
            gl.glClearColor(0.075, 0.14, 0.185, 1.0)
        gl.glClear(0x4000 | 0x0100)  # color + depth
        cy, sy, cp, sp = math.cos(self.yaw), math.sin(self.yaw), math.cos(self.pitch), math.sin(self.pitch)
        rotation_np = np.array([[cy, -sy, 0], [sy * sp, cy * sp, -cp], [sy * cp, cy * cp, sp]])
        if self._program and self._buffer and not self._error and self.bounds is not None:
            gl.glEnable(0x0B71)  # depth test
            gl.glDepthFunc(0x0203)  # LEQUAL
            gl.glDisable(0x0BE2)  # blend
            gl.glDisable(0x0B44)  # cull; show interior at cut plane
            self._buffer.bind()
            if self._pending is not None:
                raw = self._pending.tobytes()
                self._buffer.allocate(raw, len(raw))
                self._pending = None
                self.upload_count += 1
            rotation = QMatrix4x4(
                cy, -sy, 0, 0, sy*sp, cy*sp, -cp, 0,
                sy*cp, cy*cp, sp, 0, 0, 0, 0, 1,
            )
            extent = max(float(np.linalg.norm(self.bounds[1] - self.bounds[0])), 1e-9)
            scale = min(self.width(), self.height()) * 0.72 * self.zoom / extent
            projection = QMatrix4x4()
            projection.ortho(float((-self.width()/2-self.pan[0])/scale), float((self.width()/2-self.pan[0])/scale),
                             float((self.height()/2-self.pan[1])/scale), float((-self.height()/2-self.pan[1])/scale),
                             -extent*10, extent*10)
            model = QMatrix4x4(rotation)
            center = self.bounds.mean(axis=0)
            model.translate(*(-center).tolist())
            self._program.bind()
            self._program.setUniformValue(self._uniforms["mvp"], projection * model)
            self._program.setUniformValue(self._uniforms["rotation"], rotation)
            gl.glUniform1f(self._uniforms["clipEnabled"], float(self.clip is not None))
            gl.glUniform1f(self._uniforms["clipHeight"], float(self.bounds[0, 2] + np.ptp(self.bounds[:, 2]) * (self.clip or 0)))
            gl.glUniform1f(self._uniforms["showEdges"], float(self.edges))
            color = model_color(self.model_color)
            gl.glUniform3f(self._uniforms["modelColor"], color.redF(), color.greenF(), color.blueF())
            for index in range(3):
                self._program.enableAttributeArray(index)
                self._program.setAttributeBuffer(index, 0x1406, index * 12, 3, 36)  # FLOAT
            gl.glDrawArrays(0x0004, 0, self._count)  # TRIANGLES
            for index in range(3):
                self._program.disableAttributeArray(index)
            self._buffer.release()
            self._program.release()
            gl.glDisable(0x0B71)
        painter.endNativePainting()
        painter.setPen(QColor("#9db1c1"))
        if self._error:
            painter.drawText(self.rect().adjusted(20,20,-20,-20), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             "3D initialization failed: " + self._error)
        elif self.bounds is None:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Set your parameters, then generate a preview.")
        else:
            dimensions = " × ".join(f"{v:.3f}" for v in self.bounds[1] - self.bounds[0])
            painter.drawText(18, self.height()-20, f"GPU view   ·   {dimensions} mm")
        origin = np.array([55., 60.])
        for axis, color, name in zip(np.eye(3), ("#ed958c", "#8cdb9a", "#7cb9ee"), "XYZ"):
            tip = origin + (axis @ rotation_np.T)[:2] * 31
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(QPointF(*origin), QPointF(*tip))
            painter.drawText(QPointF(*(tip+[4,-4])), name)
        painter.end()

    def capture_image(self, transparent=False):
        """Render the current camera and section with an optional alpha background."""
        if not self.isValid() or self._error or self.bounds is None:
            raise RuntimeError("Generate a mesh and wait for the 3D view before saving an image.")
        self._transparent_export = bool(transparent)
        try:
            image = self.grabFramebuffer()
            if image.isNull():
                raise RuntimeError("Could not capture the 3D view.")
            return image
        finally:
            self._transparent_export = False
            self.update()

    def _cleanup(self):
        if self._buffer is None and self._program is None:
            return
        self.makeCurrent()
        if self._buffer:
            self._buffer.destroy()
            self._buffer = None
        if self._program:
            self._program.removeAllShaders()
            self._program.deleteLater()
            self._program = None
        self.doneCurrent()

    def shutdown(self):
        self._cleanup()
