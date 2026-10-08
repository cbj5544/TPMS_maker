"""Qt process lifecycle. Never run numerical work on the GUI thread."""
import codecs
from dataclasses import asdict
import json
from pathlib import Path
import sys
import subprocess
import tempfile

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal
from .model import atomic_json


class Jobs(QObject):
    log = Signal(str)
    completed = Signal(object, object)
    failed = Signal(str)
    cancelled = Signal()
    busy_changed = Signal(bool)
    batch_completed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None
        self.directory = None
        self._temporary = tempfile.TemporaryDirectory(prefix="tpms-studio-")
        self._serial = 0
        self._cancelled = False
        self._decoder = None
        self._output = ""
        self._batch = False

    @property
    def busy(self):
        return self.process is not None

    def start(self, design, preview):
        if self.busy:
            raise RuntimeError("A calculation is already running.")
        design.for_job(preview)
        self._batch = False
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

    def start_batch(self, workbook, metrics=None, save_stl=True, naming=None):
        if self.busy:
            raise RuntimeError('A calculation is already running.')
        if getattr(sys, 'frozen', False):
            raise RuntimeError('Multiple generation requires the Python installation of Studio.')
        if not Path(workbook).is_file():
            raise ValueError('Add combinations to variable.xlsx first.')
        if metrics is not None:
            from .batch_settings import ensure_workbook_writable
            ensure_workbook_writable(workbook)
        from openpyxl import load_workbook
        saved = load_workbook(workbook, read_only=True)
        try:
            if not any(any(value is not None for value in row) for row in saved.worksheets[0].iter_rows(min_row=2, values_only=True)):
                raise ValueError('variable.xlsx has no saved rows. Add combinations first.')
        finally:
            saved.close()
        if metrics is not None and not metrics:
            raise ValueError('Select at least one calculation result.')
        arguments = ['-u', str(Path(__file__).resolve().parents[1] / 'desktop.py')]
        if metrics is None:
            arguments += ['--batch', '--xlsx', str(workbook), '--studio-defaults', '--skip-existing']
        else:
            self._serial += 1
            self.directory = Path(self._temporary.name) / str(self._serial)
            self.directory.mkdir()
            request = self.directory / 'request.json'
            atomic_json(request, {'workbook': str(Path(workbook).resolve()), 'metrics': list(metrics), 'save_stl': save_stl, 'naming': naming})
            arguments += ['--multiple', str(request)]
        self._batch = True
        self._cancelled = False
        self._output = ''
        self._decoder = codecs.getincrementaldecoder('utf-8')('replace')
        process = QProcess(self)
        self.process = process
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        env = QProcessEnvironment.systemEnvironment()
        env.insert('PYTHONUTF8', '1')
        env.insert('PYTHONIOENCODING', 'utf-8')
        env.insert('PYTHONUNBUFFERED', '1')
        process.setProcessEnvironment(env)
        process.setWorkingDirectory(str(Path(workbook).resolve().parent))
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._error)
        executable = Path(sys.executable)
        if executable.name.lower() == 'pythonw.exe':
            executable = executable.with_name('python.exe')
        self.busy_changed.emit(True)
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
        if self._batch:
            if code == 0 and exit_status == QProcess.ExitStatus.NormalExit:
                self.batch_completed.emit()
            else:
                self.failed.emit('Multiple generation failed. Review the Activity Log.\n\n' + self._output[-4500:])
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
            if self._batch and sys.platform == 'win32':
                # The legacy batch runner owns one numerical child process.
                try:
                    subprocess.run(['taskkill', '/PID', str(self.process.processId()), '/T', '/F'],
                                   capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self.process.kill()

    def shutdown(self):
        if self.process:
            self.cancel()
            self.process.waitForFinished(5000)
        self._temporary.cleanup()
