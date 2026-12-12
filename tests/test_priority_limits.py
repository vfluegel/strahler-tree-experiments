"""Cross-check winners across the former compact-priority cutoff."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from compare_oink import dot_winners, solution


def main(ad, pm):
    n = 1500
    with tempfile.TemporaryDirectory() as directory:
        game = Path(directory) / 'high.pg'
        # Both regions lead to a winning self-loop. The isolated even loop
        # belongs to Odd, so wcwc leaves its high priority in the residual.
        isolated = n - 2
        successors = [isolated if i == isolated else (n - 1 if i % 2 else n - 4)
                      for i in range(n)]
        game.write_text(f'parity {n - 1};\n' + ''.join(
            f'{i} {i} {i // 2 % 2} {target};\n' for i, target in enumerate(successors)))
        expected = {i: i % 2 for i in range(n)}
        oracle = os.environ.get('OINK_BIN') or shutil.which('oink')
        if oracle:
            sol = game.with_suffix('.sol')
            subprocess.run([oracle, '--zlk', '--output', sol, game], check=True,
                           capture_output=True, timeout=30)
            assert solution(sol.read_text(), n) == expected

        def run(binary, *flags, check=True):
            return subprocess.run([binary, *flags, game], check=check, text=True,
                                  capture_output=True, timeout=30)

        assert dot_winners(run(pm, '--labels=sets', f'--max-set-items={n}').stdout, n) == expected
        for algorithm in ('lifting', 'lifting-sym', 'zielonka', 'zielonka-sym'):
            passes = [()]
            if algorithm.startswith('lifting'):
                # The full universal host exceeds the default leaf budget.
                # A unary host suffices for this game's unshaved certificates.
                flags = [f'--algorithm={algorithm}', '--no-iter-shave']
                limited = run(ad, *flags, '--format=stats', check=False)
                assert limited.returncode == 4 and 'leaves' in limited.stderr, limited.stderr
                passes.append(('--no-iter-shave', '--tree-k=1'))
                passes.append(('--no-iter-shave', '--initial-shave=wcwc'))
            for flags in passes:
                result = json.loads(run(ad, f'--algorithm={algorithm}', *flags, '--format=json').stdout)
                assert result['complete'] and not result['unresolved']
                if '--initial-shave=wcwc' in flags:
                    assert result['regions'] == [[isolated], []]
                    assert [p['H'] for p in result['parameters']] == [750, 750]
                elif flags:
                    assert [p['H'] for p in result['parameters']] == [751, 750]
                for player in range(2):
                    won = set(result['regions'][player]) | set(result['initial_won'][player])
                    for shave in result['shaves']:
                        won.update(shave['attracted'][player])
                    assert won == {v for v in expected if expected[v] == player}, (algorithm, flags)


if __name__ == '__main__':
    main(*sys.argv[1:])
