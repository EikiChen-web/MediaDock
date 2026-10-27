"""Safe QProcess lifecycle management for yt-dlp and related tools."""

from __future__ import annotations

from dataclasses import dataclass, field
import codecs
from typing import Any, Mapping, Sequence

from .progress_parser import sanitize_log_line

try:  # pragma: no cover - exercised by application/integration tests
    from PySide6.QtCore import (
        QObject,
        QProcess,
        QProcessEnvironment,
        QTimer,
        Signal,
    )

    QT_AVAILABLE = True
except ImportError:  # Lightweight core tests should not require a GUI wheel.
    QT_AVAILABLE = False

    class _BoundSignal:
        def __init__(self) -> None:
            self._callbacks: list[Any] = []

        def connect(self, callback: Any) -> None:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

        def disconnect(self, callback: Any | None = None) -> None:
            if callback is None:
                self._callbacks.clear()
            elif callback in self._callbacks:
                self._callbacks.remove(callback)

        def emit(self, *args: Any) -> None:
            for callback in tuple(self._callbacks):
                callback(*args)

    class Signal:  # type: ignore[override]
        def __init__(self, *_types: Any) -> None:
            self._name = ""

        def __set_name__(self, _owner: type, name: str) -> None:
            self._name = f"__signal_{name}"

        def __get__(self, instance: Any, _owner: type | None = None) -> Any:
            if instance is None:
                return self
            signal = instance.__dict__.get(self._name)
            if signal is None:
                signal = _BoundSignal()
                instance.__dict__[self._name] = signal
            return signal

    class QObject:  # type: ignore[override]
        def __init__(self, parent: Any | None = None) -> None:
            self._parent = parent

    QProcess = Any  # type: ignore[misc,assignment]
    QProcessEnvironment = Any  # type: ignore[misc,assignment]
    QTimer = Any  # type: ignore[misc,assignment]


@dataclass(frozen=True, slots=True)
class ProcessSpec:
    """A shell-free process launch description."""

    program: str
    arguments: tuple[str, ...] = field(default_factory=tuple)
    working_directory: str = ""
    environment: Mapping[str, str] | None = None
    timeout_ms: int = 0

    @classmethod
    def create(
        cls,
        program: str,
        arguments: Sequence[object],
        *,
        working_directory: str = "",
        environment: Mapping[str, object] | None = None,
        timeout_ms: int = 0,
    ) -> "ProcessSpec":
        env = None if environment is None else {str(k): str(v) for k, v in environment.items()}
        return cls(
            str(program),
            tuple(str(item) for item in arguments),
            str(working_directory),
            env,
            max(0, int(timeout_ms)),
        )

    @property
    def args(self) -> list[str]:
        return list(self.arguments)


