"""Opt-in bounded, value-free GUI observations for source and packaged QA.

No product methods are patched, and no decisions, task URLs, file paths,
titles, credentials or diagnostic JSON are collected. Disk output occurs
after the GUI event loop has ended, under its explicit isolated data root.
"""
from collections import deque
import json
from pathlib import Path
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QPointF, QTimer


class GuiMetrics(QObject):
    def __init__(self, backend, window, app):
        super().__init__(backend)
        self.window, self.app = window, app
        self.data = Path(backend._data_dir)
        self.models = {}
        self.lateness = deque(maxlen=8192)
        self.layouts = deque(maxlen=128)
        self.errors = deque(maxlen=8)
        self.observer_max_ms = 0
        self.lifetime_lateness_max_ms = 0
        self.lifetime_late_ticks = {'over_100_ms': 0, 'over_500_ms': 0}
        self.ticks = 0
        self.previous = self.started = time.monotonic()
        self.last_layout = None
        for label, model in {
            **backend._workspace_models, 'trackers': backend.taskTrackerModel,
            'managed_files': backend.btController.managedFileModel,
        }.items():
            count = self.models[label] = {'resets': 0, 'data_changes': 0, 'changed_rows': 0,
                'rows_inserted': 0, 'rows_removed': 0, 'peak_rows': model.rowCount()}
            model.modelReset.connect(lambda c=count, m=model: self._reset(c, m))
            model.dataChanged.connect(lambda top, bottom, roles, c=count: self._changed(c, top, bottom))
            model.rowsInserted.connect(lambda parent, first, last, c=count, m=model: self._rows(c, m, 'rows_inserted', first, last))
            model.rowsRemoved.connect(lambda parent, first, last, c=count: self._rows(c, None, 'rows_removed', first, last))
        self.timer = QTimer(self); self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick); self.timer.start()

    @staticmethod
    def _reset(count, model):
        count['resets'] += 1; count['peak_rows'] = max(count['peak_rows'], model.rowCount())

    @staticmethod
    def _changed(count, top, bottom):
        count['data_changes'] += 1
        count['changed_rows'] += max(0, bottom.row() - top.row() + 1)

    @staticmethod
    def _rows(count, model, key, first, last):
        count[key] += max(0, last - first + 1)
        if model is not None:
            count['peak_rows'] = max(count['peak_rows'], model.rowCount())

    def geometry(self):
        values = {'window': [self.window.width(), self.window.height()],
                  'dpr': self.window.devicePixelRatio()}
        for name in ('videoInputArea', 'httpInputArea', 'btInputArea',
                     'videoTaskList', 'httpTaskList', 'btTaskList', 'btImportWindow', 'btFilesWindow'):
            item = self.window.findChild(QObject, name)
            if item is None:
                continue
            record = {'visible': bool(item.property('visible')), 'width': item.property('width'),
                      'height': item.property('height')}
            if hasattr(item, 'mapToScene'):
                record['y'] = item.mapToScene(QPointF(0, 0)).y()
            if name.endswith('TaskList'):
                record['view'] = item.property('viewMode')
                content = item.property('contentItem')
                if content is not None:
                    offset, height = item.property('contentY'), item.property('height')
                    record['whole_visible_rows'] = sum(child.objectName() == 'taskDelegate'
                        and child.y() >= offset and child.y() + child.height() <= offset + height
                        for child in content.childItems())
            values[name] = record
        return values

    def observe_geometry(self):
        try:
            layout = self.geometry()
            if layout != self.last_layout:
                self.layouts.append(layout); self.last_layout = layout
        except (RuntimeError, TypeError, ValueError) as error:
            # The observer must never prevent normal UI operation or shutdown.
            # Failed observations are explicit gate failures, not hidden PASS.
            self.errors.append(type(error).__name__)

    def tick(self):
        started = time.monotonic()
        now = time.monotonic(); self.ticks += 1
        lateness = round(max(0, now - self.previous - .1) * 1000, 3)
        self.lateness.append(lateness); self.previous = now
        self.lifetime_lateness_max_ms = max(self.lifetime_lateness_max_ms, lateness)
        self.lifetime_late_ticks['over_100_ms'] += lateness > 100
        self.lifetime_late_ticks['over_500_ms'] += lateness > 500
        if self.ticks % 5 == 0:
            self.observe_geometry()
        self.observer_max_ms = max(self.observer_max_ms, (time.monotonic() - started) * 1000)

    def finish(self):
        self.timer.stop()
        self.observe_geometry()
        ordered = sorted(self.lateness)
        def p(fraction):
            return ordered[int((len(ordered) - 1) * fraction)] if ordered else None
        self.receipt = {'schema': 2, 'lane': 'PRODUCT_GUI_OBSERVER', 'elapsed_s': time.monotonic() - self.started,
            'event_ticks': self.ticks, 'observer_max_ms': self.observer_max_ms, 'observation_errors': list(self.errors),
            'event_lateness_ms': {'p50': p(.5), 'p95': p(.95), 'p99': p(.99),
                'max': self.lifetime_lateness_max_ms if self.ticks else None,
                'max_scope': 'all_event_ticks', 'late_ticks': self.lifetime_late_ticks,
                'quantile_scope': 'retained_rolling_window', 'retained_samples': len(ordered),
                'dropped_samples': max(0, self.ticks - len(ordered)),
                'first_retained_tick': self.ticks - len(ordered) + 1 if ordered else None,
                'truncated': self.ticks > len(ordered)}, 'models': self.models, 'layouts': list(self.layouts),
            'screens': [{'geometry': [screen.geometry().x(), screen.geometry().y(), screen.geometry().width(), screen.geometry().height()],
                'available': [screen.availableGeometry().x(), screen.availableGeometry().y(), screen.availableGeometry().width(), screen.availableGeometry().height()],
                'dpr': screen.devicePixelRatio(), 'logical_dpi': screen.logicalDotsPerInch()} for screen in self.app.screens()]}

    def save(self):
        # Called after app.exec(), never in a GUI callback or progress update.
        folder = self.data / 'diagnostics'; folder.mkdir(exist_ok=True)
        with (folder / ('gui-metrics-' + uuid4().hex + '.json')).open('x', encoding='utf-8') as output:
            json.dump(self.receipt, output, ensure_ascii=True, separators=(',', ':'))
