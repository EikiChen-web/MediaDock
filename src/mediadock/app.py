"""Qt application bootstrap."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from mediadock.ui.backend import AppBackend
from mediadock.version import APP_VERSION


def dispose_qml_engine(engine: QQmlApplicationEngine) -> None:
    """Synchronously finish QML deferred deletion while dependencies are alive."""

    engine.deleteLater()
    QCoreApplication.sendPostedEvents(engine, QEvent.Type.DeferredDelete)


def package_root() -> Path:
    return Path(__file__).resolve().parent


def _configure_ui_font(app: QApplication) -> None:
    """Select CJK UI fonts without re-registering an installed Windows TTC."""

    if sys.platform == "win32":
        # The family is already installed and discovered by Qt on supported
        # Windows versions.  Registering msyh.ttc again as an application font
        # corrupts Qt Quick glyph rendering on the D3D11 scene-graph path.
        app.setFont(QFont("Microsoft YaHei UI", 10))
        return

    windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = (
        windows / "Fonts" / "msyh.ttc",
        windows / "Fonts" / "Deng.ttf",
        windows / "Fonts" / "simhei.ttf",
    )
    for candidate in candidates:
        if not candidate.is_file():
            continue
        font_id = QFontDatabase.addApplicationFont(str(candidate))
        families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        if families:
            preferred = "Microsoft YaHei UI" if "Microsoft YaHei UI" in families else families[0]
            app.setFont(QFont(preferred, 10))
            return
    app.setFont(QFont("Segoe UI", 10))


def run_application(
    argv: Sequence[str] | None = None,
    *,
    smoke_test: bool = False,
    screenshot_path: str = "",
) -> int:
    args = list(argv if argv is not None else sys.argv)
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    QQuickStyle.setStyle("Basic")
    app = QApplication(args)
    QCoreApplication.setOrganizationName("MediaDock")
    QCoreApplication.setOrganizationDomain("mediadock.local")
    QCoreApplication.setApplicationName("MediaDock")
    QCoreApplication.setApplicationVersion(APP_VERSION)
    app.setApplicationDisplayName("MediaDock")
    _configure_ui_font(app)

    icon_path = package_root() / "resources" / "icons" / "mediadock.svg"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))

    backend = AppBackend()
    engine = QQmlApplicationEngine()
    engine.warnings.connect(
        lambda warnings: [print(warning.toString(), file=sys.stderr) for warning in warnings]
    )
    engine.setInitialProperties({"backend": backend})
    qml_path = package_root() / "qml" / "Main.qml"
    engine.load(QUrl.fromLocalFile(str(qml_path)))
    if not engine.rootObjects():
        backend.prepareExit()
        dispose_qml_engine(engine)
        return 2

    app.aboutToQuit.connect(backend.prepareExit)
    metrics = None
    if os.environ.get('MEDIADOCK_UI_METRICS') == '1' and os.environ.get('MEDIADOCK_DATA_DIR'):
        try:
            from mediadock.services.gui_metrics import GuiMetrics
            metrics = GuiMetrics(backend, engine.rootObjects()[0], app)
        except Exception as error:
            # Optional QA instrumentation must not break the normal product
            # lifecycle. Missing/invalid receipts fail the measurement gate.
            print('GUI metrics initialization unavailable: ' + type(error).__name__, file=sys.stderr)
    # Used by CI and the packaged-executable launch check.  The complete QML
    # scene is created and allowed to process asynchronous startup signals.
    if screenshot_path:
        def capture_and_quit() -> None:
            window = engine.rootObjects()[0]
            destination = Path(screenshot_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            window.grabWindow().save(str(destination))
            app.quit()

        QTimer.singleShot(1800, capture_and_quit)
    elif smoke_test:
        QTimer.singleShot(1800, app.quit)
    try:
        exit_code = app.exec()
    finally:
        # QQmlContext does not own Python context objects.  Destroy the engine
        # first, while backend/taskModel are still strongly referenced, so QML
        # bindings cannot be reevaluated against a null context during shutdown.
        try:
            backend.prepareExit()
        finally:
            try:
                if metrics is not None:
                    metrics.finish()
            except Exception as error:
                metrics = None
                print('GUI metrics finalization unavailable: ' + type(error).__name__, file=sys.stderr)
            finally:
                dispose_qml_engine(engine)
    if metrics is not None:
        try:
            metrics.save()
        except Exception as error:
            print('GUI metrics output unavailable: ' + type(error).__name__, file=sys.stderr)
    return exit_code


__all__ = ["dispose_qml_engine", "package_root", "run_application"]
