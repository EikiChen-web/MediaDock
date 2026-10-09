"""Offline, redacted Git object/working-source audit. No Git mutations or network.

Heuristic findings need human classification; this is not a secret-free proof.
Raw binary bytes are scanned, not decompressed or OCR'd. Stored unreachable
objects are separate from refs that would be sent by an ordinary branch push.
"""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BASELINE = '36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b'
ENV = {**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_NO_LAZY_FETCH': '1'}
RULES = {
    'issuer_token': rb'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{15,})',
    'private_key': rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----',
    'credential_literal': rb'''(?i)(?:api[_-]?key|access[_-]?token|client[_-]?secret|password|cookie|authorization)\s*[:=]\s*["']([^"'\r\n]{4,256})["']''',
    'url_credential': rb'(?i)https?://[^\s/:"<>]{1,80}:[^\s/@"<>]{1,100}@',
    'url_auth_query': rb'''(?i)[?&](?:passkey|authkey|api[_-]?key|token|signature|x-amz-signature|x-goog-signature|policy|expires)=([^&\s"'<>]{2,256})''',
    # Detect only the bounded Netscape header, never fingerprint a whole cookie
    # value (which can be arbitrarily long). Header maximum is below carry.
    'cookie_record': rb'(?mi)^\.?[^\s#]{1,253}\t(?:TRUE|FALSE)\t[^\t\r\n]{1,256}\t(?:TRUE|FALSE)\t\d{1,20}\t[^\t\r\n]{1,256}\t',
    'personal_windows_path': rb'(?i)[a-z]:[\\/]+Users[\\/]+([^\\/\r\n"\s]{1,80})',
}
PATTERNS = {key: re.compile(value) for key, value in RULES.items()}

def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], env=ENV)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def snapshot():
    return {'head': git('rev-parse', 'HEAD').decode().strip(),
            'refs_sha256': digest(git('for-each-ref', '--format=%(refname) %(objectname)')),
            'index_sha256': digest(git('ls-files', '--stage', '-z')),
            'reflogs_sha256': digest(git('reflog', 'show', '--all', '--format=%H %gD'))}

def object_map(*extra):
    records = git('rev-list', '--objects', '--all', *extra).decode('utf-8', 'replace').splitlines()
    return {line.split(' ', 1)[0]: line.split(' ', 1)[1] if ' ' in line else '' for line in records}

def scan(data, identity, offset=0):
    findings = []
    for rule, pattern in PATTERNS.items():
        for match in pattern.finditer(data):
            literal = match.group(1) if match.lastindex else match.group(0)
            lower = literal.lower()
            synthetic = bool(re.fullmatch(rb'(?:a+|b+|0+|1+|abc\d*|secret|token|test|dummy|fake|redacted|hidden|example|password|sig|key)', lower))
            # Do not print the matched bytes, surrounding URLs, or credentials.
            findings.append({'identity': identity, 'rule': rule, 'byte_offset': offset + match.start(),
                             'match_bytes': len(match.group()), 'fragment_bytes': len(literal),
                             'fragment_sha256': digest(literal), 'fingerprint_scope': 'cookie_header_only' if rule == 'cookie_record' else 'matched_literal_fragment_only',
                             'synthetic_value_candidate': synthetic})
    return findings

