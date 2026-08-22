"""Virtualized QML model and selection state for Playlist Inspector."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Property, Qt, Signal, Slot


def _duration_text(value: Any) -> str:
    try:
        seconds = max(0, int(float(value)))
    except (TypeError, ValueError):
        return "—"
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class PlaylistEntryModel(QAbstractListModel):
    """Keep all entries in memory but expose only the filtered rows to QML."""

    RowKeyRole = Qt.UserRole + 1
    SelectedRole = Qt.UserRole + 2
    SelectableRole = Qt.UserRole + 3
    PlaylistIndexRole = Qt.UserRole + 4
    TitleRole = Qt.UserRole + 5
    DurationRole = Qt.UserRole + 6
    DurationTextRole = Qt.UserRole + 7
    UploaderRole = Qt.UserRole + 8
    AvailabilityRole = Qt.UserRole + 9
    WebpageUrlRole = Qt.UserRole + 10
    MediaIdRole = Qt.UserRole + 11
    ThumbnailUrlRole = Qt.UserRole + 12

    selectionChanged = Signal()

    _ROLE_NAMES = {
        RowKeyRole: b"rowKey",
        SelectedRole: b"selected",
        SelectableRole: b"selectable",
        PlaylistIndexRole: b"playlistIndex",
        TitleRole: b"title",
        DurationRole: b"duration",
        DurationTextRole: b"durationText",
        UploaderRole: b"uploader",
        AvailabilityRole: b"availability",
        WebpageUrlRole: b"webpageUrl",
        MediaIdRole: b"mediaId",
        ThumbnailUrlRole: b"thumbnailUrl",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._entries: list[dict[str, Any]] = []
        self._visible_rows: list[int] = []
        self._selected: set[str] = set()
        self._search_text = ""

    @Property(int, notify=selectionChanged)
    def selectedCount(self) -> int:  # noqa: N802 - QML API
        return len(self._selected)

    @Property(int, constant=True)
    def totalCount(self) -> int:  # noqa: N802 - QML API
        return len(self._entries)

    @Property(str, notify=selectionChanged)
    def searchText(self) -> str:  # noqa: N802 - QML API
        return self._search_text

    def roleNames(self) -> dict[int, QByteArray]:  # noqa: N802 - Qt API
        return {role: QByteArray(name) for role, name in self._ROLE_NAMES.items()}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._visible_rows)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._visible_rows):
            return None
        entry = self._entries[self._visible_rows[index.row()]]
        key = str(entry["row_key"])
        values = {
            self.RowKeyRole: key,
            self.SelectedRole: key in self._selected,
            self.SelectableRole: bool(entry.get("selectable")),
            self.PlaylistIndexRole: int(entry.get("playlist_index") or 0),
            self.TitleRole: str(entry.get("title") or "未命名视频"),
            self.DurationRole: entry.get("duration"),
            self.DurationTextRole: _duration_text(entry.get("duration")),
            self.UploaderRole: str(entry.get("uploader") or ""),
            self.AvailabilityRole: str(entry.get("availability") or ""),
            self.WebpageUrlRole: str(entry.get("webpage_url") or ""),
            self.MediaIdRole: str(entry.get("media_id") or ""),
            self.ThumbnailUrlRole: str(entry.get("thumbnail_url") or ""),
        }
        return values.get(role)

    def set_result(self, result: Mapping[str, Any] | None) -> None:
        entries = result.get("entries") if isinstance(result, Mapping) else []
        self.set_entries(entries if isinstance(entries, list) else [])

    def set_entries(self, entries: list[Mapping[str, Any]]) -> None:
        normalized: list[dict[str, Any]] = []
        for position, source in enumerate(entries):
            if not isinstance(source, Mapping):
                source = {}
            row = dict(source)
            row["row_key"] = str(position)
            normalized.append(row)
        self.beginResetModel()
        self._entries = normalized
        self._selected.clear()
        self._rebuild_visible_rows()
        self.endResetModel()
        self.selectionChanged.emit()

    def clear(self) -> None:
        self.set_entries([])

    @Slot(str)
    def setSearchText(self, text: str) -> None:  # noqa: N802 - QML API
        normalized = str(text or "").strip().casefold()
        if normalized == self._search_text:
            return
        self._search_text = normalized
        self.beginResetModel()
        self._rebuild_visible_rows()
        self.endResetModel()
        self.selectionChanged.emit()

    @Slot(str, bool)
    def setSelected(self, row_key: str, selected: bool) -> None:  # noqa: N802 - QML API
        key = str(row_key)
        entry = self._entry_for_key(key)
        if entry is None or not bool(entry.get("selectable")):
            return
        changed = False
        if selected and key not in self._selected:
            self._selected.add(key)
            changed = True
        elif not selected and key in self._selected:
            self._selected.remove(key)
            changed = True
        if not changed:
            return
        self._emit_row_changed(key)
        self.selectionChanged.emit()

    @Slot()
    def selectAll(self) -> None:  # noqa: N802 - QML API
        before = set(self._selected)
        self._selected = {
            str(entry["row_key"])
            for entry in self._entries
            if bool(entry.get("selectable"))
        }
        self._emit_all_selection_rows(before)
        self.selectionChanged.emit()

    @Slot()
    def clearSelection(self) -> None:  # noqa: N802 - QML API
        before = set(self._selected)
        self._selected.clear()
        self._emit_all_selection_rows(before)
        self.selectionChanged.emit()

    @Slot()
    def invertSelection(self) -> None:  # noqa: N802 - QML API
        before = set(self._selected)
        self._selected = {
            str(entry["row_key"])
            for entry in self._entries
            if bool(entry.get("selectable")) and str(entry["row_key"]) not in before
        }
        self._emit_all_selection_rows(before)
        self.selectionChanged.emit()

    @Slot(int, int)
    def selectRange(self, start: int, end: int) -> None:  # noqa: N802 - QML API
        low, high = sorted((int(start), int(end)))
        if low < 1:
            low = 1
        before = set(self._selected)
        for entry in self._entries:
            index = int(entry.get("playlist_index") or 0)
            key = str(entry["row_key"])
            if bool(entry.get("selectable")) and low <= index <= high:
                self._selected.add(key)
        self._emit_all_selection_rows(before)
        self.selectionChanged.emit()

    def selected_entries(self) -> list[dict[str, Any]]:
        return [
            dict(entry)
            for entry in self._entries
            if str(entry["row_key"]) in self._selected
        ]

    def _entry_for_key(self, key: str) -> dict[str, Any] | None:
        for entry in self._entries:
            if str(entry.get("row_key")) == key:
                return entry
        return None

    def _rebuild_visible_rows(self) -> None:
        query = self._search_text
        if not query:
            self._visible_rows = list(range(len(self._entries)))
            return
        self._visible_rows = [
            index
            for index, entry in enumerate(self._entries)
            if query in str(entry.get("title") or "").casefold()
            or query in str(entry.get("uploader") or "").casefold()
            or query in str(entry.get("media_id") or "").casefold()
        ]

    def _emit_row_changed(self, key: str) -> None:
        for row, entry_index in enumerate(self._visible_rows):
            if str(self._entries[entry_index].get("row_key")) != key:
                continue
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [self.SelectedRole])
            return

    def _emit_all_selection_rows(self, before: set[str]) -> None:
        changed = before.symmetric_difference(self._selected)
        for key in changed:
            self._emit_row_changed(key)


__all__ = ["PlaylistEntryModel"]
