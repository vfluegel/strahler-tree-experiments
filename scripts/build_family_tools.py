#!/usr/bin/env python3
"""Build the bounded family collector's tools from isolated local Git snapshots."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / '.cache'
PATCH = Path(__file__).with_name('oink-family-benchmarks.patch').resolve()


def snapshot(repo, target, revision):
    commit = subprocess.check_output(['git', '-C', repo, 'rev-parse', '--verify',
                                      revision + '^{commit}'], text=True).strip()
    subprocess.run(['git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout', repo, target], check=True)
    subprocess.run(['git', '-C', target, 'checkout', '--quiet', '--detach', commit], check=True)
    return commit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tool', choices=['local', 'oink'])
    parser.add_argument('--revision', help='Build exactly this commit, ignoring working-tree changes')
    parser.add_argument('--host-diagnostics', action='store_true',
                        help='Apply the CABP host allocation diagnostics to a pinned native revision')
    parser.add_argument('--destination', type=Path)
    parser.add_argument('--heatmap-stats', action='store_true',
                        help='Include working-tree CLI changes on the CABP diagnostic build in a new directory')
    parser.add_argument('--oink-cache', type=Path, default=CACHE / 'simd-oink')
    parser.add_argument('--lace-revision', default='HEAD')
    args = parser.parse_args()
    if args.host_diagnostics and (args.tool != 'local' or not args.revision):
        parser.error('--host-diagnostics requires local --revision')
    if args.heatmap_stats and not (args.host_diagnostics and args.destination):
        parser.error('--heatmap-stats requires --host-diagnostics and a fresh --destination')
    tool = args.tool
    default_dir = 'simd-oink/build-zlk' if tool == 'oink' else 'family-tools/local'
    destination = (args.destination or CACHE / default_dir).resolve()
    destination.mkdir(parents=True, exist_ok=not args.heatmap_stats)
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        tmp = Path(tmp)
        src, build = tmp / 'source', tmp / 'build'
        if tool == 'oink':
            upstream = args.oink_cache
            stamp = dict(source_commit=snapshot(upstream / 'oink', src, args.revision or 'HEAD'),
                         lace_commit=snapshot(upstream / 'lace', tmp / 'lace', args.lace_revision))
            patch = PATCH.read_bytes()
            configure = ['cmake', '-G', 'Ninja', '-S', src, '-B', build, '-DCMAKE_BUILD_TYPE=Release',
                         f'-DFETCHCONTENT_SOURCE_DIR_LACE={tmp / "lace"}', '-DCMAKE_DISABLE_FIND_PACKAGE_lace=ON']
            binaries, targets = ['oink'], ['solve']
        else:
            stamp = dict(source_commit=snapshot(ROOT, src, args.revision or 'HEAD'))
            patch = b'' if args.revision else subprocess.check_output(
                ['git', '-C', ROOT, 'diff', '--binary', stamp['source_commit'],
                 '--', 'src', 'meson.build', 'meson_options.txt', 'ci'])
            if args.host_diagnostics:
                patch = PATCH.with_name('cabp-host-diagnostics.patch').read_bytes()
            if args.heatmap_stats:
                patch += subprocess.check_output(['git', '-C', ROOT, 'diff', '--binary', stamp['source_commit'],
                                                  '--', 'src/pg2adot_command.c', 'src/pg2pmdot_command.c'])
            configure = ['meson', 'setup', build, src, '--buildtype=release', '-Db_ndebug=true',
                         '-Dlenstree=disabled', '-Dpython=disabled']
            binaries = targets = ['pg2adot', 'pg2pmdot']
        if patch:
            subprocess.run(['git', '-C', src, 'apply', '-'], input=patch, check=True)
        stamp['patch_sha256'] = hashlib.sha256(patch).hexdigest()
        cap = ['systemd-run', '--user', '--scope', '-p', 'MemoryMax=2G' if args.heatmap_stats else 'MemoryMax=3G']
        subprocess.run([*cap, *configure], check=True)
        subprocess.run([*cap, 'ninja', '-C', build, '-j1', *targets], check=True)
        for name in binaries:
            binary = build / name
            manifest = tmp / (name + '.provenance.json')
            manifest.write_text(json.dumps(dict(stamp, sha256=hashlib.sha256(binary.read_bytes()).hexdigest()),
                                           indent=2) + '\n')
            binary.replace(destination / name)
            manifest.replace(destination / manifest.name)


if __name__ == '__main__':
    main()
