"""Audit explicit source refs and index; redact all matched values and names."""
import argparse
import ast
from collections import Counter
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from audit_private_publish import ROOT, BASELINE, PATTERNS, digest, git, scan

WORK = ROOT / '.cache/github-cleanup-20261009a'
REFS = ('refs/heads/master', 'refs/heads/feature/aria2-http',
        'refs/heads/feature/libtorrent-bt', 'refs/heads/feature/bt-download-ux',
        'refs/tags/v0.1.0-beta1', 'refs/tags/v0.1.0-beta2', 'refs/tags/v0.1.0-beta3',
        'refs/tags/v0.2.0-beta1', 'refs/tags/v0.3.0-beta1')
EXTRA = re.compile(rb'''(?i)["'](?:api[_-]?key|access[_-]?token|client[_-]?secret|password|rpc[_-]?secret|cookie|authorization)["']\s*:\s*["']([^"'\r\n]{4,256})["']''')
URL = re.compile(rb'''(?:https?|socks5h?)://[^\s"'<>]+''')


def classify(data, offset, rule, literal):
    """Conservative structural evidence; directory name never approves a value."""
    line = data[:offset].count(b'\n') + 1
    fixed = False
    test_context = False
    try:
        tree = ast.parse(data.decode('utf-8'))
        value = literal.decode('utf-8')
        for node in ast.walk(tree):
            if getattr(node, 'lineno', 0) <= line <= getattr(node, 'end_lineno', -1):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and value in node.value:
                    fixed = True
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test_'):
                    test_context = True
    except (SyntaxError, UnicodeError, ValueError):
        pass
    hosts = []
    for match in URL.finditer(data):
        if match.start() <= offset < match.end():
            try:
                host = urlsplit(match.group().decode('utf-8')).hostname or ''
                kind = 'loopback' if host in {'localhost', '127.0.0.1', '::1'} else 'reserved_example' if host in {'example.com', 'example.net', 'example.org'} or host.endswith(('.example', '.invalid', '.test', '.example.com', '.example.net', '.example.org')) else 'other_or_dynamic'
            except (ValueError, UnicodeError):
                kind = 'invalid_syntax'
            hosts.append(kind)
    markers = bool(re.fullmatch(rb'(?i)(?:private|redacted|hidden|secret|token|password|sig|key|signed|abc\d*|test|dummy|fake|example|a+|b+|0+|1+)', literal))
    if rule == 'private_key':
        verdict = 'OWNER_EXCEPTION_REQUIRED'
    elif rule == 'personal_windows_path':
        verdict = 'PATH_DISCLOSURE_REQUIRES_REVIEW'
    elif fixed and markers and test_context:
        verdict = 'FIXED_FAKE_OR_REDACTION_SAMPLE'
    elif fixed and hosts and set(hosts) <= {'loopback', 'reserved_example'}:
        # Address is controlled/reserved, but an opaque auth value may be real.
        verdict = 'FIXED_RESERVED_URL_VALUE_PROVENANCE_PENDING'
    else:
        verdict = 'UNKNOWN_OWNER_CONFIRMATION_REQUIRED'
    return {'line': line, 'fixed_string_literal': fixed, 'inside_test_function': test_context,
            'url_scope': hosts, 'classification': verdict, 'exception_approved': False}


