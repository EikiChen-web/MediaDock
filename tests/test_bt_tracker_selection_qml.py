"""Actual pointer events on Tracker rows, independent of editable text focus."""
from copy import deepcopy

import pytest
from PySide6.QtCore import QObject, QPointF, QUrl, Qt
from PySide6.QtGui import QColor
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_transfer import make_bt_task
from mediadock.models.enums import Theme
from test_aria2_ui import backend, qapp, ROOT
from test_bt_core import metadata


def settle(qapp):
    for _ in range(4):
        qapp.processEvents()
        QTest.qWait(5)


def visual_find(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = visual_find(child, name)
        if found is not None:
            return found
    return None


@pytest.fixture
def tracker_view(backend, qapp, tmp_path, request):
    backend._settings_model.general.theme = getattr(request, "param", Theme.DARK)
    meta = metadata()
    meta.update(private=False, trackers=[{"url": "http://127.0.0.1:8181/announce", "tier": 0},
                                       {"url": "http://127.0.0.1:8182/announce", "tier": 1}])
    task = backend._queue.enqueue(make_bt_task(meta, str(tmp_path), [4, 4], "loopback"))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    window = engine.rootObjects()[0]
    backend.openTaskSettings(task["id"])
    settle(qapp)
    dialog = window.findChild(QObject, "taskSettingsDialog")
    window.findChild(QObject, "taskSettingsTabs").setProperty("currentIndex", 2)
    settle(qapp)
    yield window, dialog, task, warnings
    dialog.close()
    dispose_qml_engine(engine)
    settle(qapp)


def test_full_dialog_gives_tracker_rows_a_complete_hit_area(tracker_view):
    window, dialog, task, warnings = tracker_view
    lists = [o for o in dialog.findChildren(QQuickItem) if o.property("reuseItems")
             and o.property("visible") and o.property("count") == 2]
    assert len(lists) == 1
    assert lists[0].height() >= 120, "Long profile text must not collapse the Tracker hit target"
    assert not warnings


def click(window, item, qapp):
    # QML controls can now belong to an independent owned QQuickWindow.
    assert item is not None and item.isVisible() and item.isEnabled()
    # Keep the engine's existing Python wrapper when the item belongs to it.
    # PySide may invalidate that wrapper when wrapping item.window() again.
    # Only independent BT/Settings windows need a different event target.
    if not window.contentItem().isAncestorOf(item):
        window = item.window() or window
    ancestor = item.parentItem()
    while ancestor is not None:
        content_y = ancestor.property("contentY")
        content_height = ancestor.property("contentHeight")
        if content_y is not None and content_height is not None and content_height > ancestor.height():
            top = item.mapToItem(ancestor, QPointF(0, 0)).y()
            if top < 0:
                ancestor.setProperty("contentY", max(0, content_y + top - 4))
            elif top + item.height() > ancestor.height():
                ancestor.setProperty("contentY", min(content_height - ancestor.height(), content_y + top + item.height() - ancestor.height() + 4))
            settle(qapp)
        ancestor = ancestor.parentItem()
    position = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    target = window
    settings = window.findChild(QObject, "settingsDialog")
    if settings is not None and settings.property("visible"):
        target = settings
    QTest.mouseClick(target, Qt.LeftButton, Qt.NoModifier, position.toPoint())
    settle(qapp)


@pytest.mark.parametrize("tracker_view", [Theme.LIGHT, Theme.DARK], indirect=True)
def test_click_text_selects_identity_highlights_and_crud(tracker_view, backend, qapp):
    window, dialog, task, warnings = tracker_view
    panel = window.findChild(QObject, "btTrackersPanel")
    original = deepcopy(backend.taskTrackers["rows"])
    identity = original[0]["id"]
    # Click on the text editor, which used to consume the row's pointer event.
    text_item = visual_find(window.contentItem(), "trackerRowText_" + identity)
    assert "undefined" not in text_item.property("text")
    assert "最后错误：暂无错误记录" in text_item.property("text")
    click(window, text_item, qapp)
    assert panel.property("selectedTrackerId") == identity
    assert panel.property("validSelection")
    background = visual_find(window.contentItem(), "trackerRowBackground_" + identity)
    assert QColor(background.property("color")) == QColor(window.property("appTheme").property("comboSelectedBackground"))
    assert window.findChild(QObject, "trackerEdit").property("enabled")
    assert window.findChild(QObject, "trackerDelete").property("enabled")
    click(window, window.findChild(QQuickItem, "trackerEdit"), qapp)
    assert window.findChild(QObject, "trackerEditor").property("saveError") == ""
    field = window.findChild(QObject, "trackerInput")
    assert field.property("text") == "http://127.0.0.1:8181/announce"
    field.setProperty("text", "not-a-url")
    before = deepcopy(backend.taskTrackers)
    click(window, window.findChild(QQuickItem, "trackerEditorSave"), qapp)
    assert backend.taskTrackers == before and window.findChild(QObject, "trackerEditor").property("visible")
    assert "未确认保存" in window.findChild(QObject, "trackerEditor").property("saveError")
    field.setProperty("text", "http://127.0.0.1:9191/long/path?token=complete%2F&sig=Exact")
    click(window, window.findChild(QQuickItem, "trackerEditorSave"), qapp)
    assert backend.taskTrackers["revision"] == 1
    assert panel.property("selectedTrackerId") == identity
    assert "complete" not in str(backend.taskTrackers["rows"])
    click(window, window.findChild(QQuickItem, "trackerSort"), qapp)
    assert panel.property("selectedTrackerId") == identity and panel.property("validSelection")
    click(window, window.findChild(QQuickItem, "trackerDelete"), qapp)
    assert panel.property("selectedTrackerId") == ""
    assert not window.findChild(QObject, "trackerEdit").property("enabled")
    click(window, window.findChild(QQuickItem, "trackerRestore"), qapp)
    assert [r["id"] for r in backend.taskTrackers["rows"]] == [r["id"] for r in original]
    click(window, window.findChild(QQuickItem, "trackerAdd"), qapp)
    field.setProperty("text", "http://127.0.0.1:7777/announce")
    click(window, window.findChild(QQuickItem, "trackerEditorSave"), qapp)
    new_id = backend.taskTrackers["rows"][-1]["id"]
    row_item = visual_find(window.contentItem(), "trackerRow_" + new_id)
    tracker_list = window.findChild(QObject, "trackerList")
    tracker_list.setProperty("contentY", row_item.y())
    settle(qapp)
    click(window, row_item, qapp)
    assert panel.property("selectedTrackerId") == new_id
    click(window, window.findChild(QQuickItem, "trackerEdit"), qapp)
    assert field.property("text") == "http://127.0.0.1:7777/announce"
    field.setProperty("text", "http://127.0.0.1:8888/new")
    click(window, window.findChild(QQuickItem, "trackerEditorSave"), qapp)
    click(window, window.findChild(QQuickItem, "trackerDelete"), qapp)
    assert len(backend.taskTrackers["rows"]) == 2
    assert not warnings, warnings


def test_switching_task_closes_old_editor_and_clears_selection(tracker_view, backend, qapp, tmp_path):
    window, dialog, task, warnings = tracker_view
    identity = backend.taskTrackers["rows"][0]["id"]
    click(window, visual_find(window.contentItem(), "trackerRow_" + identity), qapp)
    click(window, window.findChild(QQuickItem, "trackerEdit"), qapp)
    previous = backend.taskSettings
    other = metadata(); other["hashes"] = {"v1": "b" * 40}
    next_task = backend._queue.enqueue(make_bt_task(other, str(tmp_path), [4, 4], "loopback"))
    backend.openTaskSettings(next_task["id"])
    settle(qapp)
    assert dialog.property("taskId") == next_task["id"]
    assert not window.findChild(QObject, "trackerEditor").property("visible")
    assert window.findChild(QObject, "btTrackersPanel").property("selectedTrackerId") == ""
    assert not backend.editTaskTracker(task["id"], previous["generation"], 0, "delete", identity, "")
    assert len(backend._bt_engine.tracker_snapshot(task["id"])["rows"]) == 2


def test_drag_selects_copyable_text_without_losing_tracker_identity(tracker_view, backend, qapp):
    window, dialog, task, warnings = tracker_view
    identity = backend.taskTrackers["rows"][0]["id"]
    item = visual_find(window.contentItem(), "trackerRowText_" + identity)
    start = item.mapToScene(QPointF(3, 8)).toPoint()
    end = item.mapToScene(QPointF(min(190, item.width() - 3), 8)).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(window, end, 50)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
    settle(qapp)
    selected = item.property("selectedText")
    assert selected and selected in item.property("text")
    assert window.findChild(QObject, "btTrackersPanel").property("selectedTrackerId") == identity
    item.copy()
    assert qapp.clipboard().text() == selected
    assert not warnings, warnings
    assert not warnings, warnings
