#!/usr/bin/env python3
"""Matched CABP/Nester prefix-probe comparisons using the notebook worker.

All recorded rows are freshly measured. A timeout is not a negative result.
This runner does not change any committed recording or infer solved cases.
"""
import argparse
from ctypes import c_size_t
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

import family_benchmarks as fb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def checkpoint(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(document, indent=1) + '\n')
    tmp.replace(path)


def cases(families, selected):
    result = []
    for family in families:
        doc = fb.manifest(family)
        recording = json.loads((HERE / family / 'table-orders-canonical-60s.json').read_text())
        refs = {r['game']: r for r in recording['references']}
        for game in doc['games']:
            if selected and game['id'] not in selected:
                continue
            ref = refs[game['id']]
            if ref['outcome'] != 'solved':
                raise ValueError(f"Missing independent winner reference: {game['id']}")
            path = HERE / family / ref['bitset_file']
            digest = ref['bitset_sha256']
            fb.load_winners(path, game, digest)
            result.append((family, game, path, digest))
    if not result or (selected and set(selected) != {g['id'] for _, g, _, _ in result}):
        raise ValueError('Unknown or empty case selection')
    return result


def build_identity(build, allow_debug, binary=None):
    path = build / 'pm-cap-build.json'
    if not path.is_file():
        raise ValueError('Build the pm-cap-manifest Meson target before recording')
    manifest = json.loads(path.read_text())
    if manifest['binary_sha256'] != fb.sha256(binary or build / 'pg2pmdot'):
        raise ValueError('Executable digest differs from its build manifest')
    if (not manifest.get('compile_commands') or not manifest.get('link_command') or
            not isinstance(manifest.get('unclassified_args'), dict)):
        raise ValueError('Missing effective build arguments; rebuild pm-cap-manifest')
    verifier = manifest['snapshot_verifier']
    if (not re.fullmatch(r'[0-9a-f]{40,64}', manifest['revision']) or
            any(not re.fullmatch(r'[0-9a-f]{64}', manifest['source_sha256'][p])
                for p in ('src/pm_cap.h', 'src/pm_lift.c')) or
            not manifest['compiler']['version'] or not manifest['b_ndebug'] or
            (verifier is not None and type(verifier) is not bool)):
        raise ValueError('Invalid cap build manifest')
    if not allow_debug and (manifest['unclassified_args'] or manifest['buildtype'].startswith('debug') or
                            verifier is not False or not manifest['optimized'] or manifest['instrumentation']):
        raise ValueError('Timing requires classified arguments, optimization, and disabled instrumentation '
                         'and verifier; use --allow-debug for diagnostics')
    return manifest


def machine_identity():
    cpu = platform.processor() or platform.machine()
    if platform.system() == 'Linux':
        info = Path('/proc/cpuinfo').read_text()
        match = re.search(r'^(?:model name|Hardware)\s*:\s*(.+)$', info, re.MULTILINE)
        if match:
            cpu = match[1]
    elif platform.system() == 'Darwin':
        result = subprocess.run(['sysctl', '-n', 'machdep.cpu.brand_string'], capture_output=True, text=True)
        cpu = result.stdout.strip() or cpu
    return dict(host_sha256=hashlib.sha256(platform.node().encode()).hexdigest(),
                cpu=cpu, architecture=platform.machine(), kernel=platform.platform())


