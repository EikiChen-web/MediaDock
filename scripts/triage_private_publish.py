"""Produce redacted context for manual classification, not automatic clearance."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from audit_private_publish import ROOT, git, snapshot

def context(data, offset):
    start = data.rfind(b'\n', 0, offset) + 1
    end = data.find(b'\n', offset)
    if end < 0: end = len(data)
    line = data[start:end]
    urls = re.findall(rb'''(?:https?|socks5h?)://[^\s"'<>]+''', line)
    classes = []
    for url in urls:
        try:
            host = urlsplit(url.decode('utf-8', 'replace')).hostname or ''
            kind = 'loopback' if host in {'localhost', '127.0.0.1', '::1'} else 'reserved_example' if host in {'example.com', 'example.net', 'example.org'} or host.endswith(('.example', '.invalid', '.test', '.example.com', '.example.net', '.example.org')) else 'other_requires_review'
        except ValueError:
            kind = 'invalid_url_syntax'
        classes.append(kind)
    functions = list(re.finditer(rb'(?m)^\s*(?:async )?def ([a-zA-Z_][a-zA-Z_0-9]*)\(', data[:start]))
    function = functions[-1].group(1).decode('ascii') if functions else ''
    # Emit enumerated structural metadata only. Never emit residual source
    # text or identifiers that could contain an unrecognized credential.
    tags = [word for word in ('test', 'redact', 'sanitize', 'tracker', 'proxy', 'fixture', 'loopback', 'invalid', 'profile', 'signature') if word in function.lower()]
    return {'line': data[:start].count(b'\n') + 1, 'inside_test_function': function.startswith('test_'),
            'function_tags': tags, 'url_classes': classes, 'source_text_emitted': False}

def main():
    work = ROOT / '.cache/github-initial-review-20261009'
    output = work / 'redacted-context.json'
    assert not output.exists()
    initial = snapshot()
    report = json.loads((work / 'history-audit.json').read_text(encoding='utf-8'))
    names = {row.split(' ', 1)[0]: row.split(' ', 1)[1] if ' ' in row else ''
             for row in git('rev-list', '--objects', '--branches', '--tags').decode('utf-8', 'replace').splitlines()}
    result = []; cache = {}
    for finding in report['findings']:
        identity = finding['identity']
        source_ref = identity in names
        if identity.startswith('worktree:'):
            path = ROOT / identity.removeprefix('worktree:')
            assert path.resolve().is_relative_to(ROOT)
            data = path.read_bytes()
        elif source_ref:
            if identity not in cache: cache[identity] = git('cat-file', 'blob', identity)
            data = cache[identity]
        else:
            result.append({**finding, 'source_branch_or_tag_history': False, 'context': 'local-only object; not intended for upload'})
            continue
        if finding['rule'] == 'private_key':
            detail = {'file_sha256': hashlib.sha256(data).hexdigest(), 'context': 'private key content never emitted; verify exact test-only fixture usage'}
        else:
            detail = context(data, finding['byte_offset'])
        result.append({**finding, 'source_branch_or_tag_history': source_ref, 'redacted_context': detail})
    assert snapshot() == initial
    with output.open('x', encoding='utf-8') as stream:
        json.dump({'status': 'REDACTED_CONTEXT_REQUIRES_MANUAL_REVIEW', 'findings': result}, stream, indent=2); stream.write('\n')
    print(json.dumps({'path': str(output), 'findings': len(result), 'sha256': hashlib.sha256(output.read_bytes()).hexdigest()}))

if __name__ == '__main__':
    main()
