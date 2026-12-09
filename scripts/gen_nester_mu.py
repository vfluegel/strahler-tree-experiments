#!/usr/bin/env python3
"""Reproduce the plain MLSolver 1.2 #nester games and their notebook manifest."""

import bz2
import json
from pathlib import Path
import subprocess
import tempfile

from check_nester_mlsolver import generate, size, winners
from gen_notebook_families import ROOT, pg_metadata, sha256
from family_benchmarks import add_vertices, publish_winners, save_winners


def small_reference(directory, binary, raw, game):
    regions = winners(binary, raw, timeout=3)
    bits = [bytearray((game['vertices'] + 7) // 8) for _ in regions]
    for side, region in zip(bits, regions):
        add_vertices(side, region, game['vertices'])
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        pending = Path(tmp) / 'winners.gz'
        save_winners(pending, bits, game)
        pending.chmod(0o644)
        path, digest = publish_winners(pending, directory / 'references')
    return dict(bitset_file=str(path.relative_to(directory)), bitset_sha256=digest,
                won_even_odd=list(map(len, regions)))


def main():
    cache = Path('.cache/mlsolver')
    binary = cache / 'mlsolver/bin/mlsolver'
    defs = cache / 'mlsolver/test/defs.txt'
    zielonka = cache / 'repo-build/pg2adot'
    directory = ROOT / 'jupyter-examples/nester-mu'
    provenance = dict(
        generator='MLSolver 1.2', tarball='mlsolver.tgz', tarball_sha256=sha256(cache / 'mlsolver.tgz'),
        binary_sha256=sha256(binary), defs_sha256=sha256(defs),
        ocaml_version=subprocess.check_output([cache / 'install/bin/ocamlopt', '-version'], text=True).strip(),
        command=f"{binary} -ve -env {defs} --validity lmmc -pg '#nester({{n}})'",
        compression='bzip2 -9 of MLSolver stdout',
        small_reference_command=f'{zielonka} --algorithm=zielonka --format=winners',
        small_reference_binary_sha256=sha256(zielonka))
    games = []
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        for n in range(1, 8):
            formula = f'#nester({n})'
            raw = generate(binary, formula, ['-env', defs])
            path = Path(tmp) / f'Nester-mu-n={n}.gm.bz2'
            path.write_bytes(bz2.compress(raw, compresslevel=9))
            meta = pg_metadata(path)
            assert size(raw) == (meta['vertices'], meta['edges'])
            game = dict(n=n, file=path.name, formula=formula, sha256=sha256(path),
                        priorities=len(meta['raw_priorities']), **meta)
            if n <= 3:
                game.update(small_reference(directory, zielonka, raw, game))
            games.append(game)
            print(f"{formula}: {meta['vertices']:,} vertices, {meta['edges']:,} edges", flush=True)
        manifest = Path(tmp) / 'plain-manifest.json'
        manifest.write_text(json.dumps(dict(provenance=provenance, games=games), indent=2) + '\n')
        for game in games:
            (Path(tmp) / game['file']).replace(directory / game['file'])
        manifest.replace(directory / manifest.name)


if __name__ == '__main__':
    main()
