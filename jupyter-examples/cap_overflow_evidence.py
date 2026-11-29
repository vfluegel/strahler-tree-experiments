"""Reduce one raw cap recording after checking its matched passes and certificates."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path

from cap_overflow_bench import paired_rows, repeat_key, timing_eligible, unique_arms
from family_benchmarks import CAP_COUNTERS

ROW_FIELDS = ('family', 'game', 'backend', 'order', 'repeat', 'mode', 'cache', 'schedule',
              'outcome', 'seconds', 'native_cli_seconds', 'peak_rss_mib', 'stage', 'worker_limits_bytes',
              'final_pair', 'unresolved', 'won', 'winner_sha256', 'partition_sha256',
              'rounds', 'rounds_sha256', 'native_verification', 'independent_winner_check')
COLUMNS = (*ROW_FIELDS, 'machine_id', 'host_sequence_id', *CAP_COUNTERS, 'cutoffs',
           'speedup', 'cache_speedup', 'cache_schedule_matches', 'hot_speedup')


def cutoff_totals(passes):
    """Triples [cutoff, probes, productive] across all player passes, when available."""
    if not passes or any(p.get('cutoffs') is None for p in passes):
        return None
    counts = defaultdict(lambda: [0, 0])
    for p in passes:
        for cutoff, probes, productive in p['cutoffs']:
            counts[cutoff][0] += probes
            counts[cutoff][1] += productive
    return [[cutoff, *counts[cutoff]] for cutoff in sorted(counts)]


def compact(raw):
    document = json.loads(raw)
    pairs = paired_rows(document)
    metadata = document['metadata'].copy()
    manifest = metadata.pop('build_manifest')
    # Match the bytes emitted by ci/pm-cap-manifest.py.
    manifest_bytes = (json.dumps(manifest, indent=2) + '\n').encode()
    metadata.update(created_utc=document['created_utc'], raw_sha256=hashlib.sha256(raw).hexdigest(),
                    source_commit=manifest['revision'], binary_sha256=manifest['binary_sha256'],
                    build_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
                    compiler=manifest['compiler']['full_version'], buildtype=manifest['buildtype'],
                    source_sha256=manifest['source_sha256'], b_ndebug=manifest['b_ndebug'])
    metadata.setdefault('schedules', ['round-robin'])
    # A resumed recording can use different machines on different repeats.
    machines, hosts, rows = [], [], []
    rr = {(*repeat_key(r), r['mode'], r['cache']): r for r in document['rows']
          if r.get('schedule', 'round-robin') == 'round-robin'}
    comparisons = {(*repeat_key(p), p['mode'], p['cache'], p['schedule']): p for p in pairs}
    for r in document['rows']:
        if (r['binary_sha256'] != metadata['binary_sha256'] or r['memory_gib'] != metadata['memory_gib']
                or r['timeout_seconds'] != metadata['timeout_seconds']):
            raise ValueError('Row disagrees with the recorded binary or limits')
        schedule = r.get('schedule', 'round-robin')
        key = (*repeat_key(r), r['mode'], r['cache'])
        pair = comparisons.get((*key, schedule), {})
        work = r.get('pm_work', {})
        passes = r.get('pm_round_work', [])
        host = [[p[k] for k in ('player', 'k', 't', 'depth', 'active', 'backend')] for p in passes]
        if host and host not in hosts:
            hosts.append(host)
        if r['machine'] not in machines:
            machines.append(r['machine'])
        old = rr.get(key)
        hot_ratio = None
        if schedule == 'hot' and timing_eligible(old) and timing_eligible(r) and r['seconds'] > 0:
            hot_ratio = old['seconds'] / r['seconds']
        fields = dict(r, **work, schedule=schedule, machine_id=machines.index(r['machine']),
                      host_sequence_id=hosts.index(host) if host else None, cutoffs=cutoff_totals(passes),
                      speedup=pair.get('speedup'), cache_speedup=pair.get('cache_speedup'),
                      cache_schedule_matches=pair.get('cache_schedule_matches'), hot_speedup=hot_ratio)
        rows.append([fields.get(k) for k in COLUMNS])
    return dict(provenance=metadata, machines=machines,
                host_columns=['player', 'k', 't', 'depth', 'active', 'backend'],
                host_sequences=hosts, columns=COLUMNS, rows=rows)


def read_rows(doc):
    rows = [dict(zip(doc['columns'], values, strict=True)) for values in doc['rows']]
    unique_arms(rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recording', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.recording.resolve() == args.output.resolve():
        parser.error('Choose a separate output file for the compact rows')
    doc = compact(args.recording.read_bytes())
    rows = doc.pop('rows')
    # One line per run keeps the release data small and row diffs readable.
    header = json.dumps(doc, separators=(',', ':'))[:-1]
    body = ',\n'.join(json.dumps(row, separators=(',', ':')) for row in rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(f'{header},\n"rows":[\n{body}\n]}}\n')


if __name__ == '__main__':
    main()
