"""Replay deep root and sparse hot passes and two concurrent writers to the same stderr."""

from collections import Counter
import os
import resource
import subprocess
import sys


def run(mode, game, limit=None, interval=1, schedule="round-robin"):
    env = dict(os.environ, STRAHLER_PM_CAP_OVERFLOW=mode, STRAHLER_PM_CAP_METRICS='1',
               STRAHLER_PM_BACKEND='scalar', STRAHLER_PM_CAP_INTERVAL=str(interval), STRAHLER_PM_CAP_CACHE='off')
    env['STRAHLER_PM_CAP_SCHEDULE'] = schedule
    return subprocess.run([sys.argv[1], mode], input=game, env=env, preexec_fn=limit,
                          text=True, capture_output=True, check=True).stderr


def limit_address_space():
    resource.setrlimit(resource.RLIMIT_AS, (48 * 1024**2, 48 * 1024**2))


def main():
    # ASan reserves a large virtual address range for shadow memory.
    limited = sys.platform.startswith('linux') and sys.argv[2] == 'none'
    root = run('root', '0 268435455 1 0;', limit_address_space if limited else None)
    assert root.startswith('PM cap ') and len(root.splitlines()) == 1, root
    fields = dict(word.split('=') for word in root.split()[2:])
    for key, value in dict(depth='134217728', probes='1', productive='1', root_jumps='1',
                           alloc_failures='0', cutoffs_failed='0', cutoffs='-1:1:1').items():
        assert fields[key] == value, root
    print(f'Verified deep root pass (48 MiB RLIMIT_AS applied: {limited}): {root.strip()}')
    sparse = run('prefix', 'parity 1;\n0 250435455 1 0;\n1 268435455 1 1;\n',
                 limit_address_space if limited else None, interval=67108864, schedule='hot')
    fields = dict(word.split('=') for word in sparse.split()[2:])
    assert (fields['probes'], fields['cutoffs'], fields['cutoffs_failed'], fields['alloc_failures']) == (
        '1', '4194303:1:1', '0', '0'), sparse
    print(f'Verified sparse hot pass (48 MiB RLIMIT_AS applied: {limited}): {sparse.strip()}')
    even, odd, *concurrent = run('off', '0 0 0 0;').splitlines(keepends=True)
    assert even.startswith('PM cap player=0 ') and odd.startswith('PM cap player=1 ')
    assert Counter(concurrent) == {even: 3000, odd: 3000}
    print('All 6000 concurrent records match their serial references.')


if __name__ == '__main__':
    main()
