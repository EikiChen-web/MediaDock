"""Source-only observation: timings/counts/stacks; never changes product decisions."""
from collections import defaultdict, deque
import functools
import json
import os
from pathlib import Path
import sys
from threading import Event, Lock, Thread, get_ident
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mediadock.ui.backend import AppBackend
from mediadock.services.bt_engine import BtEngine
from mediadock.services.task_queue import TaskQueue
from mediadock.services.database import Database
from mediadock.ui.task_model import TaskListModel
from PySide6.QtCore import QObject, QPointF, QTimer, Qt
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem


def main():
    work = Path(os.environ['RC8_PROFILE_ROOT']).resolve(strict=True)
    if not work.is_relative_to(ROOT / '.cache/btux'):
        raise ValueError('Owned observation root required')
    times = defaultdict(lambda: deque(maxlen=8192))
    counts = defaultdict(int)
    stacks = deque(maxlen=32)
    mutex = Lock()
    stopped = Event()
    owner = get_ident()
    beat = [time.monotonic()]
    pending_peak = 0
    qml_states = deque(maxlen=128)
    qml_tasks = deque(maxlen=128)
    qml_roots = []
    original_load = QQmlApplicationEngine.load
    def loaded(engine, *args, **kwargs):
        result = original_load(engine, *args, **kwargs)
        qml_roots[:] = engine.rootObjects()
        return result
    QQmlApplicationEngine.load = loaded
    def record(name, elapsed):
        with mutex:
            counts[name] += 1
            times[name].append(round(elapsed * 1000, 3))
    def wrap(cls, name):
        original = getattr(cls, name)
        @functools.wraps(original)
        def observed(*args, **kwargs):
            start = time.monotonic()
            try:
                return original(*args, **kwargs)
            finally:
                if get_ident() == owner:
                    record(cls.__name__ + '.' + name, time.monotonic() - start)
        setattr(cls, name, observed)
    for cls, names in ((AppBackend, ('_apply_queue_event', 'openTaskSettings', 'closeTaskSettings',
                                  '_apply_task_trackers', '_refresh_task_trackers', '_request_state_update', 'requestExit', '_poll_exit')),
                       (BtEngine, ('_apply', 'tracker_snapshot')),
                       (TaskQueue, ('update_bt', 'update_progress')),
                       (Database, ('upsert_task',)),
                       (TaskListModel, ('reset_tasks', 'apply_event'))):
        for name in names:
            wrap(cls, name)
    original = AppBackend.__init__
    def opened(self, *args, **kwargs):
        original(self, *args, **kwargs)
        timer = QTimer(self)
        timer.setInterval(100)
        previous_qml = None
        previous_tasks = None
        def tick():
            nonlocal previous_qml, previous_tasks
            now = time.monotonic()
            record('event_loop_lateness', max(0, now - beat[0] - .1))
            beat[0] = now
            dialog = next((item for window in qml_roots if not self._exit_prepared
                           and (item := window.findChild(QObject, 'taskSettingsDialog')) is not None), None)
            if dialog is not None:
                tabs = dialog.findChild(QObject, 'taskSettingsTabs')
                panel = dialog.findChild(QObject, 'btTrackersPanel')
                state = {'visible': dialog.property('visible'), 'generation': dialog.property('generation'),
                         'tab': tabs.property('currentIndex') if tabs else None,
                         'panel_active': panel.property('active') if panel else None,
                         'backend_visible': self._task_tracker_visible,
                         'rows': self.taskTrackerModel.rowCount()}
                if state != previous_qml:
                    with mutex:
                        qml_states.append({'at': now, **state})
                    previous_qml = state
            if not self._exit_prepared and qml_roots:
                root = qml_roots[0]
                view = root.findChild(QObject, 'btTaskList')
                content = view.property('contentItem') if view else None
                delegates = ([item for item in content.childItems()
                              if item.objectName() == 'taskDelegate']
                             if isinstance(content, QQuickItem) else [])
                state = {'bt_scroll': view.property('contentY') if view else None,
                         'bt_height': view.property('height') if view else None,
                         'model_ids': [self.btTaskModel.data(self.btTaskModel.index(index),
                                       TaskListModel.TaskIdRole)
                                       for index in range(self.btTaskModel.rowCount())],
                         'delegates': []}
                for item in delegates:
                    position = item.mapToScene(QPointF(0, 0))
                    state['delegates'].append({'id': item.property('taskId'), 'queue': item.property('queueKind'),
                        'y': item.y(), 'visible': item.isVisible(), 'width': item.width(), 'height': item.height(),
                        'opacity': item.opacity(), 'scene': [position.x(), position.y()]})
                if state != previous_tasks:
                    with mutex:
                        qml_tasks.append({'at': now, **state})
                    previous_tasks = state
        timer.timeout.connect(tick)
        timer.start()
        self._rc8_observation_timer = timer
        for kind, model in (('bt', self.btTaskModel), ('http', self.httpTaskModel), ('video', self.videoTaskModel)):
            for signal in ('modelReset', 'dataChanged', 'rowsInserted', 'rowsRemoved'):
                getattr(model, signal).connect(lambda *args, key=kind + '.' + signal: record(key, 0))
        self.stateChanged.connect(lambda: record('global_state_signal', 0))
        self.taskSettingsChanged.connect(lambda: record('task_settings_signal', 0))
        self.taskTrackersChanged.connect(lambda: record('task_trackers_signal', 0))
        for signal in ('modelReset', 'dataChanged', 'rowsInserted', 'rowsRemoved', 'rowsMoved'):
            getattr(self.taskTrackerModel, signal).connect(lambda *args, key='tracker.' + signal: record(key, 0))
        self.queueEvent.connect(lambda *args: record('queue_event_posted', 0), Qt.ConnectionType.DirectConnection)
    AppBackend.__init__ = opened
    def observe():
        nonlocal pending_peak
        last_capture = 0
        while not stopped.wait(.1):
            now = time.monotonic()
            if now - beat[0] > .5 and now - last_capture > 1:
                frame = sys._current_frames().get(owner)
                trace = []
                while frame and len(trace) < 20:
                    trace.append({'file': Path(frame.f_code.co_filename).name,
                                  'function': frame.f_code.co_name, 'line': frame.f_lineno})
                    frame = frame.f_back
                with mutex:
                    stacks.append({'stalled_ms': round((now - beat[0]) * 1000), 'stack': trace})
                last_capture = now
            with mutex:
                pending = max(0, counts['queue_event_posted'] - counts['AppBackend._apply_queue_event'])
                pending_peak = max(pending_peak, pending)
                value = {'lane': 'SOURCE_GUI_WITH_PACKAGED_HOST_OBSERVATION',
                         'counts': dict(counts), 'timings_ms': {k: list(v) for k, v in times.items()},
                         'queue_event_pending': pending, 'queue_event_pending_peak': pending_peak,
                         'qml_states': list(qml_states),
                         'qml_tasks': list(qml_tasks),
                         'blocked_stacks': list(stacks)}
            # Unique observation file, bounded to the latest sample set. No values/URLs/locals.
            (work / 'profile.json').write_text(json.dumps(value), encoding='utf-8')
    observer = Thread(target=observe, daemon=True, name='rc8-observation')
    observer.start()
    try:
        from mediadock.main import main as product_main
        return product_main()
    finally:
        stopped.set()
        observer.join(2)


if __name__ == '__main__':
    raise SystemExit(main())
