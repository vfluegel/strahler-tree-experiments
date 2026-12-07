"""Launch the bounded CABP comparison from the repository root."""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from itertools import islice, product
import json
from pathlib import Path
import re
import sys
import tempfile
from time import monotonic

import family_benchmarks as family

sys.path.insert(0, str(family.ROOT / 'scripts'))
from gen_keiren import execute

CABP = family.HERE / 'cabp'
CACHE = family.ROOT / '.cache/cabp'
PINS = family.ROOT / '.cache/family-benchmarks'
BRANCH4 = 'cabp-branching-bisim-data4'
OINK = {'old': '85230b6d06307adbf6db6e474ec5fcf546b09400',
        'new': 'f46e4b0621434b3ab8042831038ca6d941f03473'}
LACE = '56d1c650fc8c3cc1e2280073bf701ba1892a7d72'
OINK_PATCH = '2dfba21e00df80893c8b36e4b7a4385c4091cae7c3f0bda1675b5d932973ad8e'


def preflight():
    family.require(family.sha256(family.ROOT / 'scripts/cabp-host-diagnostics.patch') == family.HOST_DIAGNOSTICS,
                   'Native diagnostic patch differs from the audited build recipe')
    native, oink = {}, {}
    for build, revision in [('old', family.CABP_PARENT), ('new', family.CABP_HEAD)]:
        native[build], paths = {}, {}
        for name in ('pg2adot', 'pg2pmdot', 'oink'):
            external = name == 'oink'
            binary = CACHE / (('oink-' if external else 'native-') + build) / name
            pinned, stamp = family.pin_binary(binary, PINS / 'bin', name)
            expected = (dict(source_commit=OINK[build], lace_commit=LACE, patch_sha256=OINK_PATCH)
                        if external else dict(source_commit=revision, patch_sha256=family.HOST_DIAGNOSTICS))
            family.require(expected.items() <= stamp.items(), f'{binary}: expected {expected}')
            if external:
                oink[build] = pinned, stamp
            else:
                native[build][name], paths[name] = stamp, pinned
        family.check_capabilities(paths, family.BACKENDS, family.SUPPORTED_ORDERS if build == 'new' else (),
                                  family.FIXED_BACKENDS, 'zielonka')
    return native, oink


def native_run(builds, build, label, jobs=2, **options):
    return family.run('cabp', CACHE / ('native-' + build), seconds=600, memory_gib=2, jobs=jobs,
                      output=CABP / (label + '-600s.json'), expected_build=builds[build], **options)


def threshold(builds):
    doc = native_run(builds, 'new', 'threshold', games=[BRANCH4], backends=['PM'],
                     pairs=[(1, 0), (2, 7), (3, 7)])
    witnessed = sorted((r['k'], r['t']) for r in doc['fixed_rows'] if r['outcome'] == 'solved')
    unresolved = sorted(r['k'] for r in doc['fixed_rows'] if r['outcome'] not in ('solved', 'unsolved'))
    if witnessed:
        print(f'{BRANCH4} plain PM solves below t=8 at {witnessed}.')
    elif unresolved:
        print(f'{BRANCH4} plain PM below t=8 remains open for k in {unresolved}.')
    else:
        print(f'{BRANCH4} plain PM ruled out through t=7 at every admissible k.')
    return doc


def comparison_result(head, old):
    if head is None:
        return 'open: no fixed HEAD witness'
    old_solve = next((row for row in old if row['outcome'] == 'solved'), None)
    if old_solve is not None:
        if any(row['outcome'] != 'unsolved' for row in old if row['t'] < old_solve['t']):
            return 'open: old solve with a smaller old budget unresolved'
        return 'old also solves at or below the HEAD witness'
    if [r['t'] for r in old] == list(range(head['t'] + 1)) and all(r['outcome'] == 'unsolved' for r in old):
        return 'strict decrease'
    return 'open: incomplete old evidence'


def run_cases(function, tasks):
    cancellation = family.Cancellation()
    tasks = iter(enumerate(tasks))
    pending, results = {}, {}
    with cancellation.handle_signals(), ThreadPoolExecutor(2) as pool:
        try:
            while True:
                cancellation.check()
                for index, task in islice(tasks, 2 - len(pending)):
                    pending[pool.submit(function, task, cancellation=cancellation)] = index
                if not pending:
                    break
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    results[pending.pop(future)] = future.result()
        except BaseException:
            cancellation.request()
            for future in pending:
                future.cancel()
            raise
    return [results[i] for i in range(len(results))]