def check_intervals(records, mode, requested):
    for p in records:
        enabled = (mode != 'off' and p['active'] and p['k'] >= 2 and
                   p['depth'] >= (2 if mode == 'prefix' else 1))
        default = max(fb.CAP_TUNING['min_base'], p['active'] // fb.CAP_TUNING['base_divisor'])
        expected = (requested or default) if enabled else 0
        period = (1 if mode == 'root' else p['depth'] if mode == 'all' else 0) if enabled else 0
        if p['root_period'] != period or any(p[k] != v for k, v in fb.CAP_TUNING.items()):
            raise ValueError('Native scheduler parameters differ from the requested policy')
        if p['base_interval'] != expected:
            raise ValueError(f"Native base interval {p['base_interval']} differs from expected {expected}")


def repeat_key(row):
    return row['family'], row['game'], row['backend'], row['order'], row['repeat']


def unique_arms(rows):
    seen = set()
    for row in rows:
        key = (*repeat_key(row), row['mode'], row['cache'], row['schedule'])
        if key in seen:
            raise ValueError(f'Unexpected or duplicate arm: {key}')
        seen.add(key)
    return seen


def resume_rows(rows, arms, machine):
    unique_arms(rows)
    groups = {}
    for row in rows:
        groups.setdefault(repeat_key(row), []).append(row)
    kept = []
    for group in groups.values():
        seen = {(r['mode'], r['cache'], r['schedule']) for r in group}
        if not seen <= set(arms):
            raise ValueError('Unexpected or duplicate arm in checkpoint')
        if seen == set(arms):
            if any(r['machine'] != group[0]['machine'] for r in group):
                raise ValueError('Completed repeat mixes execution hosts')
        elif any(r['machine'] != machine for r in group):
            continue  # Re-measure this entire incomplete repeat on the current host.
        kept.extend(group)
    return kept


def run(args):
    if args.seconds <= 0 or args.memory_gib < 1:
        raise ValueError('Positive time/memory limits required')
    if args.probe_interval is not None and not 1 <= args.probe_interval <= c_size_t(-1).value // 8:
        raise ValueError('Probe interval must be in 1..SIZE_MAX/8')
    build = args.build_dir.resolve()
    output = args.output.resolve()
    if any(output.is_relative_to(HERE / f) for f in ('cabp', 'nester')):
        raise ValueError('Use a new output outside the recorded family directories')
    games = cases(args.families, args.games)
    if len(set(args.modes)) != len(args.modes) or 'off' not in args.modes:
        raise ValueError('Choose distinct modes including the fresh off baseline')
    if len(set(args.caches)) != len(args.caches) or 'off' not in args.caches:
        raise ValueError('Choose distinct cache modes including off')
    if len(set(args.schedules)) != len(args.schedules):
        raise ValueError('Choose distinct schedules')
    parent = Path.home() / 'scratch' if output.is_relative_to('/tmp') else output.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.strahler-cap-', dir=parent) as stage:
        binary = Path(stage) / 'pg2pmdot'
        shutil.copyfile(build / binary.name, binary)
        binary.chmod(0o500)
        manifest = build_identity(build, args.allow_debug, binary)
        return record(args, output, games, binary, manifest)


def record(args, output, games, binary, manifest):
    import ijson

    machine = machine_identity()
    limits = fb.worker_limits(args.memory_gib)
    metadata = dict(
        runner_commit=subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
        build_manifest=manifest, allow_debug=args.allow_debug, worker_sha256=fb.sha256(HERE / 'family_benchmarks.py'),
        runner_sha256=fb.sha256(Path(__file__)), ijson_version=ijson.__version__,
        solver_version=subprocess.check_output([str(binary), '--version'], text=True).strip(),
        python_version=platform.python_version(),
        timeout_seconds=args.seconds, memory_gib=args.memory_gib, jobs=1,
        pm_backend=args.pm_backend, probe_interval=args.probe_interval,
        schedules=args.schedules, schedule_parameters=fb.CAP_TUNING,
        families=args.families, modes=args.modes, caches=args.caches, orders=args.orders, backends=args.backends,
        fixed_pair=args.pair, repeats=args.repeats,
        fixtures={g['id']: g['sha256'] for _, g, _, _ in games},
        reference_sha256={g['id']: digest for _, g, _, digest in games},
        timing='Same bounded worker as notebooks; serial interleaved runs on this binary only')
    if output.exists():
        document = json.loads(output.read_text())
        if (document['metadata'] != metadata or
                any(r['binary_sha256'] != manifest['binary_sha256'] for r in document['rows'])):
            raise ValueError('Resume settings or provenance mismatch; use a new output file')
    else:
        document = dict(metadata=metadata, created_utc=datetime.now(timezone.utc).isoformat(), rows=[])
    arms = [(mode, cache, schedule) for mode in args.modes
            for cache in (['off'] if mode == 'off' else args.caches)
            for schedule in (['round-robin'] if mode == 'off' else args.schedules)]
    document['rows'] = resume_rows(document['rows'], arms, machine)
    saved = unique_arms(document['rows'])
    for family, game, ref, digest in games:
        for backend in args.backends:
            for order in (['fixed'] if args.pair else args.orders):
                for repeat in range(args.repeats):
                    # Reverse the order every other repeat to mitigate warmup bias.
                    for mode, cache, schedule in (reversed(arms) if repeat % 2 else arms):
                        row = dict(family=family, game=game['id'], backend=backend,
                                   order=order, mode=mode, cache=cache, schedule=schedule, repeat=repeat, machine=machine,
                                   binary_sha256=manifest['binary_sha256'])
                        key = (*repeat_key(row), mode, cache, schedule)
                        if key in saved:
                            continue
                        request = dict(game=game, backend=backend, path=str((HERE / family / game['file']).resolve()),
                                       build_dir=str(binary.parent), memory_gib=args.memory_gib,
                                       fixture_sha256=game['sha256'], reference_sha256=digest,
                                       cache=str(binary.parent), reference=str(ref), pm_backend=args.pm_backend,
                                       cap_overflow=mode, cap_cache=cache, cap_schedule=schedule, probe_interval=args.probe_interval)
                        if args.pair:
                            request['pair'] = args.pair
                        else:
                            request['order'] = order
                        row.update(fb.measure(request, args.seconds))
                        if row['outcome'] in ('solved', 'unsolved'):
                            if row['worker_limits_bytes'] != limits:
                                raise ValueError('Worker did not install the requested platform limits')
                            if not row['independent_winner_check'] or not row['native_verification']:
                                raise ValueError('Missing native or independent verification')
                            check_intervals(row['pm_round_work'], mode, args.probe_interval)
                        document['rows'].append(row)
                        saved.add(key)
                        checkpoint(output, document)
                        print(f"{game['id']} {backend} {order} {mode}/{cache}/{schedule}: {row['outcome']} {row['seconds']:.3f}s", flush=True)
    return document


def paired_rows(document):
    rows = document['rows']
    metadata = document.get('metadata', {})
    # The pinned pre-scheduler runner emitted only round-robin recordings.
    legacy = metadata.get('runner_sha256') == (
        '99cf7e61d9ec586bbfd90982510655433a7927558d3364401b57461bd5bb99cf')
    if legacy:
        rows = [{'schedule': 'round-robin', **row} for row in rows]
    declared = metadata.get('schedules', ['round-robin'] if legacy else None)
    if (not isinstance(declared, list) or not declared or any(s not in fb.SCHEDULES for s in declared) or
            (legacy and declared != ['round-robin'])):
        raise ValueError('Missing or invalid schedules in provenance')
    for row in rows:
        if row['mode'] == 'off':
            if (row['cache'], row.get('schedule')) != ('off', 'round-robin'):
                raise ValueError('Cap-off schedule in provenance requires the shared round-robin baseline')
        elif row.get('schedule') not in declared:
            raise ValueError('Recorded schedule differs from provenance')
    unique_arms(rows)
    baseline = {repeat_key(r): r for r in rows if r['mode'] == 'off'}
    uncached = {(*repeat_key(r), r['mode'], r['schedule']): r for r in rows if r['cache'] == 'off'}
    completed = ('solved', 'unsolved')
    identity = ('player', 'k', 't', 'depth', 'active')
    schedule = ('base_interval', 'lifts', 'attempts', 'jumps', 'probes', 'productive',
                'root_probes', 'root_jumps', 'finite_jumps', 'top_jumps')

    if not legacy:
        schedule += ('schedule', 'root_period', *fb.SCHEDULER_COUNTERS)

    def passes(run, fields):
        return [tuple(p[k] for k in fields) for p in run['pm_round_work']]

    def match(old, row):
        if any(old[k] != row[k] for k in ('binary_sha256', 'machine')):
            raise ValueError('Pair mixes binaries or execution hosts')
        if old['outcome'] in completed and row['outcome'] in completed:
            if not old['worker_limits_bytes'] or old['worker_limits_bytes'] != row['worker_limits_bytes']:
                raise ValueError('Worker resource limits differ')
            if any(old[k] != row[k] for k in ('outcome', 'partition_sha256', 'won', 'unresolved', 'winner_sha256')):
                raise ValueError('Completion or certified partition mismatch')
            if old['final_pair'] != row['final_pair'] or passes(old, identity) != passes(row, identity):
                raise ValueError('Host sequence mismatch')
            if old['dispatch'] != row['dispatch'] or passes(old, ('backend',)) != passes(row, ('backend',)):
                raise ValueError('Lifting backend sequence mismatch')
            if old['rounds_sha256'] != row['rounds_sha256']:
                raise ValueError('Reported labels or rounds differ')

    def timing_eligible(run):
        return (run and run['outcome'] == 'solved' and run['native_verification'] and
                run['independent_winner_check'] and not run['pm_work']['alloc_failures'] and
                not run['pm_work']['budget_refused'])

    if not legacy and metadata.get('schedule_parameters') != fb.CAP_TUNING:
        raise ValueError('Unexpected scheduler tuning in provenance')
    peers = baseline.copy()
    for row in rows:
        if row['outcome'] in completed and any(
                'backend' not in p or 'base_scratch_failed' not in p for p in row['pm_round_work']):
            raise ValueError('Recording lacks per-pass backend or base scratch telemetry; re-record these arms')
        if not legacy and row['outcome'] in completed:
            for p in row['pm_round_work']:
                if p['schedule'] != row['schedule'] or any(p[k] != v for k, v in fb.CAP_TUNING.items()):
                    raise ValueError('Recorded schedule or tuning differs from native pass')
                if p.get('cutoffs_failed', 0) != int(p['cutoffs'] is None):
                    raise ValueError('Invalid per-cutoff telemetry')
            check_intervals(row['pm_round_work'], row['mode'], metadata['probe_interval'])
        key = repeat_key(row)
        peer = peers.get(key)
        if peer is not None:
            match(peer, row)
        if row['outcome'] in completed and (peer is None or peer['outcome'] not in completed):
            peers[key] = row
    result = []
    for row in rows:
        if row['mode'] == 'off':
            continue
        old = baseline.get(repeat_key(row), {'outcome': 'pending', 'seconds': None})
        plain = uncached.get((*repeat_key(row), row['mode'], row['schedule']))
        old_work, work = old.get('pm_work', {}), row.get('pm_work', {})
        plain_work = plain.get('pm_work', {}) if plain else {}
        eligible = timing_eligible(row) and row['seconds'] > 0
        schedule_matches = None
        if plain and plain['outcome'] in completed and row['outcome'] in completed:
            match(plain, row)
            schedule_matches = True
            for i, (p, q) in enumerate(zip(plain['pm_round_work'], row['pm_round_work'], strict=True)):
                fields = schedule
                if not legacy and p['cutoffs'] is not None and q['cutoffs'] is not None:
                    fields += ('cutoffs',)
                elif not legacy and schedule_matches:
                    schedule_matches = None
                if any(p[k] != q[k] for k in fields):
                    if not any(r['base_scratch_failed'] or (not legacy and r['hot_failed']) for r in (p, q)):
                        raise ValueError(f'Cache variant changed the per-pass probe schedule at pass {i + 1}')
                    schedule_matches = False
        result.append(dict(family=row['family'], machine=row['machine'], game=row['game'], backend=row['backend'],
                           order=row['order'], repeat=row['repeat'], schedule=row['schedule'], mode=row['mode'], cache=row.get('cache', 'off'),
                           uncached_probe_s=plain['seconds'] if plain else None,
                           cache_speedup=plain['seconds']/row['seconds'] if eligible and timing_eligible(plain) and schedule_matches else None,
                           uncached_probe_edges=plain_work.get('probe_edges'),
                           cache_hits=work.get('cache_hits'), cache_rebuilds=work.get('cache_rebuilds'),
                           skipped=work.get('skipped'), bucket_scans=work.get('bucket_scans'),
                           refresh_vertices=work.get('refresh_vertices'), maintenance_edges=work.get('maintenance_edges'),
                           trap_updates=work.get('trap_updates'), trap_rebuilds=work.get('trap_rebuilds'),
                           baseline_status=old['outcome'], probe_status=row['outcome'],
                           baseline_s=old['seconds'], probe_s=row['seconds'],
                           speedup=old['seconds']/row['seconds'] if eligible and timing_eligible(old) else None,
                           baseline_pair=old.get('final_pair'), probe_pair=row.get('final_pair'),
                           baseline_lifts=old_work.get('lifts'), probe_lifts=work.get('lifts'),
                           baseline_attempts=old_work.get('attempts'), probe_attempts=work.get('attempts'),
                           probes=work.get('probes'), jumps=work.get('jumps'),
                           proper_jumps=(work['jumps'] - work['root_jumps']) if 'jumps' in work else None,
                           root_jumps=work.get('root_jumps'), finite_jumps=work.get('finite_jumps'),
                           top_jumps=work.get('top_jumps'), alloc_failures=work.get('alloc_failures'),
                           budget_refused=work.get('budget_refused'), base_scratch_failed=work.get('base_scratch_failed'),
                           uncached_base_scratch_failed=plain_work.get('base_scratch_failed'),
                           cutoffs_failed=work.get('cutoffs_failed'), cache_schedule_matches=schedule_matches,
                           probe_edges=work.get('probe_edges'),
                           baseline_rss=old.get('peak_rss_mib'), probe_rss=row.get('peak_rss_mib')))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--families', nargs='+', choices=('cabp', 'nester'), default=['cabp', 'nester'])
    parser.add_argument('--games', nargs='+')
    parser.add_argument('--build-dir', type=Path, default=ROOT / 'build')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=60)
    parser.add_argument('--memory-gib', type=int, default=2)
    parser.add_argument('--orders', nargs='+', choices=fb.SUPPORTED_ORDERS, default=['monotone-tab'])
    parser.add_argument('--backends', nargs='+', choices=('PM', 'PM+iter'), default=['PM', 'PM+iter'])
    parser.add_argument('--modes', nargs='+', choices=('off', 'prefix', 'all', 'root'), default=['off', 'prefix'])
    parser.add_argument('--caches', nargs='+', choices=('off', 'traps', 'buckets', 'incremental', 'adaptive'),
                        default=['off', 'adaptive'])
    parser.add_argument('--schedules', nargs='+', choices=fb.SCHEDULES, default=['round-robin'])
    parser.add_argument('--pm-backend', choices=('scalar', 'simd'), default='simd')
    parser.add_argument('--probe-interval', type=int)
    parser.add_argument('--allow-debug', action='store_true', help='Permit diagnostic timings for builds '
                        'with unclassified arguments, instrumentation, the verifier or disabled optimization')
    parser.add_argument('--pair', type=int, nargs=2, metavar=('K', 'T'))
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--summarize', action='store_true')
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('repeats must be positive')
    doc = json.loads(args.output.read_text()) if args.summarize else run(args)
    print(json.dumps(paired_rows(doc), indent=1))


if __name__ == '__main__':
    main()
