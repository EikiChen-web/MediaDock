"""Owner-thread Tracker rows: stable identity, incremental roles, virtual view."""
from copy import deepcopy

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Signal, Slot


class BtTrackerModel(QAbstractListModel):
    changed = Signal()
    ROW = Qt.ItemDataRole.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._original = []
        self._sorted = False

    def roleNames(self):
        return {self.ROW: b"tracker"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and 0 <= index.row() < len(self._rows) and role == self.ROW:
            return dict(self._rows[index.row()])
        return None

    @Slot(str, result=int)
    def indexForId(self, identity):
        return next((i for i, row in enumerate(self._rows) if row["id"] == identity), -1)

    @Slot(int, result="QVariantMap")
    def rowAt(self, index):
        return dict(self._rows[index]) if 0 <= index < len(self._rows) else {}

    @Slot(bool)
    def setSorted(self, value):
        if self._sorted != value:
            self._sorted = value
            self.update(self._original)

    def update(self, rows):
        self._original = deepcopy(rows)
        desired = sorted(rows, key=lambda row: (row["label"].casefold(), row["id"])) if self._sorted else rows
        identities = [row["id"] for row in desired]
        if len(set(identities)) != len(identities):
            raise ValueError("Duplicate Tracker identity")
        wanted = set(identities)
        structural = False
        for i in range(len(self._rows) - 1, -1, -1):
            if self._rows[i]["id"] not in wanted:
                self.beginRemoveRows(QModelIndex(), i, i)
                del self._rows[i]
                self.endRemoveRows()
                structural = True
        for i, row in enumerate(desired):
            prior = self.indexForId(row["id"])
            if prior < 0:
                self.beginInsertRows(QModelIndex(), i, i)
                self._rows.insert(i, dict(row))
                self.endInsertRows()
                structural = True
            elif prior != i:
                self.beginMoveRows(QModelIndex(), prior, prior, QModelIndex(), i if prior > i else i + 1)
                self._rows.insert(i, self._rows.pop(prior))
                self.endMoveRows()
                structural = True
            if self._rows[i] != row:
                self._rows[i] = dict(row)
                self.dataChanged.emit(self.index(i), self.index(i), [self.ROW])
        if structural:
            self.changed.emit()
