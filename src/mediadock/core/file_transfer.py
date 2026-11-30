"""Versioned HTTP task data, independent of media metadata and site adapters."""
from __future__ import annotations

import ntpath
from pathlib import Path
import re
import secrets
from urllib.parse import unquote, urlsplit, urlunsplit
from uuid import uuid4

NAMESPACE = "file_transfer"
ENGINE = "aria2_http"
HTTP_RETRY_POLICY = {"max_tries": 8, "retry_wait": 1, "timeout": 60,
                     "connect_timeout": 10, "source_timeout": 30, "recoveries": 2,
                     "max_retry_after": 10}


def engine_id(task: dict) -> str:
    options = task.get("raw_options") or {}
    if "bt" in options:
        bt = options["bt"]
        if (not isinstance(bt, dict) or bt.get("schema") != 1
                or NAMESPACE in options or bt.get("engine") != "libtorrent_bt"):
            raise ValueError("不支持的 BT 引擎数据版本")
        return "libtorrent_bt"
    transfer = options.get(NAMESPACE)
    if transfer is None:
        from mediadock.core.queue_identity import task_identity
        return task_identity(task)[0]
    if not isinstance(transfer, dict) or transfer.get("schema") != 1:
        raise ValueError("不支持的下载引擎数据版本")
    return str(transfer.get("engine", "unsupported"))


def is_file_task(task: dict) -> bool:
    return isinstance((task.get("raw_options") or {}).get(NAMESPACE), dict)


def validate_url(url: str) -> str:
    url = str(url).strip()
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.fragment or any(ord(c) < 33 or c == "\\" for c in url)):
            raise ValueError
        parsed.port
        url.encode("ascii")
    except (ValueError, UnicodeError):
        raise ValueError("无效 URL：仅支持无凭据的 HTTP/HTTPS 直链（非 ASCII 请先 URL 编码）") from None
    return url


def display_url(url: str) -> str:
    parsed = urlsplit(validate_url(url))
    return urlunsplit((parsed.scheme, parsed.netloc, "/…", "", ""))


def validate_filename(name: str) -> str:
    name = str(name)
    if (not name or name in {".", ".."} or len(name) > 180
            or name[-1] in " ." or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name)
            or re.match(r"(?i)^(CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", name)):
        raise ValueError("无效文件名：请填写不含路径或 Windows 保留字符的文件名")
    return name


def suggested_filename(url: str) -> str:
    return validate_filename(unquote(urlsplit(validate_url(url)).path.rsplit("/", 1)[-1]))


def target_identity(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(str(Path(path).resolve())))


def validate_http_proxy(proxy: str) -> str:
    proxy = str(proxy).strip()
    if not proxy:
        return ""
    try:
        parsed = urlsplit(proxy)
        if (parsed.scheme != "http" or not parsed.hostname or parsed.path
                or parsed.query or parsed.fragment or parsed.username is not None
                or parsed.password is not None or parsed.port == 0
                or any(ord(c) < 33 or c == "\\" for c in proxy)):
            raise ValueError
        proxy.encode("ascii")
    except (ValueError, UnicodeError):
        raise ValueError("代理设置无效：仅支持无账号密码、路径或 query 的 HTTP 代理地址") from None
    return proxy


def make_file_task(url: str, directory: str, filename: str, *, connections: int = 4,
                   proxy: str = "", expected_sha256: str = "") -> dict:
    url = validate_url(url)
    filename = validate_filename(filename)
    if connections not in {1, 4, 8}:
        raise ValueError("每文件连接数只能为 1、4 或 8")
    root = Path(directory).expanduser()
    if not root.is_absolute():
        raise ValueError("保存目录必须是绝对路径")
    root = root.resolve()
    proxy = validate_http_proxy(proxy)
    if expected_sha256 and not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("预期 SHA256 必须为 64 位十六进制")
    task_id = str(uuid4())
    work = root / ".mediadock-parts" / task_id
    transfer = {
        "schema": 1, "engine": ENGINE, "original_url": url,
        "display_url": display_url(url), "directory": str(root), "filename": filename,
        "target": str(root / filename), "work_dir": str(work),
        "part": str(work / "payload.part"), "connections": connections,
        "network": {"mode": "proxy" if proxy else "direct", "proxy": proxy},
        "gid": secrets.token_hex(8), "attempt": 0, "validator": {},
        "expected_sha256": expected_sha256.lower(),
    }
    return {"id": task_id, "url": url, "title": filename, "media_title": filename,
            "expected_filename": filename, "output_path": str(root), "site": "generic",
            "proxy_mode": "direct", "cookie_mode": "none", "kind": "single",
            "raw_options": {NAMESPACE: transfer}}


def assert_target_available(task: dict, others: list[dict]) -> None:
    if not is_file_task(task):
        return
    target = task["raw_options"][NAMESPACE]["target"]
    identity = target_identity(target)
    if Path(target).exists():
        raise ValueError("目标冲突：文件已存在，请选择新文件名；不会覆盖或接管")
    from mediadock.core.bt_transfer import bt_layout_schema, bt_owned_target_keys, normalize_windows_path_key, _paths_overlap
    bt_key = normalize_windows_path_key(target)
    for other in others:
        if other.get("id") == task.get("id"):
            continue
        if is_file_task(other) and other.get("status", "pending") not in {"completed", "cancelled", "skipped"}:
            candidate = other["raw_options"][NAMESPACE]["target"]
            if target_identity(candidate) == identity:
                raise ValueError("目标冲突：另一个未完成任务已占用此路径")
        other_bt = (other.get("raw_options") or {}).get("bt")
        if isinstance(other_bt, dict) and bt_layout_schema(other_bt) == 2:
            if any(_paths_overlap(bt_key, owned) for owned in bt_owned_target_keys(other_bt)):
                raise ValueError("目标冲突：已有 BT 任务占用此路径")
