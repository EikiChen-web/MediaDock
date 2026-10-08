"""Explicit, credential-free BT profiles. No native session is created here."""
from __future__ import annotations

from copy import deepcopy
import ipaddress
import re
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from .bt_errors import BtInputError, BtInvalidTracker, BtUnsupportedTracker, BtProfileTrackerUnavailable
from mediadock.version import APP_VERSION

MODES = {"loopback", "direct", "socks5"}
BOOTSTRAP = "dht.libtorrent.org:25401"
PROTOCOL = 3
HOST_VERSION = APP_VERSION


def valid_host_version(value):
    return isinstance(value, str) and bool(re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?", value))


def default_profile():
    return {"schema": 1, "id": "0" * 32, "generation": "0" * 32,
            "mode": "loopback", "public_enabled": False, "proxy_host": "", "proxy_port": 0,
            "listen_port": 0, "dht": False, "pex": False, "udp_tracker": False,
            "tcp": True, "utp": False, "ipv6": False}


def validate_profile(value):
    if not isinstance(value, dict) or set(value) != set(default_profile()):
        raise BtInputError("BT 网络配置字段不受支持")
    p = deepcopy(value)
    if type(p["schema"]) is not int or p["schema"] != 1 or any(not isinstance(p[k], str) or not re.fullmatch(r"[0-9a-f]{32}", p[k]) for k in ("id", "generation")):
        raise BtInputError("BT 网络配置身份无效")
    if not isinstance(p["mode"], str) or p["mode"] not in MODES:
        raise BtInputError("BT 网络模式无效")
    for k in ("public_enabled", "dht", "pex", "udp_tracker", "tcp", "utp", "ipv6"):
        if type(p[k]) is not bool:
            raise BtInputError("BT 网络开关无效")
    if not p["tcp"] or p["utp"] or p["ipv6"]:
        raise BtInputError("本版仅开放已验证的 IPv4 / TCP peer；uTP 和 IPv6 未开放")
    if type(p["listen_port"]) is not int or not 0 <= p["listen_port"] <= 65535:
        raise BtInputError("BT 监听端口无效")
    if p["mode"] != "loopback" and not p["public_enabled"]:
        raise BtInputError("启用公网 BT 需要明确确认")
    if p["mode"] != "direct" and any(p[k] for k in ("dht", "pex", "udp_tracker")):
        raise BtInputError("此模式不支持 DHT / PEX / UDP tracker")
    if p["mode"] == "socks5":
        try:
            if not isinstance(p["proxy_host"], str):
                raise ValueError()
            host = ipaddress.IPv4Address(p["proxy_host"])
        except (ValueError, TypeError):
            raise BtInputError("SOCKS5 代理需填写 IPv4 地址；不支持 userinfo 或认证") from None
        if host.is_unspecified or host.is_multicast or host.is_link_local:
            raise BtInputError("SOCKS5 代理地址无效")
        if type(p["proxy_port"]) is not int or not 0 < p["proxy_port"] <= 65535 or p["listen_port"]:
            raise BtInputError("SOCKS5 端口无效；此模式不提供入站监听")
    elif p["proxy_host"] != "" or p["proxy_port"] != 0:
        raise BtInputError("非代理模式不能保留代理 endpoint")
    return p


def new_profile(mode, *, consent=False, proxy_host="", proxy_port=0, listen_port=0,
                dht=False, pex=False, udp_tracker=False):
    p = default_profile()
    p.update(id=uuid4().hex, generation=uuid4().hex, mode=mode, public_enabled=consent,
             proxy_host=proxy_host, proxy_port=proxy_port, listen_port=listen_port,
             dht=dht, pex=pex, udp_tracker=udp_tracker)
    return validate_profile(p)


def task_profile(bt):
    if "profile" in bt:
        return validate_profile(bt["profile"])
    if bt.get("network") == "loopback":
        return default_profile()
    raise BtInputError("旧 BT 任务未确认网络配置；请在详情中明确应用当前 profile")


def validate_sources(profile, magnet="", trackers=(), *, explicit_peers=False):
    p = validate_profile(profile)
    peers = []
    if magnet:
        if len(magnet) > 16384 or not magnet.startswith("magnet:?"):
            raise BtInputError("无效磁力链接")
        fields = parse_qsl(urlsplit(magnet).query, keep_blank_values=True)
        if any(k not in {"xt", "dn", "tr", "x.pe"} for k, _ in fields):
            raise BtInputError("不支持磁力链接的外部获取字段")
        trackers = [*trackers, *(v for k, v in fields if k == "tr")]
        for k, v in fields:
            if k == "x.pe":
                host, _, port = v.rpartition(":")
                try:
                    address = ipaddress.IPv4Address(host)
                    valid = port.isdecimal() and 0 < int(port) < 65536
                except ValueError:
                    valid = False
                if not valid or address.is_unspecified or address.is_multicast or address.is_link_local:
                    raise BtInputError("x.pe 必须是有效 IPv4 peer endpoint")
                if p["mode"] == "loopback" and str(address) != "127.0.0.1":
                    raise BtInputError("本机演示禁止非本机 peer")
                peers.append([str(address), int(port)])
    allowed = []
    for value in trackers:
        try:
            parsed = urlsplit(value)
            valid = parsed.scheme and parsed.hostname and not parsed.fragment
            if parsed.port is not None and not 0 < parsed.port < 65536:
                valid = False
        except (ValueError, TypeError):
            valid = False
        if not valid or len(value) > 8192 or any(ord(c) <= 32 or ord(c) == 127 for c in value):
            raise BtInvalidTracker("Tracker 地址格式无效")
        if parsed.scheme not in {"http", "https", "udp"}:
            raise BtUnsupportedTracker("本版不支持此 Tracker 协议")
        if parsed.username is not None or parsed.password is not None:
            raise BtUnsupportedTracker("本版不支持 Tracker URL 用户名/密码认证")
        if ":" in parsed.hostname:
            raise BtUnsupportedTracker("本版 BT 尚未开放 IPv6 tracker")
        if p["mode"] == "loopback" and parsed.hostname != "127.0.0.1":
            raise BtProfileTrackerUnavailable("本机演示禁止非本机 tracker")
        if parsed.scheme != "udp" or p["udp_tracker"]:
            allowed.append(value)
    if trackers and not allowed and not peers and not explicit_peers and not p["dht"]:
        raise BtProfileTrackerUnavailable("当前 BT 模式不支持仅 UDP tracker 的资源；不会直连 UDP")
    return peers, allowed


def session_settings(profile):
    p = validate_profile(profile)
    proxy = p["mode"] == "socks5"
    loopback = p["mode"] == "loopback"
    return {
        "listen_interfaces": "" if proxy else ("127.0.0.1:" if loopback else "0.0.0.0:") + str(p["listen_port"]),
        "outgoing_interfaces": "127.0.0.1" if loopback else "",
        "listen_system_port_fallback": False, "max_retry_port_bind": 0,
        "enable_incoming_tcp": not proxy, "enable_outgoing_tcp": True,
        "enable_incoming_utp": False, "enable_outgoing_utp": False,
        "enable_dht": p["dht"], "dht_bootstrap_nodes": BOOTSTRAP if p["dht"] else "",
        "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False,
        "proxy_type": 2 if proxy else 0, "proxy_hostname": p["proxy_host"], "proxy_port": p["proxy_port"],
        "proxy_username": "", "proxy_password": "", "proxy_hostnames": True,
        "proxy_peer_connections": True, "proxy_tracker_connections": True,
        "validate_https_trackers": True, "ssrf_mitigation": True,
        "announce_to_all_tiers": False, "announce_to_all_trackers": False,
        "allow_multiple_connections_per_ip": loopback, "close_redundant_connections": False,
        "connections_limit": 80, "alert_queue_size": 2000,
    }
