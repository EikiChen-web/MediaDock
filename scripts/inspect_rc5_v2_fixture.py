"""Offline diagnosis of generated fixture layout, no session or file writes."""
import hashlib
import json
import libtorrent as lt

assert lt.__version__ == '2.1.1.0'
layer = hashlib.sha256(b'a' * 16384).digest() + hashlib.sha256(b'abc').digest()
root = hashlib.sha256(layer).digest()
for name in (b'RC5-Owned.bin', b'RC5-Owned'):
    for leaf in (b'RC5-Owned.bin', b'a.bin'):
        blob = lt.bencode({b'info': {b'name': name, b'piece length': 16384, b'meta version': 2,
            b'file tree': {leaf: {b'': {b'length': 16387, b'pieces root': root}}}}, b'piece layers': {root: layer}})
        ti = lt.torrent_info(blob)
        fs = ti.files()
        print(json.dumps({'name': name.decode(), 'leaf': leaf.decode(), 'files': [
            {'path': fs.file_path(i), 'pad': bool(fs.file_flags(i) & lt.file_storage.flag_pad_file)}
            for i in range(fs.num_files())]}))
