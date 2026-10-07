from __future__ import annotations

import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QMetaObject,
    QObject,
    QPointF,
    QUrl,
    Qt,
)
from PySide6.QtGui import QColor
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def settle(qapp: QApplication) -> None:
    for _ in range(8):
        qapp.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTest.qWait(5)


def load_probe(qapp: QApplication) -> tuple[QQmlApplicationEngine, QObject]:
    engine = QQmlApplicationEngine()
    fixture = Path(__file__).parent / "qml" / "ComboBoxProbe.qml"
    engine.load(QUrl.fromLocalFile(str(fixture)))
    settle(qapp)
    roots = engine.rootObjects()
    assert roots, "ComboBoxProbe.qml did not load"
    return engine, roots[0]


def _color(value: object) -> QColor:
    color = value if isinstance(value, QColor) else QColor(str(value))
    assert color.isValid(), value
    return color


def _visual_children(parent: QQuickItem, name: str) -> list[QQuickItem]:
    matches: list[QQuickItem] = []
    for child in parent.childItems():
        if child.objectName() == name:
            matches.append(child)
        matches.extend(_visual_children(child, name))
    return matches


def _contrast_ratio(foreground: QColor, background: QColor) -> float:
    def relative_luminance(color: QColor) -> float:
        channels = []
        for value in (color.redF(), color.greenF(), color.blueF()):
            channels.append(
                value / 12.92
                if value <= 0.04045
                else ((value + 0.055) / 1.055) ** 2.4
            )
        return (
            0.2126 * channels[0]
            + 0.7152 * channels[1]
            + 0.0722 * channels[2]
        )

    lighter, darker = sorted(
        (relative_luminance(foreground), relative_luminance(background)),
        reverse=True,
    )
    return (lighter + 0.05) / (darker + 0.05)


def _item_part(item: QQuickItem, name: str) -> QQuickItem:
    matches = _visual_children(item, name)
    assert len(matches) == 1, (name, [match.objectName() for match in matches])
    return matches[0]


def test_themed_combo_box_states_have_paired_light_and_dark_tokens(
    qapp: QApplication,
) -> None:
    engine, root = load_probe(qapp)
    try:
        combo = root.findChild(QObject, "probeCombo")
        assert combo is not None
        popup = root.property("popupObject")
        assert isinstance(popup, QObject)
        popup_content = root.property("popupContentObject")
        assert isinstance(popup_content, QObject)
        indicator = root.property("indicatorObject")
        assert isinstance(indicator, QObject)
        popup_background = root.property("popupBackgroundObject")
        assert isinstance(popup_background, QObject)
        content = root.property("contentObject")
        assert isinstance(content, QObject)

        for dark in (False, True):
            root.setProperty("dark", dark)
            settle(qapp)
            theme = combo.property("theme")
            assert isinstance(theme, QObject)
            normal_background = _color(theme.property("comboPopupBackground"))
            normal_text = _color(theme.property("comboItemText"))
            hover_background = _color(theme.property("comboHoverBackground"))
            hover_text = _color(theme.property("comboHoverText"))
            selected_background = _color(theme.property("comboSelectedBackground"))
            selected_text = _color(theme.property("comboSelectedText"))
            current_hover_background = _color(
                theme.property("comboCurrentHoveredBackground")
            )
            current_hover_text = _color(theme.property("comboCurrentHoveredText"))
            disabled_background = _color(theme.property("comboDisabledBackground"))
            disabled_text = _color(theme.property("comboDisabledText"))

            assert normal_background != normal_text
            assert hover_background != hover_text
            assert selected_background != selected_text
            assert current_hover_background != current_hover_text
            assert disabled_background != disabled_text
            assert selected_background != hover_background
            assert current_hover_background != selected_background

            for foreground, background in (
                (normal_text, normal_background),
                (hover_text, hover_background),
                (selected_text, selected_background),
                (current_hover_text, current_hover_background),
                (disabled_text, disabled_background),
            ):
                assert _contrast_ratio(foreground, background) >= 3.0

            assert _color(indicator.property("indicatorColor")) == _color(
                theme.property("comboIndicator")
            )

            assert QMetaObject.invokeMethod(popup, "open", Qt.DirectConnection)
            settle(qapp)
            assert popup.property("visible") is True
            assert isinstance(popup_content, QQuickItem)
            assert popup_content.property("clip") is True
            assert popup_content.property("count") == 3
            assert popup.property("width") >= combo.property("width")
            assert _color(popup_background.property("color")) == normal_background
            assert _color(root.property("popupBorderColor")) == _color(
                theme.property("comboPopupBorder")
            )
            delegates = _visual_children(popup_content, "comboDelegate")
            assert len(delegates) >= 3
            selected = [item for item in delegates if item.property("currentItem")]
            assert len(selected) == 1
            selected_item = selected[0]
            selected_background_item = _item_part(
                selected_item, "comboItemBackground"
            )
            selected_text_item = _item_part(selected_item, "comboItemText")
            if selected_item.property("hovered"):
                assert _color(selected_background_item.property("color")) == current_hover_background
                assert _color(selected_text_item.property("color")) == current_hover_text
            else:
                assert _color(selected_background_item.property("color")) == selected_background
                assert _color(selected_text_item.property("color")) == selected_text

            normal_item = delegates[2]
            assert normal_item.property("currentItem") is False
            assert normal_item.property("hovered") is False
            assert normal_item.property("highlightedItem") is False
            assert _color(_item_part(normal_item, "comboItemBackground").property("color")) == normal_background
            assert _color(_item_part(normal_item, "comboItemText").property("color")) == normal_text

            first = delegates[0]
            assert first.property("currentItem") is False
            first_point = first.mapToItem(
                None, QPointF(first.width() / 2, first.height() / 2)
            )
            QTest.mouseMove(popup_content.window(), first_point.toPoint())
            settle(qapp)
            assert first.property("hovered") is True
            assert first.property("highlightedItem") is True
            assert _color(_item_part(first, "comboItemBackground").property("color")) == hover_background
            assert _color(_item_part(first, "comboItemText").property("color")) == hover_text

            selected_point = selected_item.mapToItem(
                None, QPointF(selected_item.width() / 2, selected_item.height() / 2)
            )
            QTest.mouseMove(popup_content.window(), selected_point.toPoint())
            settle(qapp)
            assert selected_item.property("hovered") is True
            assert _color(selected_background_item.property("color")) == current_hover_background
            assert _color(selected_text_item.property("color")) == current_hover_text

            popup.close()
            settle(qapp)
            assert popup.property("visible") is False
            assert indicator.property("visible") is True

            combo.setProperty("enabled", False)
            settle(qapp)
            assert indicator.property("visible") is True
            assert indicator.property("opacity") > 0
            assert _color(indicator.property("indicatorColor")) == disabled_text
            assert _color(_item_part(combo, "comboBackground").property("color")) == disabled_background
            assert _color(_item_part(combo, "comboSelectedText").property("color")) == disabled_text
            combo.setProperty("enabled", True)
            settle(qapp)
    finally:
        engine.deleteLater()
        settle(qapp)


