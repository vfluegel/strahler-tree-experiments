#!/usr/bin/env python3
"""Fixed-pair or search runs on a generated compact Nester game through family_benchmarks' worker.

Compact games are not in nester/plain-manifest.json. This derives the same manifest
entry from the fixture (sizes, normalized priority bound, bounds() caps), takes a
Zielonka reference, then measures each fixed pair (or each backend's --order search)
with the reference cross-check."""
import argparse
import bz2
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'jupyter-examples'))
import family_benchmarks as fb
from family_pair_plan import MEMORY, memory_plan
from gen_keiren import machine_info
from lexicographic_nester import bounds

NESTER = ROOT / 'jupyter-examples/nester'


def describe(path, n):
    """MLSolver -pg output: a header, a start line, then one record per ID in order."""
    priorities, vertices, edges = set(), 0, 0
    with bz2.open(path, 'rt') as stream:
        header = re.fullmatch(r'parity (\d+);\n', stream.readline())
        fb.require(header and stream.readline() == 'start 0;\n', 'Unexpected MLSolver game header')
        for line in stream:
            ident, priority, _, successors = line.rstrip(';\n').split(' ', 3)
            fb.require(int(ident) == vertices, 'Vertex IDs are not dense')
            priorities.add(int(priority))
            edges += successors.count(',') + 1
            vertices += 1
    fb.require(vertices == int(header[1]) + 1, 'Vertex count disagrees with the header')
    ordered = sorted(priorities)
    # Compact priorities keep parity: a same-parity gap costs 2, an odd gap 1.
    maximum = ordered[0] % 2 + sum(1 if (b - a) % 2 else 2 for a, b in zip(ordered, ordered[1:]))
    return dict(n=n, id=f'Nester-{n}-compact', label=f'Nester-{n} compact', file=path.name,
                sha256=fb.sha256(path), vertices=vertices, edges=edges, priorities=len(ordered),
                normalized_maximum=maximum, dense_ids=True, **bounds(vertices, maximum))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path, help='compact .gm.bz2 under jupyter-examples/nester')
    parser.add_argument('--n', type=int, required=True)
    parser.add_argument('--build-dir', type=Path, required=True)
    parser.add_argument('--backends', nargs='+', choices=fb.FIXED_BACKENDS, default=['AD-sym', 'AD-sym+iter'])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--pairs', nargs='+', type=fb.parse_pair)
    group.add_argument('--order', choices=fb.SUPPORTED_ORDERS, help='search with this order instead of fixed pairs')
    parser.add_argument('--seconds', type=int, default=3600)
    parser.add_argument('--memory-gib', type=int, default=2)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    fixture = args.fixture.resolve()
    game = describe(fixture, args.n)
    cache = ROOT / '.cache/nester-compact/work'
    cache.mkdir(parents=True, exist_ok=True)
    binaries, stamps = {}, {}
    for name in ('pg2adot', 'pg2pmdot'):
        binaries[name], stamps[name] = fb.pin_binary(args.build_dir / name, cache / 'tools', name)
    tools = (Path(__file__), Path(fb.__file__), ROOT / 'jupyter-examples/family_pair_plan.py',
             ROOT / 'jupyter-examples/lexicographic_nester.py', ROOT / 'scripts/gen_host_order.py')
    config = dict(family='nester', game=game, timeout_seconds=args.seconds, memory_gib=args.memory_gib,
                  memory_cap='RLIMIT_AS on the family_benchmarks worker and its native child',
                  machine=machine_info(), build_provenance=stamps,
                  tool_sha256={str(p.relative_to(ROOT)): fb.sha256(p) for p in tools})
    output = args.output
    document = json.loads(output.read_text()) if output.exists() else dict(config, references=[], fixed_rows=[])
    fb.require({k: document.get(k) for k in config} == config, 'Recording settings differ. Choose another --output.')

    def checkpoint():
        document['recorded_utc'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
        with tempfile.NamedTemporaryFile('w', dir=output.parent, delete=False) as stream:
            stream.write(json.dumps(document, indent=1) + '\n')
        Path(stream.name).replace(output)

    common = dict(game=game, path=str(fixture), binaries=binaries, memory_gib=args.memory_gib, cache=str(cache))
    if not document['references']:
        with tempfile.TemporaryDirectory(prefix='reference-', dir=cache) as temporary:
            pending = Path(temporary) / 'winners.gz'
            result = dict(game=game['id'], **fb.measure(dict(common, backend='zielonka', save_reference=str(pending)),
                                                        args.seconds))
            if result['outcome'] == 'solved':
                saved, digest = fb.publish_winners(pending, NESTER / 'references')
                result.update(bitset_file=str(saved.relative_to(NESTER)), bitset_sha256=digest)
        document['references'].append(result)
        checkpoint()
        print(f"{game['id']} reference: {result['outcome']}, {result['seconds']:.2f} s", flush=True)
    reference = document['references'][0]
    fb.require(reference['outcome'] == 'solved', 'No verified Zielonka reference')
    reference_file = str(NESTER / reference['bitset_file'])
    if args.order:
        done = {r['backend'] for r in document.setdefault('rows', []) if r['order'] == args.order}
        for backend in args.backends:
            if backend in done:
                continue
            summary = fb.measure(dict(common, backend=backend, order=args.order, pair=None,
                                      reference=reference_file), args.seconds)
            row = dict(game=game['id'], backend=backend, order=args.order, **summary)
            fb.validate_result(row, game, ('solved', 'unsolved', *fb.RESOURCE_LIMITS))
            document['rows'].append(row)
            checkpoint()
            print(f"{game['id']} {backend} {args.order}: {row['outcome']}, {row['seconds']:.2f} s", flush=True)
        return
    done = {(r['backend'], r['k'], r['t']) for r in document['fixed_rows']}
    for backend in args.backends:
        for k, t in args.pairs:
            if (backend, k, t) in done:
                continue
            decision = memory_plan(game, backend, k, t, args.memory_gib)
            if decision.get('outcome') == MEMORY:
                summary = dict(timeout_seconds=args.seconds, memory_gib=args.memory_gib)
            else:
                summary = fb.measure(dict(common, backend=backend, order=None, pair=(k, t),
                                          reference=reference_file), args.seconds)
            row = dict(game=game['id'], backend=backend, order=None, **summary, k=k, t=t, **decision)
            fb.validate_fixed_row(row, game, rectangle=False)
            document['fixed_rows'].append(row)
            checkpoint()
            print(f"{game['id']} {backend} ({k},{t}): {row['outcome']}" +
                  (f", {row['seconds']:.2f} s" if 'seconds' in row else ''), flush=True)


if __name__ == '__main__':
    main()
