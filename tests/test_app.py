from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import mediadock.app as app_module


def test_windows_uses_system_cjk_font_without_private_registration(
    tmp_path, monkeypatch
) -> None:
    fonts = tmp_path / "Fonts"
    fonts.mkdir()
    (fonts / "msyh.ttc").write_bytes(b"font fixture")
    monkeypatch.setenv("WINDIR", str(tmp_path))
    monkeypatch.setattr(app_module.sys, "platform", "win32")

    add_application_font = Mock(return_value=7)
    application_font_families = Mock(return_value=["Microsoft YaHei UI"])
    monkeypatch.setattr(
        app_module,
        "QFontDatabase",
        SimpleNamespace(
            addApplicationFont=add_application_font,
            applicationFontFamilies=application_font_families,
        ),
    )
    system_font = object()
    make_font = Mock(return_value=system_font)
    monkeypatch.setattr(app_module, "QFont", make_font)
    qt_app = Mock()

    app_module._configure_ui_font(qt_app)

    add_application_font.assert_not_called()
    application_font_families.assert_not_called()
    make_font.assert_called_once_with("Microsoft YaHei UI", 10)
    qt_app.setFont.assert_called_once_with(system_font)


@pytest.mark.parametrize('failure', ['construct', 'finish', 'save'])
def test_optional_metrics_failure_preserves_normal_application_cleanup(monkeypatch, capsys, tmp_path, failure):
    import mediadock.services.gui_metrics as metrics_module

    qt_app = Mock()
    qt_app.exec.return_value = 0
    engine = Mock()
    engine.rootObjects.return_value = [Mock()]
    backend = Mock()
    metrics = Mock()
    constructor = Mock(return_value=metrics)
    if failure == 'construct':
        constructor.side_effect = RuntimeError('PRIVATE_METRICS_CONTEXT')
    else:
        getattr(metrics, failure).side_effect = RuntimeError('PRIVATE_METRICS_CONTEXT')
    monkeypatch.setenv('MEDIADOCK_UI_METRICS', '1')
    monkeypatch.setenv('MEDIADOCK_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(app_module, 'QApplication', Mock(return_value=qt_app))
    monkeypatch.setattr(app_module, 'QQmlApplicationEngine', Mock(return_value=engine))
    monkeypatch.setattr(app_module, 'AppBackend', Mock(return_value=backend))
    monkeypatch.setattr(app_module, '_configure_ui_font', Mock())
    disposed = Mock()
    monkeypatch.setattr(app_module, 'dispose_qml_engine', disposed)
    monkeypatch.setattr(metrics_module, 'GuiMetrics', constructor)

    assert app_module.run_application(['MediaDock']) == 0
    qt_app.exec.assert_called_once()
    backend.prepareExit.assert_called_once()
    disposed.assert_called_once_with(engine)
    if failure != 'save':
        metrics.save.assert_not_called()
    error = capsys.readouterr().err
    assert 'RuntimeError' in error and 'PRIVATE_METRICS_CONTEXT' not in error
