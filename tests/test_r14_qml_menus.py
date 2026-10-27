"""Real QML controls in an offscreen component harness, not packaged GUI acceptance."""
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QPointF, QUrl, Qt, Slot
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QSignalSpy, QTest

from mediadock.app import dispose_qml_engine
from test_aria2_ui import backend, qapp, ROOT
from test_bt_tracker_selection_qml import settle
from test_workspace_ui import scene


class Guard(QObject):
    allowed = True

    @Slot(str, str, result=bool)
    def queueContainsTask(self, kind, task_id):
        return self.allowed and task_id == 'r14-task' and kind in {'video', 'http', 'bt'}


@pytest.fixture
def card(qapp, tmp_path):
    harness = tmp_path / 'R14Menu.qml'
    components = QUrl.fromLocalFile(str(ROOT / 'src/mediadock/qml/components')).toString()
    themes = QUrl.fromLocalFile(str(ROOT / 'src/mediadock/qml/themes')).toString()
    harness.write_text('''import QtQuick
import QtQuick.Controls
import "%s"
import "%s"
ApplicationWindow {
 width: 640; height: 480; visible: true
 Theme { id: theme; objectName: "harnessTheme" }
 TaskDelegate { objectName: "testCard"; x: 4; y: 360; width: 632
   theme: theme; taskId: "r14-task"; title: "本轮惰性任务"
   site: "generic"; status: "pending"; progress: 0
   speed: ""; sizeText: ""; eta: ""; resolution: "普通文件"
 }
}''' % (components, themes), encoding='utf-8')
    engine = QQmlApplicationEngine(); warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.load(QUrl.fromLocalFile(str(harness)))
    assert engine.rootObjects(), warnings
    window = engine.rootObjects()[0]
    delegate = window.findChild(QObject, 'testCard')
    guard = Guard(); delegate.setProperty('backend', guard)
    settle(qapp)
    yield window, delegate, warnings
    dispose_qml_engine(engine); settle(qapp)


@pytest.mark.parametrize('kind', ['video', 'http', 'bt'])
@pytest.mark.parametrize('status', ['pending', 'downloading', 'paused', 'completed', 'cancelled', 'failed'])
@pytest.mark.parametrize('dark', [True, False])
def test_menu_state_geometry_colors_hidden_rows_and_identity(card, qapp, kind, status, dark):
    window, delegate, warnings = card
    delegate.setProperty('queueKind', kind); delegate.setProperty('status', status)
    delegate.setProperty('resolution', {'video': '1080p', 'http': '普通文件', 'bt': 'BT / 磁力'}[kind])
    theme = window.findChild(QObject, 'harnessTheme'); theme.setProperty('dark', dark)
    menu = delegate.findChild(QObject, 'taskMoreMenu'); menu.open(); settle(qapp)
    assert menu.property('boundTaskId') == 'r14-task'
    assert 0 <= menu.property('y') <= window.height() - menu.property('height')
    assert menu.property('height') < 400
    cancel = delegate.findChild(QObject, 'taskCancelMenuItem')
    assert cancel.property('visible') == (status in {'pending', 'downloading', 'paused'})
    for name in ['taskCancelMenuItem', 'taskOpenFileButton', 'taskRedownloadButton']:
        item = delegate.findChild(QObject, name)
        if not item.property('visible'): assert item.property('height') == 0
    detail = delegate.findChild(QObject, 'taskDetailsButton')
    for highlighted in [False, True]:
        detail.setProperty('highlighted', highlighted)
        foreground = detail.property('contentItem').property('color')
        background = detail.property('background').property('color')
        assert contrast(foreground, background) >= 4.5
    detail.setProperty('enabled', False)
    assert contrast(detail.property('contentItem').property('color'), detail.property('background').property('color')) >= 3
    detail.setProperty('enabled', True)
    events = QSignalSpy(delegate.detailsRequested)
    detail.triggered.emit(); assert events.count() == 1 and events.at(0)[0] == 'r14-task'
    # A recycled card must not act on the old menu identity.
    delegate.setProperty('taskId', 'other-task'); detail.triggered.emit()
    assert events.count() == 1
    assert not warnings, warnings


def contrast(a, b):
    def light(c):
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in (c.redF(), c.greenF(), c.blueF())]
        return sum(x * y for x, y in zip(linear, [.2126, .7152, .0722]))
    values = sorted([light(a), light(b)])
    return (values[1] + .05) / (values[0] + .05)


def test_menu_keyboard_trigger_and_chinese_delete_escape(card, qapp):
    window, delegate, warnings = card
    menu = delegate.findChild(QObject, 'taskMoreMenu')
    settings = QSignalSpy(delegate.settingsRequested)
    menu.open(); settle(qapp)
    QTest.keyClick(window, Qt.Key_Down); QTest.keyClick(window, Qt.Key_Return); settle(qapp)
    assert settings.count() == 1 and settings.at(0)[0] == 'r14-task'
    menu.open(); settle(qapp)
    remove = delegate.findChild(QObject, 'taskRemoveMenuItem'); remove.triggered.emit(); settle(qapp)
    dialog = delegate.findChild(QObject, 'taskRemoveConfirmation')
    buttons = [o for o in dialog.findChildren(QQuickItem) if o.property('text') in {'删除', '取消'}]
    assert {o.property('text') for o in buttons} == {'删除', '取消'}
    deleted = QSignalSpy(delegate.removeRequested)
    QTest.keyClick(window, Qt.Key_Escape); settle(qapp)
    assert deleted.count() == 0
    menu.close(); menu.open(); settle(qapp); remove.triggered.emit(); settle(qapp)
    dialog.accept(); settle(qapp)
    assert deleted.count() == 1 and deleted.at(0)[0] == 'r14-task'
    assert not warnings, warnings


def test_log_close_is_chinese_and_rejects(backend, qapp):
    engine, window, warnings = scene(backend)
    try:
        dialog = window.findChild(QObject, 'runtimeLogDialog'); dialog.open(); settle(qapp)
        assert any(o.property('text') == '关闭' for o in dialog.findChildren(QQuickItem))
        dialog.reject(); settle(qapp); assert not dialog.property('visible')
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)