def compare_case(args, *, cancellation):
    builds, game, backend, target_rows, hint = args
    gid = game['id']
    tag = f"compare-{gid}-{backend}"
    head = min((r for r in target_rows if r['outcome'] == 'solved'), default=None,
               key=lambda r: (r['t'], r['k']))
    head_label = 'threshold'
    if head is None:
        k, t = hint
        head_label = f'{tag}-new-{k}-{t}'
        new = native_run(builds, 'new', head_label, jobs=1, games=[gid], backends=[backend],
                         pairs=[(k, t)], first_solve=True, cancellation=cancellation)
        head = next((r for r in new['fixed_rows'] if r['outcome'] == 'solved'), None)
    old = []
    old_label = None
    if head is not None:
        old_label = f"{tag}-old-{head['k']}-{head['t']}"
        old = native_run(builds, 'old', old_label, jobs=1, games=[gid], backends=[backend],
                         pairs=[(head['k'], t) for t in range(head['t'] + 1)], first_solve=True,
                         cancellation=cancellation)['fixed_rows']
    return dict(game=gid, backend=backend, head_pair=[head['k'], head['t']] if head else None,
                head_record=head_label + '-600s.json', old_record=old_label and old_label + '-600s.json',
                old_probes=[[r['t'], r['outcome']] for r in old], result=comparison_result(head, old))


def compare(builds, games, target):
    # Recheck recorded pairs on HEAD. An adaptive shaving endpoint alone is insufficient.
    path = CABP / 'threshold-600s.json'
    if target is None and path.exists() and json.loads(path.read_bytes())['complete']:
        _, saved = family.recorded('cabp', path)
        if saved['build_provenance'] == builds['new'] and saved['timeout_seconds'] == 600 and saved['memory_gib'] == 2:
            target = saved
    tasks = []
    for backend in ('PM', 'PM+iter'):
        for game in sorted(games, key=lambda g: g['id'] != BRANCH4):
            gid = game['id']
            rows = []
            if gid == BRANCH4 and backend == 'PM':
                if target:
                    rows = [r for r in target['fixed_rows'] if r['game'] == gid and r['backend'] == backend]
                hint = (3, game['t_max'])
                adaptive = CABP / 'adaptive-data4-600s.json'
                if adaptive.exists() and json.loads(adaptive.read_bytes())['complete']:
                    _, doc = family.recorded('cabp', adaptive)
                    family.require(doc['build_provenance'] == builds['new'], 'Adaptive HEAD build mismatch')
                    tried = {(r['k'], r['t']) for r in rows}
                    hint = min((tuple(r['final_pair']) for r in doc['rows'] if r['game'] == gid and
                                r['backend'] == backend and r['outcome'] == 'solved' and
                                tuple(r['final_pair']) not in tried), key=lambda p: (p[1], p[0]), default=hint)
            elif backend == 'PM':
                hint = (3 if game['series'] == 'branching-bisim' else 2, 5)
            else:
                hint = (3 if gid == BRANCH4 else 2, 1)
            tasks.append((builds, game, backend, rows, hint))
    results = run_cases(compare_case, tasks)
    atomic_record(CABP / 'comparison-600s.json', results)
    for result in results:
        print(result['game'], result['backend'], result['head_pair'], result['result'])


