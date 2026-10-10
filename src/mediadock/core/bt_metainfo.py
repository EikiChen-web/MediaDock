"""Validate ignored discovery/web seed hints without using any endpoint."""
import ipaddress
import re
from urllib.parse import urlsplit

from .bt_errors import BtMetainfoError
from .bt_transfer import MAX_METADATA

MAX_NODES = 256
MAX_WEB_SEEDS = 200


def original_trackers(blob):
    """Preserve raw BEP 12 ordering/tiers, including unusable URLs.

    announce-list takes precedence over announce, as in the native loader.
    Original bytes remain the authority for both fields. Surrogate escaping
    retains non-UTF8 URL bytes reversibly; URL validation excludes them at use.
    """
    value, _, _ = runtime_metainfo(blob)
    tiers = value.get(b"announce-list")
    if tiers is None:
        tiers = [[value[b"announce"]]] if b"announce" in value else []
    if not isinstance(tiers, list) or len(tiers) > 256:
        raise BtMetainfoError("metainfo Tracker tiers 类型无效或超限")
    result = []
    for tier, urls in enumerate(tiers):
        if not isinstance(urls, list):
            raise BtMetainfoError("metainfo Tracker tier 必须是列表")
        for url in urls:
            if not isinstance(url, bytes) or len(url) > 8192:
                raise BtMetainfoError("metainfo Tracker 条目类型无效或长度超限")
            result.append({"url": url.decode("utf-8", "surrogateescape"), "tier": tier})
            if len(result) > 200:
                raise BtMetainfoError("metainfo Tracker 条目超限（最多 200）")
    return result


def runtime_metainfo(blob):
    """Copy raw spans, isolating only nodes and unsupported web seed sources.

    Never reserialize the info dictionary, pieces, tiers or passkeys. The
    projection is only for native loading; original bytes remain authoritative.
    """
    if not isinstance(blob, bytes) or not 0 < len(blob) <= MAX_METADATA:
        raise BtMetainfoError("metainfo 为空或大小超限")
    count, spans, info_bytes = 0, [], b""

    def decode(position, depth=0):
        nonlocal count, info_bytes
        count += 1
        if depth > 64 or count > 100000 or position >= len(blob):
            raise BtMetainfoError("metainfo 层级、条目数超限或数据截断")
        token = blob[position:position + 1]
        if token == b'i':
            end = blob.index(b'e', position)
            text = blob[position + 1:end]
            if not re.fullmatch(rb'(?:0|-?[1-9][0-9]*)', text) or len(text) > 20:
                raise BtMetainfoError("metainfo 整数编码无效")
            return int(text), end + 1
        if token in (b'd', b'l'):
            value = {} if token == b'd' else []
            position += 1
            while blob[position:position + 1] != b'e':
                start = position
                key, position = decode(position, depth + 1)
                if token == b'd':
                    if not isinstance(key, bytes) or key in value:
                        raise BtMetainfoError("metainfo 字典键类型无效或重复")
                    child_start = position
                    child, position = decode(position, depth + 1)
                    value[key] = child
                    if depth == 0:
                        if key == b'info':
                            info_bytes = blob[child_start:position]
                        if key not in (b'nodes', b'url-list', b'httpseeds'):
                            spans.append(blob[start:position])
                else:
                    value.append(key)
            return value, position + 1
        end = blob.index(b':', position)
        text = blob[position:end]
        if not re.fullmatch(rb'(?:0|[1-9][0-9]*)', text) or len(text) > 8:
            raise BtMetainfoError("metainfo 字符串长度编码无效")
        size = int(text)
        end += 1
        if end + size > len(blob):
            raise BtMetainfoError("metainfo 字符串数据截断")
        return blob[end:end + size], end + size

    try:
        value, end = decode(0)
        if end != len(blob) or not isinstance(value, dict):
            raise BtMetainfoError("metainfo 必须是完整顶层字典")
        return value, b'd' + b''.join(spans) + b'e', info_bytes
    except BtMetainfoError:
        raise
    except (ValueError, IndexError, RecursionError):
        raise BtMetainfoError("metainfo bencode 结构无效或数据截断") from None


def validate_nodes(value):
    if b"nodes" not in value:
        return
    nodes = value[b"nodes"]
    if not isinstance(nodes, list):
        raise BtMetainfoError("metainfo nodes 必须是节点列表")
    if len(nodes) > MAX_NODES:
        raise BtMetainfoError("metainfo nodes 数量超限（最多 256）")
    for node in nodes:
        if not isinstance(node, list) or len(node) != 2:
            raise BtMetainfoError("metainfo nodes 每项必须是 [主机, 端口]")
        host, port = node
        if not isinstance(host, bytes) or not 0 < len(host) <= 253:
            raise BtMetainfoError("metainfo nodes 主机为空、类型无效或长度超限")
        if type(port) is not int or not 1 <= port <= 65535:
            raise BtMetainfoError("metainfo nodes 端口必须是 1–65535 的整数")
        try:
            text = host.decode("utf-8", "strict")
            try:
                ipaddress.ip_address(text)
                if "%" in text:
                    raise ValueError()
            except ValueError:
                ascii_host = text.encode("idna").decode("ascii").removesuffix(".")
                if len(ascii_host) > 253 or not all(
                    re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                    for label in ascii_host.split(".")
                ):
                    raise ValueError()
        except (UnicodeError, ValueError):
            raise BtMetainfoError("metainfo nodes 主机必须是合法 IP 或主机名") from None


def validate_web_seeds(value):
    """Structural URI validation only; no DNS, fetch or profile admission.

    These sources never reach the native runtime. Address/authentication data
    stays only in the original metainfo, and is not projected to UI or logs.
    """
    counts = {}
    for key in (b"url-list", b"httpseeds"):
        entries = value.get(key, [])
        if key == b"url-list" and isinstance(entries, bytes):
            entries = [entries]
        label = key.decode("ascii")
        if not isinstance(entries, list):
            raise BtMetainfoError("metainfo " + label + " 必须是 URL 列表")
        counts[label] = len(entries)
        if sum(counts.values()) > MAX_WEB_SEEDS:
            raise BtMetainfoError("metainfo Web seed 数量超限（最多 200）")
        for entry in entries:
            if not isinstance(entry, bytes) or not 0 < len(entry) <= 8192:
                raise BtMetainfoError("metainfo " + label + " URL 类型无效、为空或长度超限")
            try:
                text = entry.decode("utf-8", "strict")
                if any(ord(character) <= 32 or ord(character) == 127 for character in text):
                    raise ValueError()
                uri = urlsplit(text)
                # BEP 19 permits FTP and other schemes. Unsupported transport
                # is not malformed metadata: every source is isolated below.
                # BEP 17 describes HTTP endpoints specifically.
                if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9+.-]*", uri.scheme)
                        or not uri.hostname
                        or (key == b"httpseeds" and uri.scheme.lower() not in {"http", "https"})):
                    raise ValueError()
                if uri.port is not None and not 1 <= uri.port <= 65535:
                    raise ValueError()
            except (ValueError, UnicodeError):
                raise BtMetainfoError("metainfo " + label + " URL 结构无效") from None
    return counts
