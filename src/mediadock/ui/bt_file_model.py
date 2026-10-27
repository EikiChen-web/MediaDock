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
        "basename", "depth", "expanded", "checkState", "nodeKey", "treeGeneration", "sizeText", "kindText",
        "priority", "transferredBytes", "verifiedText", "fileState", "percent"))}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.files, self.choices, self.rows, self.progress = [], [], [], []
        self.nodes, self.children, self.expanded = {}, {}, set()
        self.generation = 0
        self.transferred, self.verified_known = [], False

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
        verified = sum(self.progress[i] if i < len(self.progress) else 0 for i in row["indices"])
        transferred = sum(self.transferred[i] if i < len(self.transferred) else 0 for i in row["indices"])
        priority = max((self.choices[i] for i in row['indices']), default=0)
        key = row["key"]
        values = {"path": row["path"], "selected": all(selected), "bytes": str(size),
            "directory": row["directory"], "fileIndex": -1 if row["directory"] else row["indices"][0],
            "progressBytes": str(sum(self.progress[i] if i < len(self.progress) else 0 for i in row["indices"])),
            "basename": key.rsplit("/", 1)[-1], "depth": key.count("/"),
            "expanded": key in self.expanded, "checkState": 2 if all(selected) else 1 if any(selected) else 0,
            "nodeKey": key, "treeGeneration": self.generation, "sizeText": readable_bytes(size),
            "kindText": "文件夹" if row["directory"] else (key.rsplit(".", 1)[-1].upper()[:12] if "." in key.rsplit("/", 1)[-1] else "文件"),
            "priority": priority, "transferredBytes": str(transferred),
            "verifiedText": readable_bytes(verified) + ' / ' + readable_bytes(size),
            "fileState": '不下载' if not priority else '待校验' if not self.verified_known else '已验证' if verified >= size else '未完成',
            "percent": 100 * verified / size if size else 0}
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

    @staticmethod
    def _priorities(files, values):
        # Native indexes address the vectors; reject malformed snapshots before
        # publishing a reset or mutating any existing selection.
        if any(type(f.get('index')) is not int or f['index'] != i for i, f in enumerate(files)):
            raise ValueError('BT 文件索引无效')
        if (not isinstance(values, list) or len(values) != len(files)
                or any(type(v) is not int or v not in {0, 4, 7} for v in values)
                or any(v and f.get('pad') for f, v in zip(files, values))):
            raise ValueError('BT 文件优先级无效')
        return list(values)

    def apply_priorities(self, values, generation):
        if type(generation) is not int or generation != self.generation:
            return False
        choices = self._priorities(self.files, values)
        if choices != self.choices:
            self.choices = choices
            self._changed()
        return True

    def reset(self, files, priorities=None):
        files = list(files)
        choices = self._priorities(files, priorities if priorities is not None else
                                   [0 if f.get('pad') else 4 for f in files])
        self.beginResetModel()
        self.generation += 1
        self.files, self.progress = list(files), []
        self.transferred, self.verified_known = [], False
        self.choices = choices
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

    @Slot(str, int, int, result=bool)
    def setPriority(self, key, value, generation):
        if generation != self.generation or key not in self.nodes or value not in {0, 4, 7}:
            return False
        for index in self.nodes[key]['indices']:
            self.choices[index] = value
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
            self.dataChanged.emit(self.index(0), self.index(len(self.rows) - 1), [Qt.UserRole + 2, Qt.UserRole + 10, Qt.UserRole + 15, Qt.UserRole + 18])
        self.selectionChanged.emit()

    def update_progress(self, values, transferred=None, verified=None):
        values = [max(0, min(int(n), f['size'])) for f, n in zip(self.files, values)]
        fresh = list(transferred) if transferred is not None else values
        changed = {i for i in range(len(self.files)) if
                   (values[i] if i < len(values) else 0) != (self.progress[i] if i < len(self.progress) else 0)
                   or (fresh[i] if i < len(fresh) else 0) != (self.transferred[i] if i < len(self.transferred) else 0)}
        known_changed = verified is not None and bool(verified) != self.verified_known
        self.progress, self.transferred = values, fresh
        if verified is not None:
            self.verified_known = bool(verified)
        roles = [Qt.UserRole + n for n in (6, 16, 17, 18, 19)]
        first = last = None
        for row, node in enumerate(self.rows):
            if known_changed or changed.intersection(node['indices']):
                if first is None:
                    first = row
                last = row
            elif first is not None:
                self.dataChanged.emit(self.index(first), self.index(last), roles)
                first = last = None
        if first is not None:
            self.dataChanged.emit(self.index(first), self.index(last), roles)
