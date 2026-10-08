"""Qt process lifecycle. Never run numerical work on the GUI thread."""
import codecs
from dataclasses import asdict
import json
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal
from .model import atomic_json


class Jobs(QObject):
    log = Signal(str)
    completed = Signal(object, object)
    failed = Signal(str)
    cancelled = Signal()
    busy_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None
        self.directory = None
        self._temporary = tempfile.TemporaryDirectory(prefix="tpms-studio-")
        self._serial = 0
        self._cancelled = False
        self._decoder = None
        self._output = ""

    @property
    def busy(self):
        return self.process is not None

    def start(self, design, preview):
        if self.busy:
            raise RuntimeError("A calculation is already running.")
        design.for_job(preview)
        self._serial += 1
        self.directory = Path(self._temporary.name) / str(self._serial)
        self.directory.mkdir()
        request = self.directory / "request.json"
        atomic_json(request, {"design": asdict(design), "preview": preview})
        self._cancelled = False
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._output = ""
        process = QProcess(self)
        self.process = process
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(env)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._error)
        self.busy_changed.emit(True)
        if getattr(sys, "frozen", False):
            arguments = ["--worker", str(request)]
        else:
            arguments = ["-u", str(Path(__file__).resolve().parents[1] / "desktop.py"), "--worker", str(request)]
        executable = Path(sys.executable)
        if not getattr(sys, "frozen", False) and executable.name.lower() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        process.start(str(executable), arguments)

    def _read(self):
        if self.process is None:
            return
        text = self._decoder.decode(bytes(self.process.readAllStandardOutput()))
        self._output = (self._output + text)[-16000:]
        self.log.emit(text)

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            message = self.process.errorString()
            self._release()
            self.failed.emit("Could not start the calculation: " + message)

    def _release(self):
        process = self.process
        self.process = None
        if process:
            process.deleteLater()
        self.busy_changed.emit(False)

    def _finished(self, code, exit_status):
        if self.process is None:
            return
        self._read()
        self._release()
        if self._cancelled:
            self.cancelled.emit()
            return
        if code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
            error_file = self.directory / "error.json"
            if error_file.is_file():
                try:
                    self.failed.emit(json.loads(error_file.read_text(encoding="utf-8"))["message"])
                    return
                except (OSError, ValueError, KeyError):
                    pass
            self.failed.emit("Generation failed. Review the formula, resolution and density, then try again.\n\n" + self._output[-4500:])
            return
        try:
            report = json.loads((self.directory / "report.json").read_text(encoding="utf-8"))
            self.completed.emit(self.directory / "model.stl", report)
        except (OSError, ValueError) as error:
            self.failed.emit("Could not read the result: " + str(error))

    def cancel(self):
        if self.process:
            self._cancelled = True
            # Worker owns no user files and starts no child process.
            self.process.kill()

    def shutdown(self):
        if self.process:
            self.cancel()
            self.process.waitForFinished(5000)
        self._temporary.cleanup()
