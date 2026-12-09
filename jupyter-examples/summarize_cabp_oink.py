"""Print the Oink STRPM summary from the cached ten-minute CABP recordings."""

import argparse
import hashlib
import json
from pathlib import Path

from cabp_sweep import CABP, CACHE, OINK, oink_outcome, output_dir


def summary(run_dir=None):
    if run_dir is None:
        run_dir = output_dir()
    fixtures = {}
    for name in ('adaptive-data2', 'adaptive-data4', 'generated-adaptive-after-2-4'):
        fixtures.update(json.loads((CABP / f'{name}-600s.json').read_bytes())['fixture_sha256'])

    builds, rows = {}, []
    for build, revision in OINK.items():
        for game, digest in sorted(fixtures.items()):
            for solver in ('strpm', 'strpm-simd'):
                path = run_dir / f'oink-{build}-600s' / f'{game}-{solver}.json'
                raw = path.read_bytes()
                record = json.loads(raw)
                stamp = record['build_provenance']
                expected = builds.setdefault(build, stamp)
                assert stamp == expected and stamp['source_commit'] == revision
                assert record['game'] == game and record['fixture_sha256'] == digest
                assert record['timeout_seconds'] == 600 and record['memory_gib'] == 2
                assert record['command'][1:-1] == [
                    '--' + solver, '--no-single', '--no-loops', '--no-wcwc', '-v', '-i']
                outcome, pair = oink_outcome(solver, record['returncode'], record['deadline_expired'],
                                             record['stdout'] + '\n' + record['stderr'])
                assert outcome != 'error' and (outcome, pair) == (record['outcome'], record['final_pair'])
                rows.append(dict(game=game, build=build, solver=solver, outcome=outcome, final_pair=pair,
                                 seconds=record['seconds'], source_sha256=hashlib.sha256(raw).hexdigest()))
    source = 'oink-{build}-600s/{game}-{solver}.json'
    if run_dir.resolve() == CACHE:
        source = '.cache/cabp/' + source
    return dict(source=source, timeout_seconds=600,
                memory_gib=2, build_provenance=builds, fixture_sha256=fixtures, rows=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, help='directory containing the Oink case records')
    print(json.dumps(summary(parser.parse_args().run_dir), indent=2))
