#!/usr/bin/env python3
"""Exercise the audit CLI offline. Use OINK_VERIFY when available."""
from collections import Counter
import gzip
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paper_bench import check, encode, plan, sha


def run(work, pg, proof, spec, knor=False):
    request = dict(pg=str(pg), output=str(proof), exec=spec, knor=knor)
    (work / "audit.json").write_bytes(encode(request))
    verify = os.getenv("OINK_VERIFY", str(Path(__file__).resolve()))
    return subprocess.run([Path(sys.argv[1]).resolve(), "audit.json", verify],
                          cwd=work, capture_output=True)


def solutions(work):
    pg = ROOT / "tests/games/split_winners.pg"
    spec = dict(solver="oink", pg_sha256=sha(pg))
    proof = work / "solution.gz"
    proof.write_bytes(gzip.compress(b"paritysol 2;\n0 0 0;\n1 1 1;\n"))
    expected = check.audit(pg, proof, spec, work / "oracle")
    result = run(work, pg, proof, spec)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected
    assert sha(work / "partition") == expected["winner_sha256"]
    knor = work / "initial.pg"
    knor.write_text(pg.read_text().replace('"odd"', '"initial"'))
    result = run(work, knor, proof, dict(spec, pg_sha256=sha(knor)), knor=True)
    assert result.returncode == 0 and json.loads(result.stdout)["start_winner"] == 1
    proof.write_bytes(gzip.compress(b"paritysol 2;\n0 0 1;\n1 1 1;\n"))
    assert run(work, pg, proof, spec).returncode == 255
    assert run(work, pg, proof, dict(spec, pg_sha256="wrong")).returncode == 2


counts = Counter()


def compare(work, pg, spec, doc, accept):
    proof = work / "proof"
    proof.write_bytes(doc if isinstance(doc, bytes) else encode(doc))
    try:
        summary = check.audit(pg, proof, spec, work / "oracle")
    except check.MissingEvidence:
        code = 3
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        code = 2
    else:
        code = 0
        passes = json.loads((work / "oracle/passes.json").read_bytes())
    result = run(work, pg, proof, spec)
    assert (accept is None or (code == 0) == accept) and result.returncode == code, (
        pg.read_text(), spec["algorithm"], doc, code, result.returncode, result.stderr)
    counts[spec["solver"], code] += 1
    if not code:
        assert json.loads(result.stdout) == json.loads(encode(summary))
        assert json.loads((work / "passes.json").read_bytes()) == passes
        assert sha(work / "partition") == summary["winner_sha256"]


def fixtures(work):
    pg = ROOT / "tests/games/otj22-fig1.gm"
    gold = ROOT / "tests/golden"
    doc = json.loads((gold / "json_pg2pmdot.json").read_bytes())
    # This fixture uses original priorities. The paper requests compact labels.
    for row in doc["rounds"]:
        for tree in row["trees"]:
            node = tree["tree"]
            while node and node["children"]:
                node["priority"] -= 2
                node = node["children"][0]["node"]
    spec = dict(solver="pm", algorithm="strahler", iter_shave=True,
                k=None, t=None, pg_sha256=sha(pg))
    compare(work, pg, spec, doc, True)
    tree = doc["rounds"][0]["trees"][0]
    for obj, key, bad in [(tree, "attracted", []), (tree["tree"], "priority", 1),
                          (tree["tree"]["children"][0], "label", "1"),
                          (tree["parameters"], "bits", 2), (doc["rounds"][1], "round", 1)]:
        old, obj[key] = obj[key], bad
        compare(work, pg, spec, doc, False)
        obj[key] = old

    for suffix in ("zielonka", "zielonka_sym"):
        doc = json.loads((gold / f"json_pg2adot_{suffix}.json").read_bytes())
        spec.update(solver="ad", algorithm=doc["algorithm"], iter_shave=False)
        # Only Zielonka is unbounded in the paper. Its symmetric fixture
        # also exercises the missing-host rejection.
        compare(work, pg, spec, doc, suffix == "zielonka")
        tree = doc["trees"][0]
        if suffix == "zielonka":
            for obj, key, bad in [(tree["children"][0], "S", []), (tree, "H", [0]),
                                  (tree, "h", 2), (tree, "children", tree["children"][::-1]),
                                  (doc, "regions", [[], []])]:
                old, obj[key] = obj[key], bad
                compare(work, pg, spec, doc, False)
                obj[key] = old
        # Reuse the occupied tree for both successful and failed embeddings.
        doc["algorithm"] = spec["algorithm"] = "lifting"
        for k, t in [(1, 1), (2, 0), (2, 1), (3, 2)]:
            compare(work, pg, dict(spec, k=k, t=t), doc, check.embeds(tree, (k, t, 3)))

    pg = ROOT / "tests/games/even_loop.pg"
    spec = dict(solver="ad", algorithm="lifting", iter_shave=False, k=2, t=7, pg_sha256=sha(pg))
    doc = dict(schema="strahler-decomp/1", algorithm="lifting", initial_won=[[], []],
               game=dict(vertices=1, edges=1, priorities=[0]), complete=True, regions=[[0], []],
               unresolved=[], trees=[dict(h=0, H=[0], T=[], S=[], children=[]), None],
               shaves=[], parameters=[dict(H=1, K=1, t=0)]*2)
    compare(work, pg, spec, doc, True)
    compare(work, pg, spec, encode(doc)[:-1], False)
    compare(work, pg, spec, b'{"complete":true,' + encode(doc)[1:], False)
    doc["parameters"][0]["K"] = 2
    compare(work, pg, spec, doc, False)


