"""Read-only QML list model reflecting the task service."""

from __future__ import annotations
from mediadock.core.file_transfer import NAMESPACE, is_file_task
from mediadock.core.bt_seeding import format_seeding_duration, format_share_ratio, verified_selected_bytes
from mediadock.core.bt_transfer import bt_display_path, is_bt_task
from mediadock.core.queue_identity import task_identity
from mediadock.core.recovery_intent import USER_START_HOLD
from urllib.parse import urlsplit

from typing import Any, Mapping

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Qt, Slot


def format_bytes(value: Any) -> str:
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024.0 or unit == "TiB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return "—"


def format_eta(value: Any) -> str:
    try:
        seconds = max(0, int(value))
    except (TypeError, ValueError):
        return ""
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


_QUALITY_LABELS = {
    "original": "原始最高",
    "2160p": "最高 4K",
    "1440p": "最高 2K",
    "1080p": "最高 1080p",
    "720p": "最高 720p",
    "audio": "仅音频",
    "custom": "自定义格式",
}

_STATUS_LABELS = {
    "pending": "等待", "analyzing": "分析中", "waiting_network": "等待网络",
    "downloading": "下载中", "checking": "校验中", "sharing": "分享中",
    "merging": "合并中", "paused": "已暂停", "completed": "已完成",
    "failed": "失败", "cancelled": "已取消", "skipped": "已跳过",
}
_BT_PHASE_LABELS = {
    "metadata": "获取元数据", "preview_metadata": "获取元数据",
    "waiting_selection": "等待选择", "pending": "等待", "checking": "校验中",
    "waiting_peers": "等待节点", "downloading": "下载中", "sharing": "分享中",
    "paused": "已暂停", "failed": "失败",
}


def _status_text(task: Mapping[str, Any]) -> str:
    status = str(task.get("status", "pending"))
    if status == "pending" and (task.get("raw_options") or {}).get(USER_START_HOLD):
        return "尚未开始"
    if status in {"pending", "waiting_network"} and task.get("wait_reason"):
        return "排队：" + task["wait_reason"]
    if is_bt_task(task):
        if status == "completed":
            return "所选内容已完成"
        # Queue lifecycle remains authoritative for stopped/terminal rows.
        # Native phase describes active work, even when payload is unchanged.
        if status in {"analyzing", "checking", "downloading", "sharing"}:
            if task['raw_options']['bt'].get('restoring'):
                return '正在恢复'
            phase = task["raw_options"]["bt"].get("phase")
            if phase in _BT_PHASE_LABELS:
                return _BT_PHASE_LABELS[phase]
    return _STATUS_LABELS.get(status, status)


def _creation_key(task: Mapping[str, Any]) -> tuple[str, int, str]:
    try:
        enqueue_seq = int(task.get("enqueue_seq") or 0)
    except (TypeError, ValueError):
        enqueue_seq = 0
    return (
        str(task.get("created_at") or ""),
        enqueue_seq,
        str(task.get("id") or ""),
    )


def _newest_first(tasks: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (dict(item) for item in tasks),
        key=_creation_key,
        reverse=True,
    )


