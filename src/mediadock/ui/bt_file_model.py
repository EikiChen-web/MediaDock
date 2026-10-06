"""Virtualized BT files and directory selection, owned by the GUI thread."""
from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Signal, Slot


class BtFileModel(QAbstractListModel):
    selectionChanged = Signal()
    roles = {Qt.UserRole + 1: b"path", Qt.UserRole + 2: b"selected",
             Qt.UserRole + 3: b"bytes", Qt.UserRole + 4: b"directory", Qt.UserRole + 5: b"fileIndex",
             Qt.UserRole + 6: b"progressBytes"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.files = []
        self.choices = []
        self.rows = []
        self.progress = []

    def roleNames(self):
        return self.roles

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        if role == Qt.UserRole + 1:
            return row["path"]
        if role == Qt.UserRole + 2:
            return all(self.choices[i] for i in row["indices"])
        if role == Qt.UserRole + 3:
            return str(sum(self.files[i]["size"] for i in row["indices"]))
        if role == Qt.UserRole + 4:
            return row["directory"]
        if role == Qt.UserRole + 5:
            return -1 if row["directory"] else row["indices"][0]
        if role == Qt.UserRole + 6:
            return str(sum(self.progress[i] if i < len(self.progress) else 0 for i in row["indices"]))
        return None

    def reset(self, files):
        self.beginResetModel()
        self.files = list(files)
        self.progress = []
        self.choices = [0 if f.get("pad") else 4 for f in files]
        directories = {}
        rows = []
        for file in files:
            if file.get("pad"):
                continue
            parts = file["path"].split("/")
            for n in range(1, len(parts)):
                directories.setdefault("/".join(parts[:n]), []).append(file["index"])
            rows.append({"path": file["path"], "indices": [file["index"]], "directory": False})
        rows.extend({"path": path + "/", "indices": indices, "directory": True} for path, indices in directories.items())
        self.rows = sorted(rows, key=lambda row: row["path"])
        self.endResetModel()
        self.selectionChanged.emit()

    @Slot(int, bool)
    def selectRow(self, row, selected):
        if 0 <= row < len(self.rows):
            for index in self.rows[row]["indices"]:
                self.choices[index] = 4 if selected else 0
            self._changed()

    @Slot(bool)
    def selectAll(self, selected):
        self.choices = [4 if selected and not file.get("pad") else 0 for file in self.files]
        self._changed()

    def _changed(self):
        if self.rows:
            self.dataChanged.emit(self.index(0), self.index(len(self.rows) - 1), [Qt.UserRole + 2])
        self.selectionChanged.emit()

    def update_progress(self, values):
        self.progress = list(values)
        if self.rows:
            self.dataChanged.emit(self.index(0), self.index(len(self.rows) - 1), [Qt.UserRole + 6])
