#!/usr/bin/env python3
"""Regenerate Keiren's Nester games with MLSolver and compare them with the archive."""

import argparse
import bz2
import hashlib
import json
from pathlib import Path
import subprocess

FIXTURES = Path(__file__).resolve().parents[1] / "jupyter-examples" / "nester"


def nester(n):
    """Expand Keiren's NesterSpec.form(n)."""
    body = f"(q_{n} | (<a>(X_{n})))"
    for i in range(n - 1, 0, -1):
        body = f"(q_{i} | (<a>(X_{i} & {body})))"
    for i in range(n, 0, -1):
        binder = "nu" if i % 2 else "mu"
        body = f"({binder} X_{i}.{body})"
    return f"({body} | ~{body})"


def generate(mlsolver, formula, options=()):
    command = [mlsolver, "-ve", *options, "--validity", "lmmc", "-pg", formula]
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"MLSolver exited {result.returncode}\n{result.stderr[-2000:].decode()}")
    return result.stdout


def size(game):
    # The unannotated -pg output has two header lines and nonempty successor lists.
    vertices = game.count(b"\n") - 2
    if not game.startswith(f"parity {vertices - 1};\nstart 0;\n".encode()):
        raise ValueError("Unexpected MLSolver game header or start vertex")
    return vertices, vertices + game.count(b",")


def winners(pg2adot, game, timeout=None):
    result = json.loads(subprocess.check_output(
        [pg2adot, "--algorithm=zielonka", "--format=winners"], input=game, timeout=timeout))
    even, odd = result["regions"]
    if not result["complete"] or sorted(even + odd) != list(range(size(game)[0])):
        raise ValueError("Incomplete Zielonka partition")
    return even, odd


def check_case(mlsolver, pg2adot, entry, compact):
    n = entry["n"]
    name = f"Nestern={n}{'_compact' if compact else ''}.gm.bz2"
    options = ["--option", "comp"] if compact else []
    defs = mlsolver.parents[1] / "test" / "defs.txt"
    macro_vertices, macro_edges = size(generate(
        mlsolver, f"#nester({n})", ["-env", defs, *options]))
    packed = (FIXTURES / name).read_bytes()
    if not compact and (entry["file"] != name or
                        hashlib.sha256(packed).hexdigest() != entry["sha256"]):
        raise ValueError(f"{name}: manifest filename or SHA-256 mismatch")

    generated = generate(mlsolver, nester(n), options)
    bundled = bz2.decompress(packed)
    if generated != bundled:
        raise ValueError(f"{name}: MLSolver output differs from decompressed fixture")
    if bz2.compress(generated) != packed:
        raise ValueError(f"{name}: bzip2 -9 bytes differ")
    vertices, edges = size(generated)
    if macro_vertices == vertices:
        raise ValueError(f"{name}: the expected vertex-count difference for #nester({n}) is absent")
    if not compact and (vertices, edges) != (entry["vertices"], entry["edges"]):
        raise ValueError(f"{name}: manifest size mismatch")

    verdict = ""
    if n <= 5:
        even, odd = winners(pg2adot, generated)
        if (even, odd) != winners(pg2adot, bundled):
            raise ValueError(f"{name}: Zielonka winning regions differ")
        verdict = f", winners even/odd {len(even)}/{len(odd)}"
    print(f"{name}: {vertices} vertices, {edges} edges, exact .gm and .bz2{verdict}\n"
          f"  MLSolver #nester({n}): {macro_vertices} vertices, {macro_edges} edges", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mlsolver", type=Path, help="MLSolver 1.2 build's bin/mlsolver")
    parser.add_argument("pg2adot", type=Path, help="this repository's pg2adot executable")
    args = parser.parse_args()
    mlsolver = args.mlsolver.resolve()
    pg2adot = args.pg2adot.resolve()

    manifest = json.loads((FIXTURES / "plain-manifest.json").read_text())
    if sorted(entry["n"] for entry in manifest["games"]) != list(range(1, 8)):
        raise ValueError("Expected the seven plain games in the Nester manifest")
    for entry in manifest["games"]:
        n = entry["n"]
        for compact in ([False, True] if n <= 4 else [False]):
            check_case(mlsolver, pg2adot, entry, compact)


if __name__ == "__main__":
    main()
