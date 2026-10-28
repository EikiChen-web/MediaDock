"""Actual offscreen QML geometry/selection projection, not laptop acceptance."""
from copy import deepcopy
import pytest
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_transfer import make_bt_task
from test_aria2_ui import backend, qapp
from test_bt_core import metadata
from test_bt_tracker_selection_qml import settle
from test_r14_qml_menus import card
from test_workspace_ui import scene


def test_menu_remaps_after_card_layout_move_without_overlay_resize(card, qapp):
    window, delegate, warnings = card
    window.resize(1366, 768); settle(qapp)
    delegate.setX(600); settle(qapp)
    button = delegate.findChild(QQuickItem, 'taskMoreButton')
    point = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point); settle(qapp)
    menu = delegate.findChild(QObject, 'taskMoreMenu'); panel = menu.property('background')
    assert panel.mapToScene(QPointF(0, 0)).x() + panel.width() >= button.mapToScene(QPointF(0, 0)).x()
    assert not warnings, warnings


@pytest.mark.parametrize('size', [(1366, 768), (900, 600), (1920, 1080)])
@pytest.mark.parametrize('status', ['completed', 'paused', 'downloading'])
@pytest.mark.parametrize('bottom', [True, False])
def test_more_menu_actual_overlay_tracks_button_and_contains_last_item(card, qapp, size, status, bottom):
    window, delegate, warnings = card
    window.resize(*size); delegate.setWidth(size[0] - 8)
    delegate.setY(size[1] - delegate.height() - 2 if bottom else 30)
    delegate.setProperty('status', status); settle(qapp)
    button = delegate.findChild(QQuickItem, 'taskMoreButton')
    position = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position); settle(qapp)
    menu = delegate.findChild(QObject, 'taskMoreMenu')
    assert menu.property('visible')
    panel = menu.property('background'); panel_point = panel.mapToScene(QPointF(0, 0))
    anchor = button.mapToScene(QPointF(0, 0))
    assert panel_point.x() + panel.width() >= anchor.x(), (panel_point.x(), panel.width(), anchor.x())
    assert panel_point.x() <= anchor.x() + button.width()
    assert 0 <= panel_point.y() and panel_point.y() + panel.height() <= size[1]
    for name in ['taskSettingsButton', 'taskDetailsButton', 'taskRemoveMenuItem', 'taskCancelMenuItem']:
        item = delegate.findChild(QQuickItem, name)
        if not item.isVisible(): continue
        point = item.mapToScene(QPointF(0, 0))
        assert panel_point.y() <= point.y()
        assert point.y() + item.height() <= panel_point.y() + panel.height() + 1, name
    QTest.keyClick(window, Qt.Key_Escape); settle(qapp)
    assert not menu.property('visible') and not warnings, warnings


@pytest.mark.parametrize('choices,prefix', [([4, 0], '− '), ([4, 7], '☑ ')])
def test_details_parent_renders_model_tristate_and_preserves_db(backend, qapp, tmp_path, choices, prefix):
    task = backend._queue.enqueue(make_bt_task(metadata(), str(tmp_path), choices, 'loopback'), start=False)
    before = deepcopy(backend._queue.get_task(task['id']))
    engine, window, warnings = scene(backend)
    try:
        for _ in range(2):
            backend.openTaskDetails(task['id']); settle(qapp)
            tree = window.findChild(QQuickItem, 'btDetailsFiles')
            rows = tree.property('contentItem').childItems()
            parent = next(o.property('text') for o in rows if isinstance(o.property('text'), str) and 'folder/  ' in o.property('text'))
            assert parent.startswith(prefix), parent
            window.findChild(QObject, 'btDetailsDialog').close(); settle(qapp)
        assert backend._queue.get_task(task['id']) == before
        assert not warnings, warnings
    finally: dispose_qml_engine(engine)


@pytest.mark.parametrize('status', ['cancelled', 'failed', 'paused', 'pending', 'completed'])
def test_inactive_task_has_no_waiting_for_speed(card, status):
    window, delegate, warnings = card
    delegate.setProperty('status', status)
    assert delegate.findChild(QObject, 'taskSpeedText').property('text') != '速度待更新'
