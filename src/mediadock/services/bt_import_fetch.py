"""Bounded, explicit-profile metainfo/list reads. No ambient proxy or cookies."""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import closing
import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
from threading import Event, Lock, Thread
import time
from urllib.parse import urljoin, urlsplit
import zlib

from mediadock.core.bt_network import validate_profile
from mediadock.core.file_transfer import validate_http_proxy, validate_url
from mediadock.services.import_dns import resolve_ipv4


class ImportFailure(ValueError):
    pass


def checked_url(value, profile, *, tracker_proxy=False):
    try:
        value = validate_url(value)
        p = urlsplit(value)
        host = p.hostname.encode("idna").decode("ascii")
        port = p.port if p.port is not None else (443 if p.scheme == "https" else 80)
        if not port or p.netloc.endswith(":") or p.fragment or p.username is not None or p.password is not None or ":" in host:
            raise ValueError()
        if tracker_proxy and p.scheme != "https":
            raise ImportFailure("HTTP 代理仅支持获取 HTTPS Tracker 文本来源")
        if profile["mode"] == "loopback" and not tracker_proxy:
            if host != "127.0.0.1":
                raise ValueError()
        else:
            try:
                address = ipaddress.IPv4Address(host)
                if not address.is_global or address.is_multicast:
                    raise ValueError()
            except ipaddress.AddressValueError:
                name = host.lower().rstrip(".")
                if ("." not in name or name.endswith((".local", ".internal", ".localhost", ".localdomain", ".lan", ".home", ".corp", ".arpa"))
                        or len(name) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in name.split("."))
                        or re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", name)):
                    raise ValueError()
        return value, host, port
    except ImportFailure:
        raise
    except (ValueError, UnicodeError, AttributeError):
        raise ImportFailure("导入 URL 或网络地址策略拒绝；仅支持无认证 HTTP/HTTPS") from None


def _recv(sock, count):
    data = bytearray()
    while len(data) < count:
        part = sock.recv(count - len(data))
        if not part:
            raise ImportFailure("SOCKS5 连接提前结束")
        data.extend(part)
    return bytes(data)


class ReadBudget:
    """An absolute deadline also interrupts buffered header/chunk/TLS reads."""
    def __init__(self, cancel, deadline):
        self.cancel, self.deadline = cancel, deadline
        self.done, self.lock = Event(), Lock()
        self.socket = None
        self.thread = Thread(target=self._watch, name="bt-import-deadline", daemon=True)
        self.thread.start()

    def check(self):
        if self.cancel.is_set() or time.monotonic() >= self.deadline:
            raise ImportFailure("导入已取消或超时")

    def attach(self, sock):
        with self.lock:
            self.socket = sock
            try:
                self.check()
            except ImportFailure:
                sock.close()
                raise
        return sock

    def _watch(self):
        while not self.done.wait(.025):
            if self.cancel.is_set() or time.monotonic() >= self.deadline:
                with self.lock:
                    if self.socket:
                        try:
                            self.socket.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                        self.socket.close()
                return

    def close(self):
        self.done.set()
        self.thread.join()