class ProcessManager(QObject):
    """Own one QProcess and guarantee cleanup, timeout and line framing.

    ``rawStdoutLine`` is for parsers only and may contain extractor JSON.
    User-visible logging must consume ``stdoutLine``, ``stderrLine`` or
    ``logLine``, all of which have already been redacted.
    """

    started = Signal()
    stateChanged = Signal(str)
    rawStdoutLine = Signal(str)
    rawStderrLine = Signal(str)
    stdoutLine = Signal(str)
    stderrLine = Signal(str)
    logLine = Signal(str, str)  # level/source, sanitized text
    finished = Signal(int, int)
    failedToStart = Signal(str)
    timedOut = Signal()
    stopRequested = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process: Any | None = None
        self._timeout_timer: Any | None = None
        self._kill_timer: Any | None = None
        self._stdout_buffer = ""
        self._stderr_buffer = ""
        self._reset_decoders()
        self._stop_reason = ""
        self._last_spec: ProcessSpec | None = None

        if QT_AVAILABLE:
            self._process = QProcess(self)
            self._process.setProcessChannelMode(QProcess.SeparateChannels)
            self._process.started.connect(self._on_started)
            self._process.readyReadStandardOutput.connect(self._read_stdout)
            self._process.readyReadStandardError.connect(self._read_stderr)
            self._process.finished.connect(self._on_finished)
            self._process.errorOccurred.connect(self._on_error)

            self._timeout_timer = QTimer(self)
            self._timeout_timer.setSingleShot(True)
            self._timeout_timer.timeout.connect(self._on_timeout)
            self._kill_timer = QTimer(self)
            self._kill_timer.setSingleShot(True)
            self._kill_timer.timeout.connect(self._kill_if_running)

    @property
    def last_spec(self) -> ProcessSpec | None:
        return self._last_spec

    @property
    def stop_reason(self) -> str:
        return self._stop_reason

    @property
    def is_running(self) -> bool:
        if not QT_AVAILABLE or self._process is None:
            return False
        return self._process.state() != QProcess.NotRunning

    @property
    def process_id(self) -> int:
        if not self.is_running or self._process is None:
            return 0
        return int(self._process.processId())

    def start(
        self,
        program: str,
        arguments: Sequence[object],
        *,
        working_directory: str = "",
        environment: Mapping[str, object] | None = None,
        timeout_ms: int = 0,
    ) -> None:
        self.start_spec(
            ProcessSpec.create(
                program,
                arguments,
                working_directory=working_directory,
                environment=environment,
                timeout_ms=timeout_ms,
            )
        )

    def start_spec(self, spec: ProcessSpec) -> None:
        if not QT_AVAILABLE or self._process is None:
            raise RuntimeError("PySide6 is required to start external processes")
        if self.is_running:
            raise RuntimeError("A process is already running")
        _validate_spec(spec)

        self._last_spec = spec
        self._stdout_buffer = ""
        self._stderr_buffer = ""
        self._reset_decoders()
        self._stop_reason = ""
        if self._kill_timer is not None:
            self._kill_timer.stop()
        if self._timeout_timer is not None:
            self._timeout_timer.stop()

        self._process.setProgram(spec.program)
        self._process.setArguments(list(spec.arguments))
        self._process.setWorkingDirectory(spec.working_directory or "")
        if spec.environment is None:
            self._process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
        else:
            process_environment = QProcessEnvironment.systemEnvironment()
            for name, value in spec.environment.items():
                process_environment.insert(name, value)
            self._process.setProcessEnvironment(process_environment)

        self.stateChanged.emit("starting")
        self._process.start()
        if spec.timeout_ms > 0 and self._timeout_timer is not None:
            self._timeout_timer.start(spec.timeout_ms)

    def request_stop(self, reason: str = "cancelled", grace_ms: int = 2500) -> bool:
        if not self.is_running or self._process is None:
            return False
        self._stop_reason = str(reason or "cancelled")
        self.stopRequested.emit(self._stop_reason)
        self.stateChanged.emit("stopping")
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
        self._process.terminate()
        if self._kill_timer is not None:
            self._kill_timer.start(max(0, int(grace_ms)))
        return True

    def terminate(self, reason: str = "cancelled") -> bool:
        return self.request_stop(reason)

    def kill(self, reason: str = "cancelled") -> bool:
        if not self.is_running or self._process is None:
            return False
        self._stop_reason = str(reason or "cancelled")
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
        self._process.kill()
        return True

    def close(self, wait_ms: int = 1500) -> None:
        """Stop the child during application shutdown; no orphan is left."""

        if not self.is_running or self._process is None:
            return
        self._stop_reason = self._stop_reason or "shutdown"
        self._process.terminate()
        if not self._process.waitForFinished(max(0, int(wait_ms))):
            self._process.kill()
            self._process.waitForFinished(1000)

    def _on_started(self) -> None:
        self.stateChanged.emit("running")
        self.started.emit()

    def _read_stdout(self) -> None:
        if self._process is None:
            return
        data = self._stdout_decoder.decode(bytes(self._process.readAllStandardOutput()))
        self._stdout_buffer = self._consume_lines(
            self._stdout_buffer + data, "stdout"
        )

    def _read_stderr(self) -> None:
        if self._process is None:
            return
        data = self._stderr_decoder.decode(bytes(self._process.readAllStandardError()))
        self._stderr_buffer = self._consume_lines(
            self._stderr_buffer + data, "stderr"
        )

    def _reset_decoders(self) -> None:
        # Keep multibyte sequences across QProcess chunks. Unexpected bytes are
        # shown as escapes, retaining diagnostics rather than silently dropping.
        self._stdout_decoder = codecs.getincrementaldecoder('utf-8')(errors='backslashreplace')
        self._stderr_decoder = codecs.getincrementaldecoder('utf-8')(errors='backslashreplace')

    def _consume_lines(self, buffer: str, channel: str) -> str:
        normalized = buffer.replace("\r\n", "\n").replace("\r", "\n")
        parts = normalized.split("\n")
        for line in parts[:-1]:
            self._emit_line(channel, line)
        return parts[-1]

    def _emit_line(self, channel: str, line: str) -> None:
        if channel == "stdout":
            self.rawStdoutLine.emit(line)
        else:
            self.rawStderrLine.emit(line)
        safe = sanitize_log_line(line)
        if channel == "stdout":
            self.stdoutLine.emit(safe)
            self.logLine.emit("normal", safe)
        else:
            self.stderrLine.emit(safe)
            self.logLine.emit("detail", safe)

    def _flush_partial_lines(self) -> None:
        if self._stdout_buffer:
            self._emit_line("stdout", self._stdout_buffer)
            self._stdout_buffer = ""
        if self._stderr_buffer:
            self._emit_line("stderr", self._stderr_buffer)
            self._stderr_buffer = ""

    def _on_finished(self, exit_code: int, exit_status: Any) -> None:
        self._read_stdout()
        self._read_stderr()
        self._stdout_buffer = self._consume_lines(self._stdout_buffer + self._stdout_decoder.decode(b'', final=True), 'stdout')
        self._stderr_buffer = self._consume_lines(self._stderr_buffer + self._stderr_decoder.decode(b'', final=True), 'stderr')
        self._flush_partial_lines()
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
        if self._kill_timer is not None:
            self._kill_timer.stop()
        self.stateChanged.emit("not_running")
        try:
            numeric_status = int(exit_status)
        except (TypeError, ValueError):
            numeric_status = 0
        self.finished.emit(int(exit_code), numeric_status)

    def _on_error(self, process_error: Any) -> None:
        if self._process is None:
            return
        # FailedToStart has no useful finished signal on some Qt versions.
        failed_to_start = getattr(QProcess, "FailedToStart", None)
        if process_error == failed_to_start:
            message = self._process.errorString() or "Failed to start process"
            self.stateChanged.emit("not_running")
            self.failedToStart.emit(sanitize_log_line(message))

    def _on_timeout(self) -> None:
        if not self.is_running:
            return
        self._stop_reason = "timeout"
        self.timedOut.emit()
        self.request_stop("timeout", grace_ms=1000)

    def _kill_if_running(self) -> None:
        if self.is_running and self._process is not None:
            self._process.kill()

    def __del__(self) -> None:  # pragma: no cover - defensive shutdown path
        try:
            self.close(wait_ms=100)
        except (RuntimeError, AttributeError):
            pass


def _validate_spec(spec: ProcessSpec) -> None:
    if not spec.program.strip():
        raise ValueError("Process program cannot be empty")
    if "\x00" in spec.program:
        raise ValueError("Process program contains a NUL character")
    for argument in spec.arguments:
        if "\x00" in argument:
            raise ValueError("Process argument contains a NUL character")
    for name, value in (spec.environment or {}).items():
        if not name or "=" in name or "\x00" in name or "\x00" in value:
            raise ValueError("Invalid process environment entry")


__all__ = ["ProcessManager", "ProcessSpec", "QT_AVAILABLE"]
