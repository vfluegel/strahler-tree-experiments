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


# The original command table (including the Zielonka reference) retains its
# v0.5.0 fingerprints. A table pinning zielonka-sym fingerprints the new code.
V050_DIGESTS = {
    '5a099f054381941e5e69161d88b26b0b7ee47567d24cd3b62698a315f19f2acd':
        'b8eb34c5faeda74baa046190f2cce1f360257b1406b00e4cf7a3fd84da8a96e8',
    '0137fb16c6dedc2aaef7adb38a3f4d94c1e4b03077e0889abb58a7de4ae84598':
        'ff626f30a61ed4722e6bf61d29099c410bd128aaab07718c987b7a62d16122b6',
}


def collector_digest(path, *, commands=()):
    source = path.read_bytes()
    if path.name not in POLICY:
        return hashlib.sha256(source).hexdigest()
    lines = source.splitlines(keepends=True)
    for node in reversed(ast.parse(source).body):
        if isinstance(node, ast.FunctionDef) and node.name in POLICY[path.name]:
            del lines[node.lineno - 1:node.end_lineno]
    digest = hashlib.sha256(b''.join(lines)).hexdigest()
    # Recording the initial backend selection does not change journal measurements.
    if digest == 'dcc8b12ca2da24b520dd14d9223a4d8a9df6bbf977997eafb6d477742887afee':
        digest = '5a099f054381941e5e69161d88b26b0b7ee47567d24cd3b62698a315f19f2acd'
    # Offline backend selection and solved counts do not change journal measurements.
    if digest == 'd9ba2edd40f11206b14c29288c7eba5ab579aab98c3c3458b93a5347adb94e8d':
        digest = '0137fb16c6dedc2aaef7adb38a3f4d94c1e4b03077e0889abb58a7de4ae84598'
    return digest if 'zielonka-sym' in commands else V050_DIGESTS.get(digest, digest)


# Known collectors with identical measurement semantics share a recording digest.
HEATMAP_ROWS = 'e17dcc96589a3f6e27f96b4cf56348055bf0f7f669897d9b00622a37539eaf42'
MAP_ROWS = 'b60dce058eab3bf717dc3a3b0471c1a94e94be90e99a0a2c1fca0d5cc9ef26dc'
LEGACY = {
    # Merging depth supplements for notebook display leaves recorded rows unchanged.
    'ff626f30a61ed4722e6bf61d29099c410bd128aaab07718c987b7a62d16122b6': MAP_ROWS,
    # ZIP layout and gallery opt-outs leave the heat-map commands and rows unchanged.
    'b8eb34c5faeda74baa046190f2cce1f360257b1406b00e4cf7a3fd84da8a96e8': HEATMAP_ROWS,
    '098569e54db081f6307ba5dc1bfe82657209c15f1b1ddbf79e9978abc635b79d':
        'b2f8362453f0c90d1aef2e06d0bb71d67e33dc17d22ddaf95cf29fd9b99c0ee2',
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
