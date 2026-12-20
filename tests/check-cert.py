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


def run(work, pg, proof, spec):
    request = dict(pg=str(pg), output=str(proof), exec=spec, knor=False)
    (work / "audit.json").write_bytes(encode(request))
    verify = os.getenv("OINK_VERIFY", str(Path(__file__).resolve()))
    return subprocess.run([Path(sys.argv[1]).resolve(), "audit.json", verify],
                          cwd=work, capture_output=True)


def solutions(work):
    pg = ROOT / "tests/games/split_winners.pg"
    spec = dict(solver="oink", pg_sha256=sha(pg))
    proof = work / "solution.gz"
    proof.write_bytes(gzip.compress(b"paritysol 2;\n0 0 0;\n1 1 1;\n"))
    expected = check.audit(pg, proof, spec, work)
    result = run(work, pg, proof, spec)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected
    assert sha(work / "partition") == expected["winner_sha256"]
    proof.write_bytes(gzip.compress(b"paritysol 2;\n0 0 1;\n1 1 1;\n"))
    assert run(work, pg, proof, spec).returncode == 255
    assert run(work, pg, proof, dict(spec, pg_sha256="wrong")).returncode == 2



counts = Counter()


def compare(work, pg, spec, doc, accept):
    proof = work / "proof"
    proof.write_bytes(encode(doc))
    try:
        summary = check.audit(pg, proof, spec, work)
    except check.MissingEvidence:
        code = 3
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        code = 2
    else:
        code = 0
        passes = json.loads((work / "passes.json").read_bytes())
    result = run(work, pg, proof, spec)
    assert (code == 0) == accept and result.returncode == code, (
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
        for arm in ("P0", "P.1.0", "P.2.2"):
            spec = plan.command(paths, arm, pg, work, "rq2")
            proc = subprocess.run(spec["argv"], check=True, capture_output=True, text=True)
            v, answer = re.search(r"start: vertex=(\d+) winner=(\w+)", proc.stderr).groups()
            spec.update(pg_sha256=sha(pg), native_start=dict(id=int(v), winner=answer))
            doc = json.loads(proc.stdout)
            compare(work, pg, spec, doc, True)
            wrong = "even" if answer != "even" else "odd"
            compare(work, pg, dict(spec, native_start=dict(id=int(v), winner=wrong)), doc, False)
            row = doc["rounds"][-1]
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
            solutions(work)
            fixtures(work)
            random_games(work)
            print(counts)