class TaskListModel(QAbstractListModel):
    TaskIdRole = Qt.UserRole + 1
    TitleRole = Qt.UserRole + 2
    SiteRole = Qt.UserRole + 3
    StatusRole = Qt.UserRole + 4
    ProgressRole = Qt.UserRole + 5
    SpeedRole = Qt.UserRole + 6
    SizeTextRole = Qt.UserRole + 7
    EtaRole = Qt.UserRole + 8
    ResolutionRole = Qt.UserRole + 9
    ThumbnailRole = Qt.UserRole + 10
    CurrentItemRole = Qt.UserRole + 11
    TotalItemsRole = Qt.UserRole + 12
    ErrorMessageRole = Qt.UserRole + 13
    MediaTitleRole = Qt.UserRole + 14
    ThumbnailUrlRole = Qt.UserRole + 15
    ExpectedFilenameRole = Qt.UserRole + 16
    FinalFilepathRole = Qt.UserRole + 17
    AuthorRole = Qt.UserRole + 18
    FileExistsRole = Qt.UserRole + 19
    RecoveryTextRole = Qt.UserRole + 20
    StatusTextRole = Qt.UserRole + 21
    QueueKindRole = Qt.UserRole + 22
    TypeSummaryRole = Qt.UserRole + 23
    CanStartSeedingRole = Qt.UserRole + 24
    CanStopSeedingRole = Qt.UserRole + 25
    StoppingSeedingRole = Qt.UserRole + 26
    DisplayLocationRole = Qt.UserRole + 27

    _ROLE_NAMES = {
        TaskIdRole: b"taskId",
        TitleRole: b"title",
        SiteRole: b"site",
        StatusRole: b"status",
        ProgressRole: b"progress",
        SpeedRole: b"speed",
        SizeTextRole: b"sizeText",
        EtaRole: b"eta",
        ResolutionRole: b"resolution",
        ThumbnailRole: b"thumbnail",
        CurrentItemRole: b"currentItem",
        TotalItemsRole: b"totalItems",
        ErrorMessageRole: b"errorMessage",
        MediaTitleRole: b"mediaTitle",
        ThumbnailUrlRole: b"thumbnailUrl",
        ExpectedFilenameRole: b"expectedFilename",
        FinalFilepathRole: b"finalFilepath",
        AuthorRole: b"author",
        FileExistsRole: b"fileExists",
        RecoveryTextRole: b"recoveryText",
        StatusTextRole: b"statusText",
        QueueKindRole: b"queueKind",
        TypeSummaryRole: b"typeSummary",
        CanStartSeedingRole: b"canStartSeeding",
        CanStopSeedingRole: b"canStopSeeding",
        StoppingSeedingRole: b"stoppingSeeding",
        DisplayLocationRole: b"displayLocation",
    }

    def __init__(self, tasks: list[Mapping[str, Any]] | None = None, parent=None) -> None:
        super().__init__(parent)
        self._tasks = _newest_first(tasks or [])
        self._rows = {str(task.get("id")): index for index, task in enumerate(self._tasks)}

    def roleNames(self) -> dict[int, QByteArray]:  # noqa: N802 - Qt API
        return {role: QByteArray(name) for role, name in self._ROLE_NAMES.items()}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._tasks)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._tasks):
            return None
        return self._role_value(self._tasks[index.row()], role)

    def _role_value(self, task: Mapping[str, Any], role: int) -> Any:
        if role == self.QueueKindRole:
            return task_identity(task)[1]
        if role == self.TypeSummaryRole:
            options = task.get("raw_options") or {}
            if is_file_task(task):
                transfer = options[NAMESPACE]
                try:
                    host = urlsplit(task.get("url", "")).hostname or "HTTP"
                except ValueError:
                    host = "HTTP"
                return f"{host} · {transfer.get('connections', 1)} connections"
            if is_bt_task(task):
                bt = options["bt"]
                status = str(task.get("status") or "")
                if status == "sharing":
                    if bt.get("stopping_seeding"):
                        return "正在停止做种并保存断点…"
                    seed_kind = "完整做种" if bt.get("full_seed") else "部分内容做种"
                    rate = int(bt.get("upload_rate") or 0)
                    uploaded = int(bt.get("uploaded") or 0)
                    ratio = format_share_ratio(uploaded, verified_selected_bytes(bt))
                    elapsed = format_seeding_duration(bt.get("seeding_elapsed", 0))
                    remaining_val = bt.get("seeding_remaining")
                    time_text = (
                        f"已做种 {elapsed} · 剩余 {format_seeding_duration(remaining_val)}"
                        if remaining_val is not None
                        else f"已做种 {elapsed} · 持续"
                    )
                    rate_text = f"↑ {format_bytes(rate)}/s" if rate > 0 else "等待下载方 · 0 B/s"
                    peers = int(bt.get("connected_peers") or 0)
                    seeds = int(bt.get("connected_seeds") or 0)
                    return f"{seed_kind} · 已连接 {peers}（做种方 {seeds}） · {rate_text} · 已上传 {format_bytes(uploaded)} · 分享率 {ratio} · {time_text}"
                if status == "completed":
                    prefix = "已完成" if bt.get("full_seed") else "所选内容已完成"
                    uploaded = int(bt.get("uploaded") or 0)
                    parts = [prefix]
                    if uploaded > 0:
                        ratio = format_share_ratio(uploaded, verified_selected_bytes(bt))
                        parts.append(f"已上传 {format_bytes(uploaded)}（分享率 {ratio}）")
                    location = bt_display_path(bt)
                    if location:
                        parts.append(location)
                    return " · ".join(parts)
                if status not in {"analyzing", "checking", "downloading", "sharing"}:
                    return _status_text(task)
                return (f"已连接 {bt.get('connected_peers', 0)}（做种方 {bt.get('connected_seeds', 0)}） · "
                        f"↑ {format_bytes(bt.get('upload_rate', 0))}/s")
            duration = (options.get("metadata") or {}).get("duration", task.get("duration"))
            return str(task.get("container", "mkv")).upper() + (" · " + format_eta(duration) if duration else "")
        if role == self.TaskIdRole:
            return str(task.get("id", ""))
        if role == self.TitleRole:
            return str(
                task.get("media_title")
                or task.get("title")
                or task.get("url")
                or "等待获取标题"
            )
        if role == self.SiteRole:
            return str(task.get("site", "generic"))
        if role == self.StatusRole:
            return str(task.get("status", "pending"))
        if role == self.StatusTextRole:
            return _status_text(task)
        if role == self.ProgressRole:
            status = str(task.get("status", "pending"))
            if status in {"analyzing", "downloading", "merging"} and task.get(
                "progress_indeterminate"
            ):
                return -1.0
            progress = task.get("progress")
            return -1.0 if progress is None else float(progress)
        if role == self.SpeedRole:
            if str(task.get('status')) in {'completed', 'skipped', 'paused', 'cancelled', 'failed'}:
                return ''
            if is_bt_task(task):
                bt = task['raw_options']['bt']
                if bt.get('restoring'):
                    return ''
                if str(task.get('status')) == 'sharing':
                    if bt.get('stopping_seeding'):
                        return ''
                    up_rate = int(bt.get('upload_rate') or 0)
                    return f"↑ {format_bytes(up_rate)}/s" if up_rate > 0 else "0 B/s"
            speed = task.get("speed")
            return f"{format_bytes(speed)}/s" if speed else ""
        if role == self.SizeTextRole:
            downloaded = task.get("downloaded_bytes")
            total = task.get("total_bytes") or task.get("total_bytes_estimate")
            if total:
                return f"{format_bytes(downloaded or 0)} / {format_bytes(total)}"
            return format_bytes(downloaded) if downloaded else ""
        if role == self.EtaRole:
            if task.get('status') != 'downloading' or not task.get('speed'):
                return ''
            if is_bt_task(task) and (task['raw_options']['bt'].get('restoring') or task['raw_options']['bt'].get('phase') != 'downloading'):
                return ''
            return format_eta(task.get("eta"))
        if role == self.ResolutionRole:
            if is_bt_task(task):
                return "BT / 磁力"
            if is_file_task(task):
                return "普通文件"
            return str(task.get("resolution") or _QUALITY_LABELS.get(str(task.get("quality")), "原始最高"))
        if role == self.ThumbnailRole:
            return str(task.get("thumbnail") or "")
        if role == self.CurrentItemRole:
            return int(task.get("current_item") or 0)
        if role == self.TotalItemsRole:
            return int(task.get("total_items") or 0)
        if role == self.ErrorMessageRole:
            return str(task.get("error_message") or "")
        if role == self.MediaTitleRole:
            return str(task.get("media_title") or task.get("title") or "")
        if role == self.ThumbnailUrlRole:
            return str(task.get("thumbnail_url") or task.get("thumbnail") or "")
        if role == self.ExpectedFilenameRole:
            return str(task.get("expected_filename") or task.get("filename") or "")
        if role == self.FinalFilepathRole:
            return str(task.get("final_filepath") or task.get("final_file_path") or "")
        if role == self.AuthorRole:
            return str(task.get("author") or "")
        if role == self.FileExistsRole:
            return bool(task.get("file_exists", True))
        if role == self.CanStartSeedingRole:
            if not is_bt_task(task):
                return False
            bt = (task.get("raw_options") or {}).get("bt", {})
            return (
                str(task.get("status")) == "completed"
                and bool(bt.get("selected_complete"))
                and not bool(bt.get("stopping_seeding"))
            )
        if role == self.CanStopSeedingRole:
            if not is_bt_task(task):
                return False
            bt = (task.get("raw_options") or {}).get("bt", {})
            return str(task.get("status")) == "sharing" and not bool(bt.get("stopping_seeding"))
        if role == self.StoppingSeedingRole:
            if not is_bt_task(task):
                return False
            return bool((task.get("raw_options") or {}).get("bt", {}).get("stopping_seeding"))
        if role == self.DisplayLocationRole:
            if is_bt_task(task):
                return bt_display_path((task.get("raw_options") or {}).get("bt", {}))
            if is_file_task(task):
                return str((task.get("raw_options") or {}).get(NAMESPACE, {}).get("target") or task.get("output_path") or "")
            return str(task.get("final_filepath") or task.get("final_file_path") or task.get("output_path") or "")
        if role == self.RecoveryTextRole:
            if is_bt_task(task):
                bt = task["raw_options"]["bt"]
                seeds = bt.get('connected_seeds', 0)
                leechers = max(0, bt.get('connected_peers', 0) - seeds)
                if task.get('status') in {'checking', 'downloading'} and bt.get('restoring'):
                    return '正在恢复；校验后更新进度'
                if task.get('status') == 'sharing':
                    if bt.get('stopping_seeding'):
                        return '正在停止做种并确认保存断点，请稍候…'
                    waiting = '等待下载方 · ' if not bt.get('upload_rate', 0) and not leechers else ''
                    return f"{waiting}已连接下载方 {leechers} · 已连接做种方 {seeds}"
                if task.get('status') in {'downloading', 'checking'} and bt.get('phase') == 'waiting_peers':
                    rows = [r for r in (bt.get('tracker_status') or []) if isinstance(r, Mapping)]
                    ok_count = sum(
                        1 for r in rows
                        if (r.get('status') == 'ok' or r.get('state') == '已收到响应') and not r.get('error_code')
                    )
                    error_count = sum(
                        1 for r in rows
                        if r.get('status') == 'error' or r.get('state') == '重试中' or bool(r.get('error_code'))
                    )
                    has_error = bool(bt.get('tracker_error')) or error_count > 0
                    if has_error:
                        if ok_count >= 1 and (error_count >= 1 or len(rows) >= 2):
                            return '部分 Tracker 返回错误，仍在尝试寻找节点；可在任务设置 → Tracker 查看详情。'
                        return 'Tracker 返回错误，仍在尝试寻找节点；可在任务设置 → Tracker 查看详情。'
                    return '等待可连接节点；可在任务设置 → Tracker / BT 检查来源，不能据此判断无人分享。'
                return ''
            if is_file_task(task) and task.get("status") == "downloading":
                transfer = task["raw_options"][NAMESPACE]
                if transfer.get("reconnecting"):
                    count = transfer.get("recovery_count", 0)
                    return f"正在重新连接… 自动重试 {count}/2" if count else "正在重新连接…"
            return ""
        return None

    @Slot(list)
    def reset_tasks(self, tasks: list[Mapping[str, Any]]) -> None:
        self.beginResetModel()
        self._tasks = _newest_first(tasks)
        self._rows = {str(task.get("id")): index for index, task in enumerate(self._tasks)}
        self.endResetModel()

    def apply_event(self, event: str, task: Mapping[str, Any]) -> None:
        task_id = str(task.get("id", ""))
        if event == "removed":
            row = self._rows.get(task_id)
            if row is None:
                return
            self.beginRemoveRows(QModelIndex(), row, row)
            self._tasks.pop(row)
            self.endRemoveRows()
            self._reindex()
            return

        row = self._rows.get(task_id)
        if row is None:
            key = _creation_key(task)
            row = next(
                (
                    index
                    for index, existing in enumerate(self._tasks)
                    if key > _creation_key(existing)
                ),
                len(self._tasks),
            )
            self.beginInsertRows(QModelIndex(), row, row)
            self._tasks.insert(row, dict(task))
            self.endInsertRows()
            self._reindex()
            return
        previous = self._tasks[row]
        replacement = dict(task)
        changed_roles = [
            role
            for role in self._ROLE_NAMES
            if self._role_value(previous, role) != self._role_value(replacement, role)
        ]
        self._tasks[row] = replacement
        if not changed_roles:
            return
        index = self.index(row, 0)
        self.dataChanged.emit(index, index, changed_roles)

    def task(self, task_id: str) -> dict[str, Any] | None:
        row = self._rows.get(str(task_id))
        return dict(self._tasks[row]) if row is not None else None

    def _reindex(self) -> None:
        self._rows = {str(task.get("id")): row for row, task in enumerate(self._tasks)}


__all__ = ["TaskListModel", "format_bytes", "format_eta"]