def connect_socket(host, port, profile, timeout, budget=None):
    def connect(ip, target_port):
        if budget is None:
            return socket.create_connection((ip, target_port), timeout=timeout)
        sock = budget.attach(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        try:
            sock.settimeout(timeout)
            sock.connect((ip, target_port))
            budget.check()
            return sock
        except Exception:
            sock.close()
            raise
    if profile["mode"] == "socks5":
        sock = connect(profile["proxy_host"], profile["proxy_port"])
        try:
            sock.sendall(b"\x05\x01\x00")
            if _recv(sock, 2) != b"\x05\x00":
                raise ImportFailure("SOCKS5 无认证协商失败；不会回退直连")
            encoded = host.encode("idna")
            if len(encoded) > 255:
                raise ImportFailure("SOCKS5 主机名超限")
            # ATYP domain: no GUI-process DNS for the source hostname.
            sock.sendall(b"\x05\x01\x00\x03" + bytes([len(encoded)]) + encoded + port.to_bytes(2, "big"))
            reply = _recv(sock, 4)
            if reply[:3] != b"\x05\x00\x00":
                raise ImportFailure("SOCKS5 请求失败；不会回退直连")
            length = 4 if reply[3] == 1 else 16 if reply[3] == 4 else _recv(sock, 1)[0] if reply[3] == 3 else 0
            if not length:
                raise ImportFailure("SOCKS5 响应无效")
            _recv(sock, length + 2)
            return sock
        except Exception:
            sock.close()
            raise
    try:
        ips = [str(ipaddress.IPv4Address(host))]
    except ipaddress.AddressValueError:
        if budget is None:
            raise ImportFailure("Direct DNS 需要有界请求上下文") from None
        ips = resolve_ipv4(host, budget.cancel, budget.deadline)
    if profile["mode"] == "direct" and any(ipaddress.IPv4Address(ip) in ipaddress.IPv4Network("198.18.0.0/15") for ip in ips):
        raise ImportFailure("Direct DNS 返回 Fake-IP 保留地址，无法直连")
    if not ips or any((ip != "127.0.0.1" if profile["mode"] == "loopback" else not ipaddress.IPv4Address(ip).is_global) for ip in ips):
        raise ImportFailure("导入目标地址策略拒绝")
    # Pin the checked address, avoiding a second resolve at connect time.
    return connect(ips[0], port)


@dataclass(frozen=True)
class FetchResult:
    body: bytes
    etag: str
    modified: str
    digest: str
    not_modified: bool = False


def tracker_proxy_endpoint(value):
    value = validate_http_proxy(value)
    if not value:
        raise ImportFailure("尚未配置 HTTP 代理，请先保存网络设置")
    parsed = urlsplit(value)
    if ":" in parsed.hostname:
        raise ImportFailure("当前列表获取仅支持 IPv4 HTTP 代理端点")
    return parsed.hostname, parsed.port or 80


def _tracker_tunnel(endpoint, host, port, budget, timeout):
    proxy_host, proxy_port = endpoint
    # Resolve only the explicitly selected proxy. CONNECT carries the target name.
    try:
        if proxy_host.lower() == "localhost":
            address = "127.0.0.1"
        else:
            try:
                address = str(ipaddress.IPv4Address(proxy_host))
            except ipaddress.AddressValueError:
                address = resolve_ipv4(proxy_host, budget.cancel, budget.deadline)[0]
        tunnel = http.client.HTTPConnection(proxy_host, proxy_port, timeout=timeout)
        tunnel.set_tunnel(host, port)
        with closing(tunnel):
            tunnel.sock = budget.attach(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            tunnel.sock.settimeout(timeout)
            tunnel.sock.connect((address, proxy_port))
            tunnel._tunnel()
            sock, tunnel.sock = tunnel.sock, None
            return sock
    except (OSError, IndexError, ValueError, http.client.HTTPException):
        budget.check()
        raise ImportFailure("配置的 HTTP 代理不可用或拒绝 CONNECT；未回退直连") from None


def fetch(value, profile, cancel, *, limit, etag="", modified="", total_timeout=20, tracker_proxy=None):
    profile = validate_profile(profile)
    deadline = time.monotonic() + total_timeout
    budget = ReadBudget(cancel, deadline)
    try:
        endpoint = tracker_proxy_endpoint(tracker_proxy) if tracker_proxy is not None else None
        return _fetch(value, profile, cancel, limit=limit, etag=etag, modified=modified, budget=budget, endpoint=endpoint)
    finally:
        budget.close()


def _fetch(value, profile, cancel, *, limit, etag, modified, budget, endpoint):
    deadline = budget.deadline
    current = value
    for redirect in range(6):
        if cancel.is_set() or time.monotonic() >= deadline:
            raise ImportFailure("导入已取消或超时")
        current, host, port = checked_url(current, profile, tracker_proxy=bool(endpoint))
        parsed = urlsplit(current)
        connection = http.client.HTTPConnection(host, port, timeout=min(5, max(.01, deadline-time.monotonic())))
        response = None
        try:
            sock = (_tracker_tunnel(endpoint, host, port, budget, connection.timeout) if endpoint else
                    connect_socket(host, port, profile, connection.timeout, budget))
            connection.sock = sock
            if parsed.scheme == "https":
                connection.sock = budget.attach(ssl.create_default_context().wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False))
                connection.sock.do_handshake()
            connection.sock.settimeout(min(3, max(.01, deadline-time.monotonic())))
            headers = {"Accept-Encoding": "identity", "User-Agent": "MediaDock-Import/1"}
            for key, token in (("If-None-Match", etag), ("If-Modified-Since", modified)):
                if token and len(token) <= 256 and not any(ord(c) < 32 or ord(c) == 127 for c in token):
                    headers[key] = token
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            budget.check()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location", "")
                if not location or redirect == 5:
                    raise ImportFailure("导入重定向为空或超限")
                target = urljoin(current, location)
                if parsed.scheme == "https" and urlsplit(target).scheme != "https":
                    raise ImportFailure("拒绝 HTTPS 降级重定向")
                checked_url(target, profile, tracker_proxy=bool(endpoint))
                current = target
                # Validators belong to the source, not a different redirect.
                etag = modified = ""
                continue
            if response.status == 304:
                if not etag and not modified:
                    raise ImportFailure("导入收到无缓存条件的 304")
                return FetchResult(b"", etag, modified, "", True)
            if response.status != 200:
                raise ImportFailure("导入 HTTP 错误：%d；本版不支持认证/Cookie" % response.status)
            encoding = response.getheader("Content-Encoding", "identity").lower()
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
            if encoding not in {"identity", "gzip", ""}:
                raise ImportFailure("导入响应压缩格式不受支持")
            length = response.getheader("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) > limit):
                raise ImportFailure("导入响应体积无效或超限")
            body = bytearray()
            wire = 0
            while True:
                if cancel.is_set() or time.monotonic() >= deadline:
                    raise ImportFailure("导入已取消或超时")
                if connection.sock is not None:
                    connection.sock.settimeout(min(3, max(.01, deadline-time.monotonic())))
                chunk = response.read1(min(65536, limit-wire+1))
                wire += len(chunk)
                if wire > limit:
                    raise ImportFailure("导入网络读取量超限")
                if not chunk:
                    break
                body.extend(decoder.decompress(chunk, limit-len(body)+1) if decoder else chunk)
                if len(body) > limit or (decoder and decoder.unconsumed_tail):
                    raise ImportFailure("导入解压体积超限")
            if length is not None and wire != int(length):
                raise ImportFailure("导入响应被截断")
            if decoder and (not decoder.eof or decoder.unused_data):
                raise ImportFailure("导入压缩响应被截断或含多余内容")
            if not body:
                raise ImportFailure("导入响应为空")
            budget.check()
            def validator(name):
                token = response.getheader(name, "")
                return token if len(token) <= 256 and not any(ord(c) < 32 or ord(c) == 127 for c in token) else ""
            return FetchResult(bytes(body), validator("ETag"), validator("Last-Modified"), hashlib.sha256(body).hexdigest())
        except ImportFailure:
            raise
        except ssl.SSLError:
            budget.check()
            raise ImportFailure("导入 TLS 握手或证书验证失败") from None
        except (OSError, http.client.HTTPException, UnicodeError, ValueError, zlib.error):
            budget.check()
            raise ImportFailure("导入网络/TLS/响应错误；不会回退直连") from None
        finally:
            if response is not None:
                response.close()
            connection.close()
    raise ImportFailure("导入重定向超限")
