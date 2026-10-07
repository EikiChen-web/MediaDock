"""Owner-thread import state, bounded workers and last-valid Tracker caches."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from pathlib import Path
import re
from threading import Event
import time
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, Qt, QTimer

from mediadock.core.bt_transfer import MAX_METADATA, no_reparse
from mediadock.core.bt_trackers import configuration, edit, parse_list, safe_label
from mediadock.services.bt_import_fetch import fetch, checked_url


class RequestCancel:
    def __init__(self, request, lifetime):
        self.request, self.lifetime = request, lifetime

    def is_set(self):
        return self.request.is_set() or self.lifetime.is_set()


def extract_inputs(text, explicit_urls=False):
    if not isinstance(text, str) or len(text) > 256 * 1024:
        raise ValueError("BT 批量输入超限")
    if re.search(r"<\s*[!/?a-zA-Z]", text):
        raise ValueError("只接受多行普通文本，不从 HTML 页面提取链接")
    tokens = re.findall(r"magnet:\?[^\s<>\"']+|https?://[^\s<>\"']+", text)
    result = []
    for value in tokens:
        if value.startswith("magnet:") or explicit_urls or re.search(r"(?i)\.torrent(?:[?#]|$)", value):
            if value not in result:
                result.append(value)
    if len(result) > 20:
        raise ValueError("BT 批量输入最多 20 项")
    if not result:
        raise ValueError("没有 Magnet 或明确种子 URL；无后缀链接请选择按种子 URL 导入")
    return result


class BtImportService(QObject):
    stateChanged = Signal()
    resultReady = Signal(object)

    def __init__(self, engine, settings, root, parent=None):
        super().__init__(parent)
        self.engine, self.settings = engine, settings
        self.root = Path(root) / "bt-import"
        self.root.mkdir(parents=True, exist_ok=True)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bt-import")
        self.closed = False
        self.lifetime = Event()
        self.generation = 0
        self.cancel = Event()
        self.items = []
        self._source_preview = None
        self._message = "导入使用当前明确选择的 BT 网络 profile"
        self.pending = {}
        self.preview_id = None
        self.sources_data = settings.get("tracker_sources", [])
        if not isinstance(self.sources_data, list) or len(self.sources_data) > 10:
            self.sources_data = []
        self.sources_data = [item for item in self.sources_data if isinstance(item, dict) and
                             isinstance(item.get("id"), str) and isinstance(item.get("url"), str)]
        self.source_cancel = {}
        self.source_requests = {}
        lifetime, pool, source_cancel = self.lifetime, self.pool, self.source_cancel
        def destroyed(*_):
            lifetime.set()
            for event in list(source_cancel.values()):
                event.set()
            pool.shutdown(wait=False, cancel_futures=True)
        self.destroyed.connect(destroyed)
        self.resultReady.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        engine.metadataFinished.connect(self._metadata)
        engine.stateChanged.connect(self._profile_changed)
        self.profile = engine.networkProfile
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self._auto_refresh)
        self.timer.start()

    @Property("QVariantList", notify=stateChanged)
    def entries(self):
        return [{"id": item["id"], "state": item["state"], "label": "Magnet" if item["source"].startswith("magnet:") else "种子 URL",
                 "name": item.get("metadata", {}).get("name", ""), "error": item.get("error", "")} for item in self.items]

    @Property("QVariantList", notify=stateChanged)
    def sources(self):
        return [{"id": item["id"], "label": "Tracker 来源 " + str(i+1), "count": len(item.get("urls", [])),
                 "fetched_at": item.get("fetched_at", 0), "auto": item.get("auto", False),
                 "etag_cached": bool(item.get("etag")), "cache_valid": bool(item.get("urls")),
                 "valid": item.get("valid", len(item.get("urls", []))), "duplicate": item.get("duplicate", 0),
                 "invalid": item.get("invalid", 0),
                 "template": item.get("template", False)} for i, item in enumerate(self.sources_data)]

    @Property("QVariantMap", notify=stateChanged)
    def sourcePreview(self):
        value = self._source_preview
        return {**{key: value[key] for key in ("valid", "duplicate", "invalid", "unavailable")},
                "labels": [safe_label(url) for url in value.get("urls", [])],
                "etag_cached": bool(value.get("etag")), "fetched_at": value.get("fetched_at", 0)} if value else {}

    @Property(str, notify=stateChanged)
    def message(self):
        return self._message

    @Property(bool, notify=stateChanged)
    def busy(self):
        return any(item["state"] in {"fetching", "waiting_metadata", "metadata"} for item in self.items) or bool(self.source_cancel)

    def _submit(self, kind, identity, source, profile, cancel, generation, cache=None):
        if len(self.pending) >= 32:
            raise ValueError("导入请求额度已满，请等待旧请求停止")
        key = uuid4().hex
        def work():
            result, error = None, ""
            try:
                result = fetch(source, profile, RequestCancel(cancel, self.lifetime), limit=MAX_METADATA if kind == "torrent" else 1024**2,
                               etag=(cache or {}).get("etag", ""), modified=(cache or {}).get("modified", ""))
                if kind == "torrent":
                    if not result.body.startswith(b"d"):
                        raise ValueError("不是有效种子文件")
                    path = self.root / (uuid4().hex + ".torrent")
                    no_reparse(path)
                    with path.open("xb") as stream:
                        stream.write(result.body)
                    result = {"path": str(path), "digest": result.digest}
                elif result.not_modified:
                    if not cache or not cache.get("urls"):
                        raise ValueError("Tracker 来源没有有效缓存")
                    result = {**deepcopy(cache), "fetched_at": time.time()}
                else:
                    parsed = parse_list(result.body.decode("utf-8-sig", "strict"), profile)
                    result = {**parsed, "etag": result.etag, "modified": result.modified,
                              "digest": result.digest, "fetched_at": time.time()}
                    if not parsed["valid"] or parsed["invalid"]:
                        error = "不是有效 Tracker 列表；保留最近缓存"
            except Exception as failure:
                # Known policy messages carry no input URL. Native/parser/network
                # exception strings must never enter owner-thread UI diagnostics.
                error = str(failure) if type(failure) is ValueError or failure.__class__.__name__ in {"ImportFailure", "BtInputError"} else "导入失败；原缓存保留"
                result = None
            packet = {"key": key, "kind": kind, "id": identity, "source": source, "generation": generation,
                      "profile": profile, "value": result, "error": error, "cancelled": cancel.is_set()}
            if not self.lifetime.is_set():
                try:
                    self.resultReady.emit(packet)
                    return
                except RuntimeError:  # QObject was destroyed between the check and emit.
                    pass
            if kind == "torrent" and result:
                Path(result["path"]).unlink(missing_ok=True)
        future = self.pool.submit(work)
        self.pending[key] = future
        if kind == "source":
            self.source_requests[identity] = (key, cancel)

    @Slot(str, bool, result=bool)
    def importText(self, text, explicit_urls=False):
        if self.closed or self.engine.blocked() or self.engine.switching or self.engine.busy:
            return False
        try:
            values = extract_inputs(text, explicit_urls)
            if len(self.pending) + sum(not v.startswith("magnet:") for v in values) > 32:
                raise ValueError("导入请求额度已满")
            self.cancelBatch()
            self.items = [{"id": uuid4().hex, "source": value, "state": "waiting_metadata" if value.startswith("magnet:") else "fetching"}
                          for value in values]
            profile, generation = self.engine.networkProfile, self.generation
            for item in self.items:
                if item["state"] == "fetching":
                    self._submit("torrent", item["id"], item["source"], profile, self.cancel, generation)
            self._next_metadata()
            self.stateChanged.emit()
            return True
        except ValueError as error:
            self._message = str(error)
            self.stateChanged.emit()
            return False

    def _next_metadata(self):
        if self.closed or self.engine.busy or self.preview_id is not None or self.cancel.is_set() or self.engine.blocked():
            return
        item = next((item for item in self.items if item["state"] == "waiting_metadata"), None)
        if item:
            self.preview_id = item["id"]
            item["state"] = "metadata"
            self.engine.readSource(item.get("path", item["source"]), self.engine.networkProfile["mode"])

    def _metadata(self, metadata, error):
        if self.preview_id is None:
            return
        item = next((item for item in self.items if item["id"] == self.preview_id), None)
        self.preview_id = None
        if item and not self.cancel.is_set():
            item.update(state="error" if error else "ready", error=error, metadata=deepcopy(metadata or {}))
        self.engine.preview = None
        self._next_metadata()
        self.stateChanged.emit()

    @Slot(str, result=bool)
    def selectEntry(self, identity):
        if self.closed or self.engine.busy or self.engine.blocked() or self.busy:
            return False
        item = next((item for item in self.items if item["id"] == identity and item["state"] == "ready"), None)
        if not item:
            return False
        self.engine.preview_generation += 1
        self.engine.preview_cancel = Event()
        self.engine.preview = deepcopy(item["metadata"])
        self.engine.preview["original_source"] = item["source"] if not item["source"].startswith("magnet:") else ""
        self.engine.network = self.engine.networkProfile["mode"]
        self.engine.files.reset(self.engine.preview["files"])
        self.engine._message = self.engine.preview["name"]
        self.engine.stateChanged.emit()
        return True

    @Slot()
    def cancelBatch(self):
        self.cancel.set()
        self.generation += 1
        if self.preview_id is not None:
            self.engine.cancelPreview()
        self.preview_id = None
        for item in self.items:
            if item["state"] in {"fetching", "waiting_metadata", "metadata"}:
                item["state"] = "cancelled"
            if item.get("path"):
                Path(item["path"]).unlink(missing_ok=True)
        self.cancel = Event()
        self.stateChanged.emit()

    @Slot(str, result=bool)
    def fetchSource(self, url):
        if self.closed or self.engine.blocked() or self.engine.switching:
            return False

        try:
            checked_url(url, self.engine.networkProfile)
            source = next((item for item in self.sources_data if item["url"] == url), None)
            identity = source["id"] if source else uuid4().hex
            if identity in self.source_cancel:
                return False
            if len(self.pending) >= 32:
                raise ValueError("导入请求额度已满")
            cancel = Event()
            self.source_cancel[identity] = cancel
            self._submit("source", identity, url, self.engine.networkProfile, cancel, self.generation, source)
            if source:
                source["last_attempt_at"] = time.time()
                self.settings.set("tracker_sources", self.sources_data, save=True)
            self._source_preview = None
            self.stateChanged.emit()
            return True
        except ValueError as error:
            self._message = str(error)
            self.stateChanged.emit()
            return False

    @Slot(str, result=bool)
    def refreshSource(self, identity):
        source = next((item for item in self.sources_data if item["id"] == identity), None)
        return self.fetchSource(source["url"]) if source else False

    @Slot(result=bool)
    def saveSource(self):
        if not self._source_preview or not self._source_preview["valid"] or self._source_preview["invalid"]:
            return False
        identity, url = self._pending_source
        prior = next((item for item in self.sources_data if item["id"] == identity), None)
        if prior is None and len(self.sources_data) >= 10:
            self._message = "最多保存 10 个 Tracker 来源"
            self.stateChanged.emit()
            return False
        value = {**(prior or {"auto": False, "template": False}), **deepcopy(self._source_preview), "id": identity, "url": url}
        if prior:
            prior.update(value)
        else:
            self.sources_data.append(value)
        self.settings.set("tracker_sources", self.sources_data, save=True)
        self.stateChanged.emit()
        return True

    @Slot(str, bool, bool)
    def configureSource(self, identity, auto, template):
        for item in self.sources_data:
            if item["id"] == identity:
                item.update(auto=auto, template=template)
                self.settings.set("tracker_sources", self.sources_data, save=True)
                self.stateChanged.emit()

    @Slot(str)
    def removeSource(self, identity):
        cancel = self.source_cancel.pop(identity, None)
        if cancel:
            cancel.set()
        self.sources_data = [item for item in self.sources_data if item["id"] != identity]
        self.settings.set("tracker_sources", self.sources_data, save=True)
        self.stateChanged.emit()

    @Slot("QVariantList", result=bool)
    def applySource(self, identities):
        return self._apply_source_to(identities, self._source_preview)

    def applySavedSource(self, task_id, source_id):
        source = next((item for item in self.sources_data if item["id"] == source_id), None)
        return self._apply_source_to([task_id], source)

    def _apply_source_to(self, identities, source):
        if self.closed or self.engine.blocked() or self.engine.switching:
            return False
        if not source or not source["valid"] or source["invalid"]:
            return False
        try:
            prepared = []
            for identity in dict.fromkeys(identities):
                task = self.engine.queue.get_task(identity)
                if not task or "bt" not in task["raw_options"] or task["raw_options"]["bt"].get("private") is not False:
                    raise ValueError("Tracker 列表只能应用到已确认 public BT 任务")
                bt = deepcopy(task["raw_options"]["bt"])
                bt["trackers"] = edit(bt, "add", text="\n".join(source["urls"]), source="imported")
                prepared.append((identity, bt))
            for identity, bt in prepared:
                self.engine.queue.update_bt(identity, bt)
                attempt = self.engine.attempts.get(identity)
                if attempt and not attempt.stop.is_set():
                    attempt.tracker_config = deepcopy(bt["trackers"])
            self._message = "已追加到所选 public 任务；活动宿主需确认生效"
            self.stateChanged.emit()
            return bool(prepared)
        except ValueError as error:
            self._message = str(error)
            self.stateChanged.emit()
            return False

    def apply_templates(self, metadata):
        # Metadata has already established public/private. Unknown Magnet preview
        # never calls this method before the private flag becomes known.
        if metadata.get("private") is not False:
            return metadata
        value = deepcopy(metadata)
        bt = {"private": False, "profile": value["profile"]}
        bt["trackers"] = configuration({"trackers": value.get("tracker_config")}, value.get("trackers", []))
        for source in self.sources_data:
            if source.get("template") and source.get("urls"):
                bt["trackers"] = edit(bt, "add", text="\n".join(source["urls"]), source="imported")
        value["tracker_config"] = bt["trackers"]
        return value

    @Slot(object)
    def _deliver(self, packet):
        self.pending.pop(packet["key"], None)
        if packet["kind"] == "source":
            request = self.source_requests.get(packet["id"])
            if not request or request[0] != packet["key"]:
                return
            self.source_cancel.pop(packet["id"], None)
            self.source_requests.pop(packet["id"], None)
            packet["cancelled"] = packet["cancelled"] or request[1].is_set()
        valid = not self.closed and not packet["cancelled"] and packet["generation"] == self.generation and packet["profile"] == self.engine.networkProfile
        if not valid:
            if packet["kind"] == "torrent" and packet["value"]:
                Path(packet["value"]["path"]).unlink(missing_ok=True)
            self.stateChanged.emit()
            return
        if packet["kind"] == "torrent":
            item = next((item for item in self.items if item["id"] == packet["id"]), None)
            if item:
                item.update(state="error" if packet["error"] else "waiting_metadata", error=packet["error"])
                if packet["value"]:
                    item.update(packet["value"])
                self._next_metadata()
        else:
            if packet["error"]:
                self._source_preview = packet["value"]
                self._message = packet["error"]
            else:
                self._source_preview = packet["value"]
                self._pending_source = (packet["id"], packet["source"])
                source = next((item for item in self.sources_data if item["id"] == packet["id"]), None)
                if source:
                    source.update(deepcopy(packet["value"]))
                    self.settings.set("tracker_sources", self.sources_data, save=True)
                self._message = "Tracker 列表已解析；预览后可追加到选中 public 任务"
        self.stateChanged.emit()

    def _profile_changed(self):
        if self.profile != self.engine.networkProfile or self.engine.switching:
            self.profile = self.engine.networkProfile
            self.cancelBatch()
            for cancel in self.source_cancel.values():
                cancel.set()
            self._source_preview = None

    def _auto_refresh(self):
        if self.closed or self.engine.blocked() or self.engine.switching:
            return
        self._next_metadata()
        for source in self.sources_data:
            if source.get("auto") and time.time() - max(source.get("fetched_at", 0), source.get("last_attempt_at", 0)) >= 86400:
                self.fetchSource(source["url"])

    @Slot()
    def cancelSources(self):
        for cancel in self.source_cancel.values():
            cancel.set()
        self._source_preview = None
        self.stateChanged.emit()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.lifetime.set()
        self.timer.stop()
        self.cancelBatch()
        self.cancelSources()
        self.pool.shutdown(wait=True, cancel_futures=True)