def test_application_combo_boxes_use_one_shared_component() -> None:
    root = Path(__file__).parents[1] / "src" / "mediadock" / "qml"
    expected = {
        root / "Main.qml": 4,
        root / "components" / "SettingsDialog.qml": 9,
        root / "components" / "ToolUpdatesPage.qml": 2,
    }
    for path, count in expected.items():
        source = path.read_text(encoding="utf-8")
        assert re.search(r"(?<!Themed)\bComboBox\s*\{", source) is None, path
        assert source.count("ThemedComboBox {") == count, path


def test_themed_combo_box_preserves_popup_selection(qapp: QApplication) -> None:
    engine, root = load_probe(qapp)
    try:
        combo = root.findChild(QObject, "probeCombo")
        assert combo is not None
        popup = root.property("popupObject")
        popup_content = root.property("popupContentObject")
        assert isinstance(popup, QObject)
        assert isinstance(popup_content, QQuickItem)
        assert QMetaObject.invokeMethod(popup, "open", Qt.DirectConnection)
        settle(qapp)
        delegates = _visual_children(popup_content, "comboDelegate")
        target = delegates[2]
        point = target.mapToItem(
            None, QPointF(target.width() / 2, target.height() / 2)
        )
        QTest.mouseClick(
            popup_content.window(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point.toPoint()
        )
        settle(qapp)
        assert combo.property("currentIndex") == 2
        assert popup.property("visible") is False
    finally:
        engine.deleteLater()
        settle(qapp)


def test_closed_text_uses_available_width_without_double_indicator_padding(
    qapp: QApplication,
) -> None:
    engine, root = load_probe(qapp)
    try:
        combo = root.findChild(QObject, "probeCombo")
        content = root.property("contentObject")
        indicator = root.property("indicatorObject")
        assert combo is not None
        assert isinstance(content, QObject)
        assert isinstance(indicator, QObject)

        for dark in (False, True):
            root.setProperty("dark", dark)
            for width, text in (
                (108, "MKV"),
                (108, "自动"),
                (150, "原始最高"),
            ):
                root.setProperty("comboWidth", width)
                root.setProperty("comboModel", [text])
                root.setProperty("selectedIndex", 0)
                settle(qapp)
                assert combo.property("currentText") == text
                assert combo.property("displayText") == text
                assert content.property("text") == text
                assert content.property("truncated") is False
                assert content.property("width") == combo.property("availableWidth")
                text_available_width = content.property("width") - content.property("leftPadding") - content.property("rightPadding")
                assert content.property("contentWidth") <= text_available_width
                assert indicator.property("x") + indicator.property("width") <= combo.property("width")

            root.setProperty("comboWidth", 108)
            root.setProperty(
                "comboModel", ["这是一个故意很长的字符串，用于确认省略仍然有效"]
            )
            root.setProperty("selectedIndex", 0)
            settle(qapp)
            assert content.property("truncated") is True
            assert indicator.property("x") >= content.property("width")
    finally:
        engine.deleteLater()
        settle(qapp)
