"""Bounded local input preflight; the Host remains the metadata authority."""
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

from .bt_network import validate_sources
from .bt_transfer import MAX_METADATA, no_reparse
from .bt_metainfo import runtime_metainfo


def local_torrent(source):
    """Reject empty, missing, oversized and malformed bencode without a Host request."""
    try:
        path = no_reparse(Path(source))
        if path.suffix.lower() != '.torrent' or not path.is_file() or not 0 < path.stat().st_size <= MAX_METADATA:
            return False
        with path.open('rb') as stream:
            blob = stream.read(MAX_METADATA + 1)
        if len(blob) > MAX_METADATA:
            return False
        value, _, _ = runtime_metainfo(blob)
        info = value.get(b'info') if isinstance(value, dict) else None
        return (isinstance(info, dict) and isinstance(info.get(b'name'), bytes)
                and type(info.get(b'piece length')) is int and info[b'piece length'] > 0
                and (isinstance(info.get(b'pieces'), bytes) or info.get(b'meta version') == 2)
                and (type(info.get(b'length')) is int or isinstance(info.get(b'files'), list)
                     or isinstance(info.get(b'file tree'), dict)))
    except (OSError, ValueError, IndexError, RecursionError):
        return False


def valid_magnet(source, profile, trackers=()):
    try:
        if not isinstance(source, str) or len(source) > 16384 or not source.startswith('magnet:?'):
            return False
        fields = parse_qsl(urlsplit(source).query, keep_blank_values=True)
        identities = [value for key, value in fields if key == 'xt']
        if not identities or not all(re.fullmatch(r'urn:btih:(?:[0-9a-fA-F]{40}|[A-Za-z2-7]{32})|urn:btmh:1220[0-9a-fA-F]{64}', value) for value in identities):
            return False
        validate_sources(profile, source, trackers)
        return True
    except ValueError:
        return False