def random_games(work):
    rng = random.Random(20261219)
    build = Path(sys.argv[1]).resolve().parent
    paths = dict(pm=str(build/"pg2pmdot"), ad=str(build/"pg2adot"))
    pg = work/"random.pg"
    for _ in range(24):
        n = rng.randrange(2, 15)
        lines = [f"parity {n-1};", f"start {rng.randrange(n)};"]
        for v in range(n):
            moves = rng.sample(range(n), rng.randint(1, min(n, 4)))
            lines.append(f"{v} {rng.randrange(8)} {rng.randrange(2)} {','.join(map(str, moves))};")
        pg.write_text("\n".join(lines)+"\n")
        # Same priorities and edge count, opposite owners. This tests trap,
        # attraction and progress semantics independently of metadata checks.
        changed = work / "changed.pg"
        changed.write_text(re.sub(r"^(\d+ \d+ )([01]) ", lambda m: m[1]+str(1-int(m[2]))+" ",
                                  pg.read_text(), flags=re.M))
        for arm in ("P0", "P.1.0", "P.2.2", "Z", "A0", "Y0", "A.1.0", "A.2.2"):
            spec = plan.command(paths, arm, pg, work, "rq2")
            argv = [arg for arg in spec["argv"] if not arg.startswith("--max-host-leaves=")]
            proc = subprocess.run(argv, check=True, capture_output=True, text=True)
            v, answer = re.search(r"start: vertex=(\d+) winner=(\w+)", proc.stderr).groups()
            spec.update(pg_sha256=sha(pg), native_start=dict(id=int(v), winner=answer))
            doc = json.loads(proc.stdout)
            compare(work, pg, spec, doc, True)
            compare(work, changed, dict(spec, pg_sha256=sha(changed)), doc, None)
            if doc.get("shaves"):
                compare(work, pg, spec, dict(doc, round_pairs=[]), False)
                attracted = doc["shaves"][0]["attracted"]
                old, attracted[0] = attracted[0], [n]
                compare(work, pg, spec, doc, False)
                attracted[0] = old
            wrong = "even" if answer != "even" else "odd"
            compare(work, pg, dict(spec, native_start=dict(id=int(v), winner=wrong)), doc, False)
            row = doc["rounds"][-1] if spec["solver"] == "pm" else doc
            row["complete"] = not row["complete"]
            compare(work, pg, spec, doc, False)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        # Stand in for the external executable on builders without Oink.
        try:
            check.solution(Path(sys.argv[2]), check.read_pg(Path(sys.argv[1]))[0])
        except ValueError:
            sys.exit(255)
    else:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "oracle").mkdir()
            solutions(work)
            fixtures(work)
            random_games(work)
            print(counts)
