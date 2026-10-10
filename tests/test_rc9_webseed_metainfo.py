"""Web seed metadata is validated and preserved, never a runtime source."""
import hashlib

import pytest

from mediadock.core.bt_errors import BtMetainfoError
from mediadock.core.bt_metainfo import runtime_metainfo, validate_web_seeds, validate_nodes, original_trackers
from test_bt_metainfo_rc5 import encode


@pytest.mark.parametrize("extra", [
    {b"url-list": b"https://seed.example.invalid/a?test=Exact%2F"},
    {b"url-list": [b"http://127.0.0.1/owned", b"https://seed.example.invalid/owned"]},
    {b"httpseeds": [b"https://seed.example.invalid/a"]},
    {b"url-list": [], b"httpseeds": []},
    {b"url-list": [b"https://seed.example.invalid/a"], b"httpseeds": [b"http://127.0.0.1/owned"]},
    {b"url-list": [b"ftp://seed.example.invalid/a", b"sftp://seed.example.invalid/b"]},
    {b"url-list": b"custom+test://seed.example.invalid/a#fragment"},
])
def test_raw_projection_is_exact_except_ignored_top_level_sources(extra):
    # Intentionally noncanonical order: reencoding the info would change v1.
    info = b"d4:name1:x6:lengthi3e12:piece lengthi16384e6:pieces20:" + hashlib.sha1(b"own").digest() + b"e"
    base = b"4:info" + info + b"8:announce" + encode(b"https://tracker.example.invalid/a?passkey=Exact%2F")
    additions = b"".join(encode(key) + encode(value) for key, value in extra.items())
    blob = b"d" + base + b"5:nodes" + encode([[b"198.51.100.7", 6881]]) + additions + b"e"
    saved = hashlib.sha256(blob).digest()
    value, safe, raw_info = runtime_metainfo(blob)
    validate_nodes(value)
    counts = validate_web_seeds(value)
    assert safe == b"d" + base + b"e" and raw_info == info
    assert runtime_metainfo(safe)[2] == info
    assert original_trackers(blob) == [{"url": "https://tracker.example.invalid/a?passkey=Exact%2F", "tier": 0}]
    assert value[b"info"][b"pieces"] == hashlib.sha1(b"own").digest()
    assert hashlib.sha256(blob).digest() == saved and sum(counts.values()) <= 2
    assert not any(key in runtime_metainfo(safe)[0] for key in (b"nodes", b"url-list", b"httpseeds"))


@pytest.mark.parametrize("extra", [
    {b"url-list": 1}, {b"url-list": {}}, {b"url-list": [1]}, {b"url-list": [b""]},
    {b"url-list": [b"https://seed.example.invalid/" + b"a" * 8192]},
    {b"url-list": [b"https://seed.example.invalid/a"] * 201},
    {b"url-list": [b"https://seed.example.invalid/a"] * 100, b"httpseeds": [b"https://seed.example.invalid/b"] * 101},
    {b"httpseeds": b"https://seed.example.invalid/a"}, {b"httpseeds": [b"bad"]},
    {b"httpseeds": [b"ftp://seed.example.invalid/a"]}, {b"httpseeds": [b"https://seed.example.invalid:0/a"]},
    {b"url-list": [b"https://seed.example.invalid/a\n"]}, {b"url-list": [b"https://seed.example.invalid/\xff"]},
    {b"url-list": [b"https://[invalid/a"]}, {b"url-list": [b"https:///missing-host"]},
])
def test_malformed_or_oversize_web_seed_has_metainfo_error(extra):
    with pytest.raises(BtMetainfoError, match="metainfo") as caught:
        validate_web_seeds(extra)
    assert caught.value.code == "invalid_metainfo"