def scan_piece(chunk, carry, consumed, identity):
    window = carry + chunk
    return scan(window, identity, consumed - len(carry)), window[-2048:]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    assert output.is_relative_to((ROOT / '.cache').resolve()) and not output.exists()
    before = snapshot()
    assert before['head'] == BASELINE
    assert git('rev-parse', '--is-shallow-repository').strip() == b'false'
    assert not git('for-each-ref', 'refs/replace').strip()
    reachable = object_map()
    reflogs = object_map('--reflog')
    metadata = [line.split() for line in git('cat-file', '--batch-all-objects', '--batch-check=%(objectname) %(objecttype) %(objectsize)').decode().splitlines()]
    blobs = [(oid, kind, int(size)) for oid, kind, size in metadata if kind in {'blob', 'commit', 'tag'}]
    findings = {}; sizes = []; authors = set(); commits = 0; total = 0
    process = subprocess.Popen(['git', '-C', str(ROOT), 'cat-file', '--batch'], env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for oid, kind, size in blobs:
            process.stdin.write((oid + '\n').encode('ascii')); process.stdin.flush()
            header = process.stdout.readline().decode('ascii').strip().split()
            assert header == [oid, kind, str(size)]
            scope = 'refs' if oid in reachable else 'reflog_only' if oid in reflogs else 'stored_unreachable'
            remaining = size; consumed = 0; carry = b''; small = bytearray()
            while remaining:
                chunk = process.stdout.read(min(1024 * 1024, remaining))
                assert chunk
                piece_findings, next_carry = scan_piece(chunk, carry, consumed, oid)
                for finding in piece_findings:
                    finding['scope'] = scope; finding['path'] = reachable.get(oid) or reflogs.get(oid) or None
                    findings[(oid, finding['rule'], finding['byte_offset'])] = finding
                if kind != 'blob': small.extend(chunk)
                consumed += len(chunk); remaining -= len(chunk); carry = next_carry
            assert process.stdout.read(1) == b'\n'
            total += size
            if kind == 'commit':
                commits += 1
                for match in re.finditer(rb'(?m)^(?:author|committer) (.+?) \d+ [+-]\d+$', small):
                    authors.add(digest(match.group(1)))
            if kind == 'blob': sizes.append({'oid': oid, 'bytes': size, 'scope': scope, 'path': reachable.get(oid) or reflogs.get(oid) or None})
        process.stdin.close()
        assert process.wait(timeout=30) == 0
    finally:
        if process.poll() is None: process.kill(); process.wait(timeout=10)
        process.stdout.close()
        if not process.stdin.closed: process.stdin.close()
    tracked = git('ls-files', '-z').decode('utf-8').split('\0')[:-1]
    local = []
    # New installer source only; never traverse tool downloads, data, or caches.
    extra = [p for p in (ROOT / 'packaging').rglob('*') if p.is_file() and p.suffix.lower() in {'.py', '.ps1', '.cs', '.iss', '.md'}]
    for name in tracked + [str(p.relative_to(ROOT)).replace('\\', '/') for p in extra]:
        path = ROOT / name
        if path.is_file():
            for finding in scan(path.read_bytes(), 'worktree:' + name):
                finding['scope'] = 'working_source'; finding['path'] = name; local.append(finding)
    risky_paths = [name for name in tracked if re.search(r'(?i)(?:^|/)(?:\.env|cookies?[^/]*|id_rsa|id_ed25519|downloads?|\.data|\.cache|dist|build)(?:/|$)|\.(?:db|sqlite3?|torrent|pem|key|pfx|p12|exe|dll|pyd|zip|7z)$', name)]
    after = snapshot()
    assert after == before
    report = {'status': 'AUDIT_RECORDED_REQUIRES_CLASSIFICATION', 'baseline': BASELINE, 'git_identity_before': before, 'git_identity_after': after,
              'tracked_files': len(tracked), 'tracked_runtime_or_sensitive_paths': risky_paths,
              'all_stored_objects': len(metadata), 'scanned_blob_commit_tag_objects': len(blobs), 'scanned_uncompressed_bytes': total,
              'commits_scanned_including_unreachable': commits, 'author_identity_fingerprints': sorted(authors),
              'refs_commits': int(git('rev-list', '--count', '--all').strip()),
              'findings_by_rule_scope': dict(Counter(f['rule'] + ':' + f['scope'] for f in [*findings.values(), *local])),
              'findings': [*findings.values(), *local], 'largest_blobs': sorted(sizes, key=lambda row: row['bytes'], reverse=True)[:25],
              'reachable_blobs_over_50_mib': [row for row in sizes if row['scope'] == 'refs' and row['bytes'] > 50 * 1024**2],
              'limits': ['Heuristics cannot certify absence of secrets', 'No archive decompression, image OCR or external credential validation',
                         'Fingerprints identify only matched fragments; cookie detection fingerprints bounded headers, not cookie values',
                         'Git author identities are fingerprinted; human privacy approval required', 'Unreachable objects are not normally sent by branch push; do not mirror or rewrite']}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as stream: json.dump(report, stream, indent=2); stream.write('\n')
    print(json.dumps({key: report[key] for key in ('status', 'tracked_files', 'all_stored_objects', 'scanned_uncompressed_bytes', 'refs_commits', 'findings_by_rule_scope', 'reachable_blobs_over_50_mib')}))

if __name__ == '__main__':
    main()
