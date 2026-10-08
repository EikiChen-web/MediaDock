"""A visible tree projection; selection always belongs to native file indexes."""
from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Signal, Slot


def readable_bytes(value):
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{int(amount)} B" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024


class BtFileModel(QAbstractListModel):
    selectionChanged = Signal()
    roles = {Qt.UserRole + i + 1: name.encode() for i, name in enumerate((
        "path", "selected", "bytes", "directory", "fileIndex", "progressBytes",
        "basename", "depth", "expanded", "checkState", "nodeKey", "treeGeneration", "sizeText", "kindText"))}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.files, self.choices, self.rows, self.progress = [], [], [], []
        self.nodes, self.children, self.expanded = {}, {}, set()
        self.generation = 0

    def roleNames(self):
        return self.roles

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        selected = [bool(self.choices[i]) for i in row["indices"]]
        size = sum(self.files[i]["size"] for i in row["indices"])
        key = row["key"]
        values = {"path": row["path"], "selected": all(selected), "bytes": str(size),
            "directory": row["directory"], "fileIndex": -1 if row["directory"] else row["indices"][0],
            "progressBytes": str(sum(self.progress[i] if i < len(self.progress) else 0 for i in row["indices"])),
            "basename": key.rsplit("/", 1)[-1], "depth": key.count("/"),
            "expanded": key in self.expanded, "checkState": 2 if all(selected) else 1 if any(selected) else 0,
            "nodeKey": key, "treeGeneration": self.generation, "sizeText": readable_bytes(size),
            "kindText": "文件夹" if row["directory"] else (key.rsplit(".", 1)[-1].upper()[:12] if "." in key.rsplit("/", 1)[-1] else "文件")}
        name = self.roles.get(role)
        return values.get(name.decode()) if name else None

    def _project(self):
        rows = []
        def walk(parent):
            for key in sorted(self.children.get(parent, ()), key=lambda k: (not self.nodes[k]["directory"], k.casefold(), k)):
                rows.append(self.nodes[key])
                if key in self.expanded:
                    walk(key)
        walk("")
        self.rows = rows

    def reset(self, files):
        self.beginResetModel()
        self.generation += 1
        self.files, self.progress = list(files), []
        self.choices = [0 if f.get("pad") else 4 for f in files]
        self.nodes, self.children, self.expanded = {}, {}, set()
        for file in files:
            if file.get("pad"):
                continue
            parts = file["path"].split("/")
            for n in range(1, len(parts) + 1):
                key, parent = "/".join(parts[:n]), "/".join(parts[:n-1])
                directory = n < len(parts)
                if key not in self.nodes:
                    self.nodes[key] = {"key": key, "path": key + ("/" if directory else ""), "indices": [], "directory": directory}
                    self.children.setdefault(parent, []).append(key)
                    if directory:
                        self.expanded.add(key)
                self.nodes[key]["indices"].append(file["index"])
        self._project()
        self.endResetModel()
        self.selectionChanged.emit()

    @Slot(str, bool, int, result=bool)
    def selectNode(self, key, selected, generation):
        if generation != self.generation or key not in self.nodes:
            return False
        for index in self.nodes[key]["indices"]:
            self.choices[index] = 4 if selected else 0
        self._changed()
        return True

    @Slot(str, int, result=bool)
    def toggleExpanded(self, key, generation):
        if generation != self.generation or not self.nodes.get(key, {}).get("directory"):
            return False
        self.beginResetModel()
        if key in self.expanded:
            self.expanded.remove(key)
        else:
            self.expanded.add(key)
        self._project()
        self.endResetModel()
        return True

    @Slot(int, bool)
    def selectRow(self, row, selected):
        if 0 <= row < len(self.rows):
            self.selectNode(self.rows[row]["key"], selected, self.generation)

    @Slot(bool)
    def selectAll(self, selected):
        self.choices = [4 if selected and not file.get("pad") else 0 for file in self.files]
        self._changed()

    def _changed(self):
        if self.rows:
            self.dataChanged.emit(self.index(0), self.index(len(self.rows) - 1), [Qt.UserRole + 2, Qt.UserRole + 10])
        self.selectionChanged.emit()

    def update_progress(self, values):
        self.progress = list(values)
        if self.rows:
            self.dataChanged.emit(self.index(0), self.index(len(self.rows) - 1), [Qt.UserRole + 6])