def findings(data, identity, path):
    output = []
    for rule, pattern in [*PATTERNS.items(), ('quoted_credential', EXTRA)]:
        for match in pattern.finditer(data):
            literal = match.group(1) if match.lastindex else match.group()
            output.append({'identity': identity, 'path': path, 'rule': rule,
                           'byte_offset': match.start(), 'fragment_sha256': digest(literal),
                           **classify(data, match.start(), rule, literal)})
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--phase', choices=['worktree', 'staged'], required=True)
    parser.add_argument('--paths', required=True)
    args = parser.parse_args()
    assert git('rev-parse', 'HEAD').strip().decode() == BASELINE
    refs_before = git('for-each-ref', '--format=%(refname) %(objectname)')
    index_before = git('ls-files', '--stage', '-z')
    output = WORK / (args.phase + '-source-audit.json')
    assert not output.exists()
    paths_file = Path(args.paths).resolve(strict=True)
    assert paths_file.is_relative_to(ROOT)
    paths = paths_file.read_text(encoding='utf-8').splitlines()
    assert len(paths) == len(set(paths)) and paths
    ref_rows = []
    for ref in REFS:
        oid = git('rev-parse', '--verify', ref).strip().decode()
        kind = git('cat-file', '-t', oid).strip().decode()
        assert kind == ('tag' if ref.startswith('refs/tags/') else 'commit')
        ref_rows.append({'source': ref, 'destination': ref, 'oid': oid,
                         'commit': git('rev-parse', ref + '^{commit}').strip().decode()})
    names = {}
    for row in git('rev-list', '--objects', *REFS).decode('utf-8').splitlines():
        oid, _, path = row.partition(' ')
        names.setdefault(oid, path)
    history = []; sizes = []; authors = set(); private_uses = []; commits = 0
    for oid, path in names.items():
        kind = git('cat-file', '-t', oid).strip()
        if kind not in {b'blob', b'commit', b'tag'}:
            continue
        data = git('cat-file', kind.decode(), oid)
        history.extend(findings(data, oid, path))
        if kind == b'blob':
            sizes.append({'oid': oid, 'path': path, 'bytes': len(data)})
            if b'test-only-key' in data or b'untrusted-cert' in data:
                private_uses.append({'oid': oid, 'path': path,
                                     'key_reference_lines': [i for i, line in enumerate(data.splitlines(), 1) if b'test-only-key' in line],
                                     'certificate_reference_lines': [i for i, line in enumerate(data.splitlines(), 1) if b'untrusted-cert' in line]})
        if kind == b'commit':
            commits += 1
        if kind in {b'commit', b'tag'}:
            for match in re.finditer(rb'(?m)^(?:author|committer|tagger) (.+?) \d+ [+-]\d+$', data):
                authors.add(match.group(1).decode('utf-8'))
    changed = git('diff', '--cached', '--name-only', '-z').decode('utf-8').split('\0')[:-1]
    if args.phase == 'staged':
        assert set(changed) == set(paths), 'Index differs from explicit submission list'
    selected = []; selected_findings = []
    for name in paths:
        relative = Path(name)
        assert not relative.is_absolute() and '..' not in relative.parts and ':' not in name
        path = ROOT / relative
        assert path.resolve(strict=True).is_relative_to(ROOT) and not path.is_symlink()
        data = git('show', ':' + name) if args.phase == 'staged' else path.read_bytes()
        selected.append({'path': name, 'bytes': len(data), 'sha256': digest(data)})
        selected_findings.extend(findings(data, args.phase + ':' + name, name))
    assert refs_before == git('for-each-ref', '--format=%(refname) %(objectname)')
    assert index_before == git('ls-files', '--stage', '-z')
    report = {'status': 'BLOCKED_PENDING_OWNER_APPROVAL', 'history_retention': 'OWNER_APPROVED',
              'baseline': BASELINE, 'phase': args.phase, 'refs': ref_rows,
              'excluded_refs': git('for-each-ref', '--format=%(refname) %(objectname)', 'refs/codex').decode().splitlines(),
              'commits': commits, 'history_blobs': len(sizes), 'history_blob_bytes': sum(row['bytes'] for row in sizes),
              'history_max_blob': max(sizes, key=lambda row: row['bytes']),
              'history_findings': history, 'findings_by_classification': dict(Counter(row['classification'] for row in history)),
              'key_reference_evidence': private_uses, 'author_identity_sha256': sorted(digest(value.encode()) for value in authors),
              'selected_paths': selected, 'selected_findings': selected_findings,
              'source_ref_sha256': digest(refs_before), 'index_entries_sha256': digest(index_before),
              'limits': ['Heuristics are not absence proof', 'Opaque values remain unapproved even on reserved addresses',
                         'No raw credentials, identities or source lines emitted', 'No archive decompression or OCR',
                         'No Git writes or network operations']}
    with output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2); stream.write('\n')
    private = WORK / (args.phase + '-owner-identity-private.json')
    with private.open('x', encoding='utf-8') as stream:
        json.dump({'local_only_do_not_upload': True, 'identities': sorted(authors)}, stream, indent=2)
    print(json.dumps({'phase': args.phase, 'commits': commits, 'blobs': len(sizes),
                      'history_findings': len(history), 'selected_files': len(selected),
                      'classifications': report['findings_by_classification'], 'report_sha256': digest(output.read_bytes())}))


if __name__ == '__main__':
    main()
