"""Scanner coverage and non-disclosure checks; never use real credentials."""
import importlib.util
import json
from pathlib import Path
import sys

spec = importlib.util.spec_from_file_location('publish_audit', Path(__file__).parents[1] / 'scripts/audit_private_publish.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

def test_credential_families_are_detected_without_values():
    examples = {
        'issuer_token': b'ghp_' + b'Q2w3E4r5' * 5,
        'private_key': b'-----BEGIN OPENSSH PRIVATE KEY-----',
        'credential_literal': b'password = "' + b'opaque-credential-sample' + b'"',
        'url_credential': b'https://user:' + b'opaque-password' + b'@example.test/',
        'url_auth_query': b'https://example.test/announce?passkey=' + b'opaque-passkey-sample',
        'cookie_record': b'.example.test\tTRUE\t/\tFALSE\t0\tname\topaque-value\n',
        'personal_windows_path': b'C:\\Users\\private-user\\download',
    }
    for rule, value in examples.items():
        findings = audit.scan(value, 'synthetic', 17)
        assert any(row['rule'] == rule for row in findings)
        receipt = json.dumps(findings).encode()
        assert value not in receipt
        assert all(row['byte_offset'] >= 17 for row in findings)
        assert all(len(row['fragment_sha256']) == 64 for row in findings)

def test_placeholder_is_candidate_not_automatic_clearance():
    findings = audit.scan(b'https://example.test/?token=secret', 'synthetic')
    assert findings[0]['synthetic_value_candidate'] is True
    assert 'status' not in findings[0]

def test_long_cookie_across_megabyte_boundary_has_header_only_fingerprint():
    header = b'.example.test\tTRUE\t/\tFALSE\t0\tname\t'
    cookie = header + b'opaque-cookie-value-' * 400 + b'\n'
    for start_before_boundary in (3000, 17):
        prefix = b'x' * (1024 * 1024 - start_before_boundary - 1) + b'\n'
        body = prefix + cookie
        carry = b''; consumed = 0; findings = {}
        for offset in range(0, len(body), 1024 * 1024):
            chunk = body[offset:offset + 1024 * 1024]
            rows, carry = audit.scan_piece(chunk, carry, consumed, 'synthetic')
            for row in rows:
                if row['rule'] == 'cookie_record': findings[row['byte_offset']] = row
            consumed += len(chunk)
        assert len(findings) == 1
        row = next(iter(findings.values()))
        assert row['byte_offset'] == len(prefix)
        assert row['fragment_sha256'] == audit.digest(header)
        assert row['fragment_bytes'] == len(header)
        assert row['fingerprint_scope'] == 'cookie_header_only'

def test_triage_never_emits_remaining_text_or_credential_identifiers():
    sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
    import triage_private_publish as triage
    secret = b'OPAQUE_CREDENTIAL_SENTINEL'
    for field in (b'authkey', b'api_key', b'x-amz-signature', b'x-goog-signature', b'policy', b'expires'):
        data = b'def test_proxy():\n    # ?' + field + b'=' + secret + b'\n'
        receipt = json.dumps(triage.context(data, data.index(secret))).encode()
        assert secret not in receipt and field not in receipt
    data = b'def test_' + secret + b'():\n    # ghp_' + secret + b'\n'
    receipt = json.dumps(triage.context(data, data.rindex(secret))).encode()
    assert secret not in receipt and b'ghp_' not in receipt


def test_source_ref_classifier_does_not_approve_opaque_reserved_url_values():
    sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
    import audit_private_publish_refs as refs
    sentinel = 'OPAQUE_AUTH_SENTINEL'
    data = ('def test_tracker():\n    value="https://example.test/announce?passkey=' + sentinel + '"\n').encode()
    rows = refs.findings(data, 'synthetic', 'tests/example.py')
    assert rows[0]['classification'] == 'FIXED_RESERVED_URL_VALUE_PROVENANCE_PENDING'
    assert rows[0]['exception_approved'] is False
    assert sentinel not in json.dumps(rows)


def test_source_ref_classifier_requires_test_context_for_dummy_marker():
    sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
    import audit_private_publish_refs as refs
    value = b'https://example.test/?token=secret'
    test_data = b'def test_redaction():\n    value="' + value + b'"\n'
    production_data = b'value="' + value + b'"\n'
    assert refs.findings(test_data, 'synthetic', 'tests/example.py')[0]['classification'] == 'FIXED_FAKE_OR_REDACTION_SAMPLE'
    assert refs.findings(production_data, 'synthetic', 'src/example.py')[0]['classification'] != 'FIXED_FAKE_OR_REDACTION_SAMPLE'


def test_quoted_credential_scan_never_emits_value():
    sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
    import audit_private_publish_refs as refs
    sentinel = 'OPAQUE_AUTH_SENTINEL'
    rows = refs.findings(('config={"api_key":"' + sentinel + '"}').encode(), 'synthetic', 'src/example.py')
    assert any(row['rule'] == 'quoted_credential' for row in rows)
    assert sentinel not in json.dumps(rows)
    assert all(row['exception_approved'] is False for row in rows)
