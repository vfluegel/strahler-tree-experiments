"""Fingerprint the collector code that produces and interprets recorded rows."""
import ast
import hashlib


# Admission and selection can change between invocations. Committed rows keep
# their original outcome, and supplements pin the exact selected pairs.
POLICY = {
    'kt_heatmap.py': {'main', 'resume', 'select_games', 'print_summary', 'skip_reason',
                      'previously_skipped', 'supplement_complete'},
    'kt_maps.py': {'retryable_outcome'},
}


def collector_digest(path):
    source = path.read_bytes()
    if path.name not in POLICY:
        return hashlib.sha256(source).hexdigest()
    lines = source.splitlines(keepends=True)
    for node in reversed(ast.parse(source).body):
        if isinstance(node, ast.FunctionDef) and node.name in POLICY[path.name]:
            del lines[node.lineno - 1:node.end_lineno]
    return hashlib.sha256(b''.join(lines)).hexdigest()


# Known collectors with identical measurement semantics share a recording digest.
HEATMAP_ROWS = 'e17dcc96589a3f6e27f96b4cf56348055bf0f7f669897d9b00622a37539eaf42'
MAP_ROWS = 'b60dce058eab3bf717dc3a3b0471c1a94e94be90e99a0a2c1fca0d5cc9ef26dc'
LEGACY = {
    # Snapshot-based backfill changed source selection only.
    '5cb13574cb15524834cb54cab20c12d3fc616b4898e00be74016e0f56e9d9c1e': HEATMAP_ROWS,
    '54711dc7bf013e938f14dca8fce9c3bc751f4a2eee5c4d89fe8586f5d783e463': MAP_ROWS,
    '471f86634debcc067b61bcec0ff8ab1ff9434d58049598e9e96385be7067ecd9': HEATMAP_ROWS,
    '0c11db3c557b993eb193b607822257a4e66c7c9850e6c42bcbc70dbb6817283f': HEATMAP_ROWS,
    '24ae8dc7cd09f25a62c4708fcf2ddc3cd761a8aeaadc158841b9b16265703edf': MAP_ROWS,
    '266e412c6df3d1666bb1f02c18b643c50f2c9b64d3832fb3369354c39b4e8aa6': MAP_ROWS,
}


def recording_provenance(header):
    if 'collector_sha256' not in header:
        return header
    return header | {'collector_sha256': {name: LEGACY.get(digest, digest)
                                          for name, digest in header['collector_sha256'].items()}}
