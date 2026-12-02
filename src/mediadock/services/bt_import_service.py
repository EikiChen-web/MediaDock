"""Owner-thread import state, bounded workers and last-valid Tracker caches."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from pathlib import Path
import re
from threading import Event, Thread
import time
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, Qt, QTimer

from mediadock.core.bt_transfer import MAX_METADATA, no_reparse
from mediadock.core.bt_trackers import MAX_TRACKERS, available, configuration, edit, normalize_url, parse_list, safe_label
from mediadock.core.bt_preview_input import local_torrent, valid_magnet
from mediadock.services.bt_import_fetch import fetch, checked_url, tracker_proxy_endpoint

GLOBAL_DEFAULTS = {"version": 0, "manual_enabled": False, "manual_text": "", "url_enabled": False, "source_url": "", "fetch_route": "bt"}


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
        self._preview_url = ""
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
        self.cache_requests = set()
        self.latest_source_key = None
        self.auto_select_generation = None
        self.input_text = ""
        self.input_error = ""
        self.input_pending = False
        self.input_due = 0.0
        self.input_timer = QTimer(self)
        self.input_timer.setSingleShot(True)
        self.input_timer.timeout.connect(self._try_input)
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
        self.profile_switching = engine.switching
        self.input_owner_state = (engine.preview_active, engine.creating, engine.switching)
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
                "source_url": self._preview_url, "labels": [safe_label(url) for url in value.get("urls", [])],
                "etag_cached": bool(value.get("etag")), "fetched_at": value.get("fetched_at", 0)} if value else {}

    @Property(str, notify=stateChanged)
    def message(self):
        return self._message

    @Property(bool, notify=stateChanged)
    def busy(self):
        return any(item["state"] in {"fetching", "waiting_metadata", "metadata"} for item in self.items) or bool(self.source_cancel)

    @Property(bool, notify=stateChanged)
    def inputEditable(self):
        return not self.engine.creating and not self.engine.switching

    @Property(str, notify=stateChanged)
    def inputStatus(self):
        if self.input_pending or self.engine.preview_active or self.preview_id is not None or any(item["state"] == "fetching" for item in self.items):
            return "正在获取磁力元数据" if self.input_text.startswith("magnet:") else "正在读取文件清单"
        return ""

    @Property(str, notify=stateChanged)
    def inputError(self):
        return self.input_error

    def _valid_input(self, text, extra_trackers=()):
        if not isinstance(text, str) or not text.strip():
            return False
        text = text.strip()
        if text.startswith("magnet:"):
            return valid_magnet(text, self.engine.networkProfile, extra_trackers)
        if text.startswith(("http:", "https:")):
            try:
                checked_url(text, self.engine.networkProfile)
                return not any(character.isspace() for character in text)
            except ValueError:
                return False
        return local_torrent(text)

    @Slot(str)
    def previewInputChanged(self, text):
        if text == self.input_text:
            return
        self.cancelInputPreview()
        self.input_text = text
        self.input_pending = self._valid_input(text)
        self.input_due = time.monotonic() + .65
        if self.input_pending:
            self.input_timer.start(650)
        self.stateChanged.emit()

    def _try_input(self):
        if not self.input_pending or self.closed or self.engine.blocked() or self.engine.switching:
            return
        if self.engine.busy:
            # Resume only when the old metadata owner has confirmed stop.
            return
        self.input_pending = False
        try:
            self.submitPreviewInput(self.input_text, "", False, False)
        finally:
            self.stateChanged.emit()

    @Slot(str, str, bool, bool, result=bool)
    def submitPreviewInput(self, text, supplement, public_consent, disclosure_consent):
        if self.closed or self.engine.busy or self.engine.blocked() or self.engine.switching:
            return False
        extra_trackers = ()
        if isinstance(text, str) and text.strip().startswith('magnet:') and supplement and public_consent and disclosure_consent:
            try:
                extra_trackers = parse_list(supplement, self.engine.networkProfile)['urls']
            except ValueError as error:
                self._message = self.input_error = str(error)
                self.stateChanged.emit()
                return False
        # Automatic qualification never sees extra sources. An explicit retry
        # may use the same per-task confirmed supplements as the native Host.
        if not self._valid_input(text, extra_trackers):
            self.input_error = "输入已失效或不符合当前 BT profile；请重新选择或检查网络设置"
            self.stateChanged.emit()
            return False
        self.input_timer.stop()
        self.input_pending = False
        self.input_error = ""
        self.input_text = text
        text = text.strip()
        if text.startswith(("http:", "https:")):
            if not self.importText(text, True):
                return False
            self.auto_select_generation = self.generation
            return True
        self.cancelBatch()
        if text.startswith("magnet:"):
            return self.engine.readMagnet(text, self.engine.networkProfile["mode"], supplement, public_consent, disclosure_consent)
        return self.engine._read_source(text, self.engine.networkProfile["mode"], {})

    @Slot()
    def cancelInputPreview(self):
        self.input_timer.stop()
        self.input_pending = False
        self.input_error = ""
        self.cancelBatch()
        self.engine.cancelPreview()

    def _submit(self, kind, identity, source, profile, cancel, generation, cache=None, route=None, *, background=False):
        if len(self.pending) >= 32:
            raise ValueError("导入请求额度已满，请等待旧请求停止")
        key = uuid4().hex
        def work():
            result, error = None, ""
            try:
                options = {"tracker_proxy": route[1]} if route and route[0] == "http_proxy" else {}
                result = fetch(source, profile, RequestCancel(cancel, self.lifetime), limit=MAX_METADATA if kind == "torrent" else 1024**2,
                               etag=(cache or {}).get("etag", ""), modified=(cache or {}).get("modified", ""), **options)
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
                    if not parsed["valid"]:
                        error = "Tracker 列表没有有效地址；保留最近缓存"
            except UnicodeDecodeError:
                error, result = "Tracker 列表不是有效 UTF-8；保留最近缓存", None
            except Exception as failure:
                # Known policy messages carry no input URL. Native/parser/network
                # exception strings must never enter owner-thread UI diagnostics.
                error = str(failure) if type(failure) is ValueError or failure.__class__.__name__ in {"ImportFailure", "BtInputError"} else "导入失败；原缓存保留"
                result = None
            packet = {"key": key, "kind": kind, "id": identity, "source": source, "generation": generation,
                      "profile": profile, "route": route, "value": result, "error": error, "cancelled": cancel.is_set()}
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
            if not background:
                self.latest_source_key = key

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
        if self.auto_select_generation == self.generation and len(self.items) == 1 and self.items[0]["state"] == "ready":
            self.auto_select_generation = None
            self.selectEntry(self.items[0]["id"])
        self.stateChanged.emit()

    @Slot(str, result=bool)
    def selectEntry(self, identity):
        if self.closed or self.engine.busy or self.engine.blocked() or any(item["state"] in {"fetching", "waiting_metadata", "metadata"} for item in self.items):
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
        self.auto_select_generation = None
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
        return self._fetch_source(url, self.globalSettings["fetch_route"])

    def _source_route(self, selection):
        if selection not in {"bt", "http_proxy"}:
            raise ValueError("未知的列表获取方式")
        proxy = self.settings.get("network.proxy_url", "") if selection == "http_proxy" else None
        if selection == "http_proxy":
            tracker_proxy_endpoint(proxy)
        saved = self.globalSettings
        return selection, proxy, saved["fetch_route"], saved["source_url"], saved["url_enabled"]

    def _fetch_source(self, url, selection, *, background=False):
        if self.closed or self.engine.blocked() or self.engine.switching:
            return False

        try:
            route = self._source_route(selection)
            checked_url(url, self.engine.networkProfile, tracker_proxy=selection == "http_proxy")
            source = next((item for item in self.sources_data if item["url"] == url), None)
            identity = source["id"] if source else uuid4().hex
            if identity in self.source_cancel and not self.source_cancel[identity].is_set():
                return False
            if len(self.pending) >= 32:
                raise ValueError("导入请求额度已满")
            cancel = Event()
            self.source_cancel[identity] = cancel
            self._submit("source", identity, url, self.engine.networkProfile, cancel, self.generation, source, route,
                         background=background)
            self.last_source_request = (identity, url)
            if source:
                source["last_attempt_at"] = time.time()
                self.settings.set("tracker_sources", self.sources_data, save=True)
            if not background:
                self._source_preview = None
            self.stateChanged.emit()
            return True
        except ValueError as error:
            if not background:
                self._message = str(error)
            self.stateChanged.emit()
            return False

    @Slot(str, result=bool)
    def refreshSource(self, identity):
        source = next((item for item in self.sources_data if item["id"] == identity), None)
        return self.fetchSource(source["url"]) if source else False

    @Slot(str, result=bool)
    @Slot(str, str, result=bool)
    def fetchGlobalSource(self, url, route=None):
        return self._fetch_global_source(url, self.globalSettings["fetch_route"] if route is None else route)

    def _fetch_global_source(self, url, route, *, background=False):
        url = url.strip()
        if not any(item["url"] == url for item in self.sources_data) and len(self.sources_data) >= 10:
            if not background:
                self._message = "最多保存 10 个 Tracker 来源；请先移除不再使用的来源"
            self.stateChanged.emit()
            return False
        previous = set(self.pending)
        if not self._fetch_source(url, route, background=background):
            return False
        self.cache_requests.update(set(self.pending) - previous)
        identity, _ = self.last_source_request
        if not any(item["id"] == identity for item in self.sources_data):
            self.sources_data.append({"id": identity, "url": url, "urls": [], "valid": 0, "invalid": 0, "duplicate": 0, "auto": False, "template": False,
                                      "last_attempt_at": time.time()})
            self.settings.set("tracker_sources", self.sources_data, save=True)
            self.stateChanged.emit()
        return True

    @Property("QVariantMap", notify=stateChanged)
    def globalSettings(self):
        saved = self.settings.get("bt_global_trackers", {})
        return {**GLOBAL_DEFAULTS, **saved} if isinstance(saved, dict) else deepcopy(GLOBAL_DEFAULTS)

    @Slot(str, result="QVariantMap")
    def manualCounts(self, text):
        try:
            parsed = parse_list(text, self.engine.networkProfile)
            reasons = []
            if parsed["invalid"]:
                for number, line in enumerate(text.splitlines(), 1):
                    line = line.strip()
                    if not line or line.startswith(("#", ";")):
                        continue
                    try:
                        normalize_url(line)
                    except ValueError as failure:
                        reasons.append(f"第 {number} 行 · {failure}")
            return {**{key: parsed[key] for key in ("valid", "duplicate", "invalid", "unavailable")},
                    "diagnostics": "\n".join(reasons), "clean_text": "\n".join(parsed["urls"])}
        except ValueError as error:
            return {"valid": 0, "duplicate": 0, "invalid": 1, "unavailable": 0, "error": str(error)}

    def validateGlobalSettings(self, draft):
        if not isinstance(draft, dict) or any(type(draft.get(key)) is not bool for key in ("manual_enabled", "url_enabled")):
            raise ValueError("全局 Tracker 开关无效")
        if any(not isinstance(draft.get(key), str) for key in ("manual_text", "source_url")):
            raise ValueError("全局 Tracker 输入无效")
        value = {key: draft[key] for key in ("manual_enabled", "manual_text", "url_enabled", "source_url")}
        value["fetch_route"] = draft.get("fetch_route", self.globalSettings["fetch_route"])
        if value["fetch_route"] not in ("bt", "http_proxy"):
            raise ValueError("未知的列表获取方式")
        value["source_url"] = value["source_url"].strip()
        stats = self.manualCounts(value["manual_text"])
        value["manual_text"] = stats.get("clean_text", "")
        value["manual_enabled"] = value["manual_enabled"] and bool(stats["valid"])
        if value["source_url"]:
            # Syntax/transport validation only. Opening or saving never fetches.
            from mediadock.core.bt_network import new_profile
            try:
                checked_url(value["source_url"], new_profile("direct", consent=True))
            except ValueError:
                from mediadock.core.bt_network import default_profile
                checked_url(value["source_url"], default_profile())
        if value["url_enabled"] and not value["source_url"]:
            raise ValueError("启用 URL 来源需要填写来源 URL")
        prior = self.globalSettings
        value["version"] = int(prior["version"]) + int(any(prior[key] != value[key] for key in value))
        return value

    def manualSaveNotice(self, draft):
        stats = self.manualCounts(draft["manual_text"])
        if stats.get("error"):
            return "手动 Tracker 来源未启用，输入未保存：" + stats["error"]
        notes = []
        if draft["manual_enabled"] and not stats["valid"]:
            notes.append("手动 Tracker 来源未启用：没有有效地址")
        if stats["invalid"] or stats["duplicate"]:
            notes.append(f"已忽略 {stats['invalid']} 个无效条目、合并 {stats['duplicate']} 个重复条目")
        return "；".join(notes)

    def settingsSaved(self, notice, route_changed):
        if route_changed:
            self.cancelSources()
        if notice:
            self._message = notice
        self.stateChanged.emit()

    @Slot(str, result="QVariantMap")
    def globalSourceStatus(self, url):
        source = next((item for item in self.sources_data if item["url"] == url.strip()), None)
        if not source or not source.get("urls"):
            return {"cache_valid": False, "message": "无有效缓存；本次未附加 URL 来源"}
        try:
            parsed = parse_list("\n".join(source["urls"]), self.engine.networkProfile)
            valid = not parsed["invalid"] and parsed["valid"] > 0 and bool(re.fullmatch(r"[0-9a-f]{64}", source.get("digest", "")))
        except (ValueError, TypeError):
            valid = False
            parsed = {}
        return {"cache_valid": valid, "fetched_at": source.get("fetched_at", 0), "digest": source.get("digest", ""),
                "valid": parsed.get("valid", 0), "duplicate": source.get("duplicate", 0), "invalid": source.get("invalid", 0),
                "unavailable": parsed.get("unavailable", 0),
                "message": "优先使用最近有效缓存；自动刷新间隔至少 24 小时" if valid else "无有效缓存；本次未附加 URL 来源"}

    @Slot(result=bool)
    def saveSource(self):
        if not self._source_preview or not self._source_preview["valid"]:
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
        if getattr(self, "_pending_source", (None,))[0] == identity:
            self._source_preview = None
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
        if not source or not source.get("urls") or not source.get("valid", 0):
            self._message = "此来源无有效缓存；本任务未添加 Tracker，请先获取有效列表"
            self.stateChanged.emit()
            return False
        try:
            prepared = []
            for identity in dict.fromkeys(identities):
                task = self.engine.queue.get_task(identity)
                if not task or "bt" not in task["raw_options"] or task["raw_options"]["bt"].get("private") is not False:
                    raise ValueError("Tracker 列表只能应用到已确认 public BT 任务")
                bt = deepcopy(task["raw_options"]["bt"])
                urls = [url for url in source["urls"] if available(url, bt["profile"])]
                if not urls:
                    raise ValueError("此来源在所选任务的网络模式下没有可用 Tracker")
                bt["trackers"] = edit(bt, "add", text="\n".join(urls), source="imported")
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
        settings = self.globalSettings
        snapshot = {"version": settings["version"], "manual_enabled": settings["manual_enabled"], "url_enabled": settings["url_enabled"],
                    "sources": [], "skipped_unavailable": 0, "skipped_limit": 0}
        additions = []
        if settings["manual_enabled"]:
            parsed = parse_list(settings["manual_text"], bt["profile"])
            additions.append(("manual", parsed["urls"]))
            snapshot["sources"].append({"kind": "manual", "digest": hashlib.sha256(settings["manual_text"].encode("utf-8")).hexdigest()})
        if settings["url_enabled"]:
            status = self.globalSourceStatus(settings["source_url"])
            source = next((item for item in self.sources_data if item["url"] == settings["source_url"]), None)
            if status["cache_valid"] and source:
                additions.append(("imported", source["urls"]))
                snapshot["sources"].append({"kind": "url", "source_id": source["id"], "source_url": source["url"],
                                             "cache_digest": source["digest"], "fetched_at": source["fetched_at"]})
            else:
                snapshot["url_status"] = "NO_VALID_CACHE"
                self._message = "本次未附加 URL 来源：无有效缓存；保留原始种子流程"
        for origin, urls in additions:
            seen = {row["url"] for row in bt["trackers"]["effective"]}
            accepted = []
            for url in urls:
                if not available(url, bt["profile"]):
                    snapshot["skipped_unavailable"] += 1
                elif url not in seen:
                    if len(bt["trackers"]["effective"]) + len(accepted) >= MAX_TRACKERS:
                        snapshot["skipped_limit"] += 1
                    else:
                        accepted.append(url)
                        seen.add(url)
            if accepted:
                bt["trackers"] = edit(bt, "add", text="\n".join(accepted), source=origin)
        if snapshot["skipped_limit"]:
            self._message = "额外 Tracker 超过生效上限，已跳过 " + str(snapshot["skipped_limit"]) + " 项；原始列表保留"
        value["tracker_config"] = bt["trackers"]
        value["global_trackers_snapshot"] = snapshot
        self.stateChanged.emit()
        return value

    @Slot(object)
    def _deliver(self, packet):
        self.pending.pop(packet["key"], None)
        cache_requested = packet["key"] in self.cache_requests
        self.cache_requests.discard(packet["key"])
        if packet["kind"] == "source":
            request = self.source_requests.get(packet["id"])
            if not request or request[0] != packet["key"]:
                return
            self.source_cancel.pop(packet["id"], None)
            self.source_requests.pop(packet["id"], None)
            packet["cancelled"] = packet["cancelled"] or request[1].is_set()
            try:
                packet["cancelled"] |= packet["route"] != self._source_route(packet["route"][0])
            except ValueError:
                packet["cancelled"] = True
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
            foreground = packet["key"] == self.latest_source_key
            if not foreground:
                # Concurrent refreshes may update their own saved record, never another preview.
                source = next((item for item in self.sources_data if item["id"] == packet["id"] and item["url"] == packet["source"]), None)
                if source and not packet["error"]:
                    source.update(deepcopy(packet["value"]))
                    self.settings.set("tracker_sources", self.sources_data, save=True)
                self.stateChanged.emit()
                return
            self._preview_url = packet["source"]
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
                elif cache_requested:
                    self.saveSource()
                self._message = "已获取 Tracker 列表并更新缓存；自动附加开关需保存设置才生效" if cache_requested else "Tracker 列表已解析；预览后可追加到选中 public 任务"
        self.stateChanged.emit()

    def _profile_changed(self):
        switching = self.engine.switching
        owner_state = (self.engine.preview_active, self.engine.creating, switching)
        owner_changed = owner_state != self.input_owner_state
        self.input_owner_state = owner_state
        if self.profile != self.engine.networkProfile or (switching and not self.profile_switching):
            self.profile = self.engine.networkProfile
            self.profile_switching = switching
            self.cancelInputPreview()
            for cancel in self.source_cancel.values():
                cancel.set()
            self._source_preview = None
            self.stateChanged.emit()
        else:
            self.profile_switching = switching
            if self.input_pending and not self.engine.busy and time.monotonic() >= self.input_due:
                self.input_timer.start(0)
            if owner_changed:
                self.stateChanged.emit()

    def _auto_refresh(self):
        if self.closed or self.engine.blocked() or self.engine.switching:
            return
        self._next_metadata()
        settings = self.globalSettings
        for source in self.sources_data:
            if source.get("auto") and time.time() - max(source.get("fetched_at", 0), source.get("last_attempt_at", 0)) >= 86400:
                self._fetch_source(source["url"], settings["fetch_route"], background=True)
        if settings["url_enabled"] and settings["source_url"]:
            source = next((item for item in self.sources_data if item["url"] == settings["source_url"]), None)
            if source is None or time.time() - max(source.get("fetched_at", 0), source.get("last_attempt_at", 0)) >= 86400:
                self._fetch_global_source(settings["source_url"], settings["fetch_route"], background=True)

    @Slot()
    def cancelSources(self):
        for cancel in self.source_cancel.values():
            cancel.set()
        self._source_preview = None
        self.latest_source_key = None
        self.stateChanged.emit()

    def begin_close(self):
        existing = getattr(self, "_close_thread", None)
        if existing is not None and (existing.is_alive() or not self._close_error):
            return existing
        self.closed = True
        self.lifetime.set()
        self.timer.stop()
        self.input_timer.stop()
        self.cancelBatch()
        self.cancelSources()
        self._close_error = ""
        result = {'finished': False, 'error': ''}
        def cleanup():
            try:
                self.pool.shutdown(wait=True, cancel_futures=True)
            except Exception as error:
                self._close_error = type(error).__name__
                result['error'] = self._close_error
            finally:
                result['finished'] = True
        self._close_thread = Thread(target=cleanup, daemon=True, name="bt-import-shutdown")
        self._close_thread.cleanup_result = result
        self._close_thread.start()
        return self._close_thread

    def close(self):
        self.begin_close().join()
