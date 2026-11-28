"""Build the timing sidecar in the same Ninja graph as the linked pg2pmdot."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

# The ordinary Meson driver flags that do not select optimization or instrumentation.
KNOWN_FLAGS = set('''
    -c -MD -g -fPIC -fPIE -fno-omit-frame-pointer
    -Wall -Wextra -Wpedantic -Werror -Winvalid-pch
    -Wl,--as-needed -Wl,--no-undefined -Wl,--start-group -Wl,--end-group -Wl,-O1 -Wl,-s
    -Wl,-dead_strip_dylibs -Wl,-headerpad_max_install_names
'''.split())


def ordinary_flag(flag):
    return flag in KNOWN_FLAGS or re.fullmatch(r'(?:-[IDU]|-std=|-fvisibility=|-fdiagnostics-color=).+', flag) is not None


def response_file(path):
    try:
        data = path.read_bytes()
    except OSError as error:
        return dict(error=str(error))
    return dict(sha256=hashlib.sha256(data).hexdigest(), content=data.decode('utf-8', 'surrogateescape'))


def main(output, executable, source):
    build = executable.resolve().parent
    source = source.resolve()
    if not (source / '.git').exists():
        raise ValueError('The timing manifest requires a revision from the build source checkout')
    info = build / 'meson-info'
    options = {o['name']: o['value'] for o in json.loads((info / 'intro-buildoptions.json').read_text())}
    compiler = json.loads((info / 'intro-compilers.json').read_text())['host']['c']
    exelist = compiler['exelist']
    compiler_cache = exelist[0] if len(exelist) > 1 and Path(exelist[0]).name in ('ccache', 'sccache') else None
    ninja = [os.getenv('NINJA') or shutil.which('ninja') or shutil.which('ninja-build') or 'samu',
             '-C', str(build), '-t']
    inputs = set(subprocess.check_output([*ninja, 'inputs', '-E', executable.name], text=True).splitlines())
    # Ninja's raw database preserves response-file tokens even when Meson's compdb expands them.
    database = json.loads(subprocess.check_output([*ninja, 'compdb']))
    objects = {i for i in inputs if i.endswith('.o')}
    commands = [c for c in database if c['output'] in objects]
    link, = [c for c in database if c['output'] == executable.name]
    if {c['output'] for c in commands} != objects:
        raise ValueError('Missing compile command for a linked object')
    # Driver flags take effect in order, including CFLAGS after Meson's -O3.
    optimization, lto_flags = {}, {}
    instrumentation = set()
    unclassified, response_files = {}, {}
    kernel, = [c for c in commands if Path(c['file']).name == 'pm_lift.c']
    snapshot_verifier = None
    for entry in [*commands, link]:
        output_name = entry['output']
        driver, *flags = shlex.split(entry['command'])
        expected_driver = compiler['linker_exelist'][0] if entry is link else exelist[0]
        if entry is not link and driver == compiler_cache:
            expected_driver = exelist[1]
            if flags:
                driver = flags.pop(0)
        # Strip only Meson's expected option/operand pairs before interpreting standalone flags.
        for option, value in (('-o', output_name), ('-MQ', output_name), ('-MF', output_name + '.d')):
            if option in flags:
                i = flags.index(option)
                if flags[i + 1:i + 2] == [value]:
                    del flags[i:i + 2]
        levels = [f for f in flags if re.fullmatch(r'-O(?:[0-9]+|fast|[gsz])?', f)]
        optimization[output_name] = levels[-1] if levels else None
        lto = [f for f in flags if f in ('-fno-lto', '-flto') or f.startswith('-flto=')]
        if lto:
            lto_flags[output_name] = lto[-1]
        instrumentation.update(f for f in flags if
                               f in ('-p', '-pg', '--coverage', '-ftest-coverage', '-mfentry') or
                               f.startswith(('-fsanitize', '-fprofile-generate', '-fprofile-arcs',
                                             '-fprofile-instr-generate', '-fcoverage-',
                                             '-finstrument-functions', '-fxray-instrument', '-fcs-profile-generate',
                                             '-lasan', '-lubsan', '-ltsan', '-lmsan')))
        paths = {i for i in inputs if i.endswith(('.a', '.o'))} if entry is link else {entry['file']}
        unknown = set(flags).difference(levels, lto, instrumentation,
                                        (p for p in paths if not p.startswith(('-', '@'))))
        unknown = {f for f in unknown if not ordinary_flag(f)}
        if driver != expected_driver:
            unknown.add(driver)
        if unknown:
            unclassified[output_name] = sorted(unknown)
            optimization[output_name] = None
        for flag in unknown:
            parts = flag.split(',')[1:] if flag.startswith(('-Wl,', '-Wa,', '-Wp,')) else [flag]
            for token in parts:
                if token.startswith('@') and token not in response_files:
                    response_files[token] = response_file(Path(entry['directory']) / token[1:])
        if entry is kernel and not unknown:
            flags.remove('-c')
            macros = subprocess.check_output([driver, *flags, '-E', '-dM', '-MF', '/dev/null'],
                                             cwd=entry['directory'], text=True)
            snapshot_verifier = not any(m.startswith('#define NDEBUG ') for m in macros.splitlines())
    if options['b_sanitize'] not in ([], '', 'none'):
        instrumentation.add('b_sanitize')
    if options['b_coverage']:
        instrumentation.add('b_coverage')
    if options['b_pgo'] == 'generate':
        instrumentation.add('b_pgo=generate')
    optimized_levels = {'-O', '-O1', '-O2', '-O3', '-Ofast', '-Os', '-Oz'}
    optimized = (not unclassified and all(optimization[c['output']] in optimized_levels for c in commands) and
                 optimization[executable.name] in optimized_levels | {None})
    manifest = dict(binary_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),
                    revision=subprocess.check_output(['git', '-C', source, 'rev-parse', 'HEAD'], text=True).strip(),
                    compiler=compiler, compiler_cache=compiler_cache,
                    buildtype=options['buildtype'], b_ndebug=options['b_ndebug'],
                    b_lto=options['b_lto'], lto_flags=lto_flags, b_sanitize=options['b_sanitize'], b_coverage=options['b_coverage'],
                    b_pgo=options['b_pgo'], compile_commands=commands, link_command=link['command'],
                    optimization=optimization, optimized=optimized, instrumentation=sorted(instrumentation),
                    unclassified_args=unclassified, response_files=response_files, snapshot_verifier=snapshot_verifier,
                    source_sha256={p: hashlib.sha256((source / p).read_bytes()).hexdigest()
                                   for p in ('src/pm_cap.h', 'src/pm_lift.c')})
    output.write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
