"""Seeded differential checks of complete documents, statistics and dispatch.

Use --cases 32 to reproduce the handoff's seed-7019 regression workload.
An optional --baseline directory compares against pre-optimization binaries.
"""

import argparse
import json
import os
from pathlib import Path
import platform
import random
import re
import subprocess
import tempfile


def arena(rng, n):
    rows = [f'parity {n - 1};']
    for v in range(n):
        edges = ','.join(str(rng.randrange(n)) for _ in range(rng.randrange(1, 7)))
        rows.append(f'{v} {rng.randrange(9)} {rng.randrange(2)} {edges};')
    return '\n'.join(rows) + '\n'


def run(build, tool, flags, path, backend, report=False):
    env = dict(os.environ)
    env['STRAHLER_AD_BACKEND' if tool == 'pg2adot' else 'STRAHLER_PM_BACKEND'] = backend
    if report:
        env['STRAHLER_BACKEND_REPORT'] = '1'
    else:
        env.pop('STRAHLER_BACKEND_REPORT', None)
    result = subprocess.run([str(build / tool), *flags, '--format=json', '--stats', str(path)],
                            env=env, capture_output=True, check=True, timeout=60)
    document = json.loads(result.stdout)
    document.pop('version', None)
    return document, result.stderr


def shared_stats(stats):
    # Older builds omit ordinary attractors and report only the last symmetric solve.
    return re.sub(rb'^lifting: attractors=\d+\n| attractors=\d+', b'', stats, flags=re.M)


def check_symmetric_stats(scalar, eager):
    if scalar != eager:
        # Tracing and scalar checks can stop before examining every lazy label.
        old, new = (re.search(rb'attractors=(\d+)', stats) for stats in (scalar, eager))
        assert old and new and int(new[1]) > int(old[1])
        assert scalar.replace(old[0], new[0]) == eager


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--cases', type=int, default=4)
    args = parser.parse_args()
    build = args.build.resolve()
    baseline = (args.baseline or args.build).resolve()
    rng = random.Random(7019)
    ad_modes = [
        ['--algorithm=lifting', '--tree-k=1', '--iter-shave'],
        ['--algorithm=lifting', '--tree-k=2', '--iter-shave'],
        ['--algorithm=lifting', '--adaptive-t', '--iter-shave'],
        ['--algorithm=lifting-sym', '--tree-k=1'],
        ['--algorithm=lifting', '--search=lexicographic', '--iter-shave'],
        ['--algorithm=lifting-sym', '--search=lexicographic', '--iter-shave'],
        ['--algorithm=lifting', '--search=skip-chain-tab', '--iter-shave'],
        ['--algorithm=lifting-sym', '--search=skip-chain-tab', '--iter-shave'],
        ['--algorithm=lifting-sym', '--initial-shave=none'],
    ]
    pm_modes = [['--k=2', '--t=0'], ['--k=2', '--t=1'], ['--k=3', '--t=2'], ['--initial-shave=none'],
                ['--iter-shave'], ['--search=lexicographic', '--iter-shave'],
                ['--search=skip-chain-tab', '--iter-shave'],
                ['--algorithm=succinct', '--bits=4'], ['--k=10', '--t=1'],
                ['--k=2', '--t=8']]
    comparisons = 0
    recursive = False
    # Even certifies the whole arena. Odd's all-TOP pass reports the same backend.
    game = Path(__file__).parent / 'games/strahler_two.pg'
    for backend in ('scalar', 'simd'):
        _, diagnostics = run(build, 'pg2pmdot', ['--k=2', '--t=1'], game, backend, report=True)
        reports = [line for line in diagnostics.splitlines() if line.startswith(b'PM ')]
        assert len(reports) == 2 and reports[0] == reports[1], diagnostics
        assert reports[0] in (b'PM strahler backend scalar', b'PM strahler backend simd')
    flags = ['--algorithm=strahler', '--iter-shave', '--search=skip-chain-tab']
    has_pm_simd = platform.machine().lower() in ('x86_64', 'amd64', 'aarch64', 'arm64')
    for name in ('strahler_two.pg', 'pm_jump_order.pg', 'shave_strahler_three.pg'):
        game = Path(__file__).parent / 'games' / name
        expected = run(baseline, 'pg2pmdot', flags, game, 'scalar')
        assert run(build, 'pg2pmdot', flags, game, 'simd') == expected, name
        if has_pm_simd and name != 'strahler_two.pg':
            _, diagnostics = run(build, 'pg2pmdot', flags, game, 'simd', report=True)
            assert b'PM strahler backend simd' in diagnostics.splitlines(), (name, diagnostics)
        comparisons += 1
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'arena.gm'
        # Two chain iterations each make three explicit calls. At the root
        # Even tests T, Odd tests S and T (scalar stops at S). The child tests
        # one lazy label per player. The leaf and both completions test none.
        flags = ['--algorithm=lifting-sym', '--tree-k=1', '--tree-t=0', '--initial-shave=none']
        for n in (63, 64):
            path.write_text(f'parity {n - 1};\n0 2 0 0;\n1 1 0 1;\n' +
                            ''.join(f'{v} 0 0 {v};\n' for v in range(2, n)))
            scalar, stats = run(build, 'pg2adot', flags, path, 'scalar')
            dirty, diagnostics = run(build, 'pg2adot', flags, path, 'dirty', report=True)
            assert scalar == dirty and b'attractors=10 ' in stats
            assert diagnostics.count(b'AD symmetric recursive rank check:') == (2 if n == 64 else 0)
            assert (b'attractors=11 ' if n == 64 else b'attractors=10 ') in diagnostics
            # A tests Even's root T and child S, then Odd's root T.
            for backend in ('scalar', 'dirty'):
                _, stats = run(build, 'pg2adot', ['--algorithm=lifting', *flags[1:]], path, backend)
                assert b'lifting: attractors=3\n' in stats
        for sample in range(args.cases):
            path.write_text(arena(rng, rng.randrange(64, 161)), encoding='utf-8')
            for tool, modes, backends in [
                ('pg2adot', ad_modes, ('fused', 'packed', 'dense', 'queue', 'dirty', 'byte', 'simd')),
                ('pg2pmdot', pm_modes, ('simd',)),
            ]:
                for flags in modes:
                    expected = run(baseline, tool, flags, path, 'scalar')
                    if baseline != build and tool == 'pg2adot':
                        current = run(build, tool, flags, path, 'scalar')
                        assert current[0] == expected[0], (sample, tool, flags)
                        assert shared_stats(current[1]) == shared_stats(expected[1]), (sample, tool, flags)
                        expected = current
                    for backend in backends:
                        actual = run(build, tool, flags, path, backend)
                        if flags[0] == '--algorithm=lifting-sym' and backend == 'fused':
                            check_symmetric_stats(expected[1], actual[1])
                            expected = expected[0], actual[1]
                        assert actual == expected, (sample, tool, flags, backend)
                        comparisons += 1
            _, diagnostics = run(build, 'pg2adot', ad_modes[3], path, 'dirty', report=True)
            recursive |= b'AD symmetric recursive rank check:' in diagnostics
    assert recursive, 'recursive symmetric path was not exercised'
    print(f'{comparisons} seeded backend comparisons agree, including JSON, stats and recursive symmetric checks')


if __name__ == '__main__':
    main()
