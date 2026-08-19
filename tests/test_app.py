from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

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