def atomic_record(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        pending = Path(tmp) / path.name
        pending.write_text(json.dumps(value, indent=2) + '\n')
        pending.replace(path)


def oink_outcome(solver, code, expired, log):
    if expired:
        return 'timeout', None
    if 'verification error:' in log:
        exhausted = r'^(?:\[ *\d+(?:\.\d+)?\] )?verification error: not every vertex is won$'
        if (solver == 'strpm' and code == 255 and log.count('verification error:') == 1
                and re.search(exhausted, log, re.M) and 'Solved with k' not in log and 'solution verified' not in log):
            return 'search exhausted', None
        return 'error', None
    if code:
        return family.failure_outcome(code, log, oink=True), None
    verified = re.findall(r'\bsolution verified \(\d+ strategies\)\.$', log, re.M)
    pairs = re.findall(r'\bSolved with k = ([1-9]\d*), t = (\d+)$', log, re.M)
    fallback = re.findall(r'\bstrpm-simd exhausted representable parameters \(k <= \d+, t <= \d+\) '
                          r'with [1-9]\d* vertices unsolved; falling back to tangle learning\.$', log, re.M)
    if len(verified) == 1:
        if len(pairs) == log.count('Solved with k') == 1 and 'falling back to tangle learning' not in log:
            return 'solved', list(map(int, pairs[0]))
        if solver == 'strpm-simd' and len(fallback) == 1 and 'Solved with k' not in log:
            return 'verified fallback', None
    return 'error', None


def cached_oink(path, expected, solver):
    try:
        row = json.loads(path.read_bytes())
        if not isinstance(row, dict) or any(row.get(k) != v for k, v in expected.items()):
            return None
        if not (type(row['returncode']) is int and type(row['deadline_expired']) is bool
                and family.valid_time(row['seconds']) and family.valid_time(row['peak_rss_mib'])
                and row['started_utc']):
            return None
        outcome, pair = oink_outcome(solver, row['returncode'], row['deadline_expired'],
                                     row['stdout'] + '\n' + row['stderr'])
        if outcome != 'error' and (outcome, pair) == (row['outcome'], row['final_pair']):
            return outcome
    except (FileNotFoundError, KeyError, TypeError, ValueError):
        pass
    return None


def oink_case(args, seconds_limit=600, *, cancellation=None):
    build, tool, game, fixture, solver = args
    cancellation = cancellation or family.Cancellation()
    cancellation.check()
    binary, stamp = tool
    command = [str(binary), '--' + solver, '--no-single', '--no-loops', '--no-wcwc', '-v', '-i', str(fixture)]
    destination = CACHE / f'oink-{build}-{seconds_limit}s' / f"{game['id']}-{solver}.json"
    expected = dict(game=game['id'], fixture=game['file'], fixture_sha256=game['sha256'],
                    build_provenance=stamp, command=command, timeout_seconds=seconds_limit, memory_gib=2)
    cached = cached_oink(destination, expected, solver)
    if cached:
        print(destination, 'reused', cached, flush=True)
        return cached
    started = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        out, err = Path(tmp) / 'stdout', Path(tmp) / 'stderr'
        start = monotonic()
        result = execute(command, Path('/dev/null'), out, err, start + seconds_limit, 2 * 1024**3,
                         check_cancelled=cancellation.check)
        seconds = monotonic() - start
        stdout, stderr = (p.read_text(errors='replace') for p in (out, err))
    outcome, pair = oink_outcome(solver, result.code, result.timed_out, stdout + '\n' + stderr)
    atomic_record(destination, dict(expected, started_utc=started, deadline_expired=result.timed_out,
                                    returncode=result.code, outcome=outcome, final_pair=pair, seconds=seconds,
                                    peak_rss_mib=result.peak_rss_mib, stdout=stdout, stderr=stderr))
    print(destination, outcome, pair, flush=True)
    return outcome


def run_oink(oink, games):
    fixtures = {g['id']: family.pin_file(CABP / g['file'], PINS / 'fixtures' / g['sha256'] / Path(g['file']).name,
                                          g['sha256'], 0o444) for g in games}
    tasks = [(build, oink[build], g, fixtures[g['id']], solver)
             for build, g, solver in product(oink, games, ('strpm', 'strpm-simd'))]
    if 'error' in run_cases(oink_case, tasks):
        raise SystemExit('Oink errors recorded. Inspect the per-case JSON.')


def decisive(builds, games):
    ids = [g['id'] for g in games]
    native_run(builds, 'new', 'decisive-ad-sym', games=ids, backends=['AD-sym'], pairs=[(1, 0)])
    head = native_run(builds, 'new', 'decisive-pm-iter-new', games=ids, backends=['PM+iter'], pairs=[(2, 1)])
    old = native_run(builds, 'old', 'decisive-pm-iter-old', games=ids, backends=['PM+iter'], pairs=[(2, 0), (2, 1)])
    for row in head['fixed_rows']:
        prior = sorted((r for r in old['fixed_rows'] if r['game'] == row['game']), key=lambda r: r['t'])
        print(row['game'], 'PM+iter at k=2:', comparison_result(row if row['outcome'] == 'solved' else None, prior))


def generated(builds, oink, games):
    ids = [g['id'] for g in games]
    anchors = [size for size, name in family.CABP_ANCHORS.items()
               if (CABP / name).is_file() and json.loads((CABP / name).read_bytes())['complete']]
    # Standalone frontiers with fewer anchors keep separate checkpoints.
    label = 'generated-adaptive-' + ('after-' + '-'.join(map(str, anchors)) if anchors else 'from-5')
    native_run(builds, 'new', label, games=ids, orders=family.SUPPORTED_ORDERS, fixed=False, cabp_anchors=anchors)
    run_oink(oink, games)
    baseline_build = dict(builds['new'], oink=oink['new'][1])
    native_run({'new': baseline_build}, 'new', 'generated-zielonka-serial', jobs=1, games=ids,
               backends=family.BASELINES, oink=CACHE / 'oink-new/oink')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', nargs='?', default='all',
                        choices=('all', 'default', 'preflight', 'decisive', 'target', 'generated', 'oink', 'compare',
                                 'adaptive', 'min-t'))
    stage = parser.parse_args().stage
    builds, oink = preflight()
    all_stages = stage in ('all', 'default')
    catalog = family.manifest('cabp', include_generated=all_stages or stage in ('preflight', 'decisive', 'generated'))['games']
    games = [g for g in catalog if not g.get('generated')]
    new = [g for g in catalog if g.get('generated') and g['series'] == 'strong-bisim']
    if stage == 'preflight':
        print(f'Validated both native and both Oink builds and {len(catalog)} CABP fixtures.')
    if all_stages or stage == 'decisive':
        decisive(builds, new)
    target = threshold(builds) if all_stages or stage == 'target' else None
    if all_stages or stage == 'oink':
        run_oink(oink, games)
    if all_stages or stage == 'compare':
        compare(builds, games, target)
    if all_stages or stage == 'adaptive':
        for size in (2, 4):
            native_run(builds, 'new', f'adaptive-data{size}', games=[g['id'] for g in games if g['data_size'] == size],
                       orders=family.SUPPORTED_ORDERS, fixed=False)
    if all_stages or stage == 'generated':
        generated(builds, oink, new)
    if stage == 'min-t':
        for build in ('new', 'old'):
            native_run(builds, build, 'min-t-' + build, min_t=True,
                       backends=['PM', 'PM+iter'] if build == 'old' else family.FIXED_BACKENDS)


if __name__ == '__main__':
    main()
