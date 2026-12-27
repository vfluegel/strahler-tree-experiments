#!/usr/bin/env python3
"""Exercise the audit CLI offline. Use OINK_VERIFY when available."""
from collections import Counter
import gzip
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paper_bench import check, encode, plan, sha

TRUE = shutil.which("true")
VERIFY = os.getenv("OINK_VERIFY", str(Path(__file__).resolve()))


def run(work, pg, proof, spec, knor=False, verify=VERIFY):
    request = dict(pg=str(pg), output=str(proof), exec=spec, knor=knor)
    (work / "audit.json").write_bytes(encode(request))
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
    knor.write_text('  parity 2;\n0 0 0 0,0;\n1 1 1 1 "initial";\n')
    result = run(work, knor, proof, dict(spec, pg_sha256=sha(knor)), knor=True)
    assert result.returncode == 0 and json.loads(result.stdout)["start_winner"] == 1
    dense = b"paritysol 2;\r\n\n0 0 0;\n1 1 1;"
    compare(work, pg, spec, dense, True)
    assert (work / "verify.sol").read_bytes() == dense
    compare(work, pg, spec, b"paritysol 2;\n0 0 0;\n1 1 1,0;\n", False)
    assert (work / "verify.sol").read_bytes() == dense
    for n, v, p in [(2**64 + 2, 0, 0), (2, 2**64, 0), (2, 0, 2**32), (2, 0, "x")]:
        proof.write_bytes(gzip.compress(f"paritysol {n};\n{v} {p} 0;\n1 1 1;\n".encode()))
        result = run(work, pg, proof, spec)
        assert result.returncode == 2 and not result.stdout
    for moves, error in [("1", b"not a successor"), ("2", b"out of range"),
                         ("0, 1", b"not a successor"), ("0,2", b"out of range"),
                         ("-1", b"invalid strategy target")]:
        proof.write_bytes(gzip.compress(f"paritysol 2;\n0 0 {moves};\n1 1 1;\n".encode()))
        result = run(work, pg, proof, spec)
        assert result.returncode == 2 and error in result.stderr and not result.stdout
    assert run(work, pg, proof, dict(spec, pg_sha256="wrong")).returncode == 2

    # Both moves are legal and stay in the claimed Even region. Odd wins the cycle.
    pg = work / "cycle.pg"
    pg.write_text("parity 1;\n0 0 0 1;\n1 1 0 0;\n")
    proof.write_bytes(gzip.compress(b"paritysol 2;\n0 0 1;\n1 0 0;\n"))
    result = run(work, pg, proof, dict(spec, pg_sha256=sha(pg)))
    assert result.returncode == 255 and json.loads(result.stdout)["even"] == 2, result.stderr


counts = Counter()


def compare(work, pg, spec, doc, accept, knor=False, verify=TRUE):
    proof = work / "proof"
    proof.write_bytes(doc if isinstance(doc, bytes) else encode(doc))
    try:
        summary = check.audit(pg, proof, spec, work / "oracle", knor)
    except check.MissingEvidence:
        code = 3
    except (ValueError, KeyError, TypeError, AttributeError):
        code = 2
    else:
        code = 0
        passes = json.loads((work / "oracle/passes.json").read_bytes())
    # Most cases compare certificate verdicts independently of the strategy verifier.
    result = run(work, pg, proof, spec, knor, verify)
    assert (accept is None or (code == 0) == accept) and result.returncode == code, (
        pg.read_text(), spec.get("algorithm", spec["solver"]), doc, code, result.returncode, result.stderr)
    counts[spec["solver"], code] += 1
    if not code:
        assert json.loads(result.stdout) == json.loads(encode(summary))
        assert json.loads((work / "passes.json").read_bytes()) == passes
        assert sha(work / "partition") == summary["winner_sha256"]
        return summary


def exact_certificates(work):
    pg = ROOT / "tests/games/split_winners.pg"
    ad = Path(sys.argv[1]).resolve().with_name("pg2adot")
    doc = json.loads(subprocess.check_output([ad, "--algorithm=exact", "--format=json",
                                              "--no-iter-shave", pg]))
    minimal = dict(solver="ad", algorithm="exact", pg_sha256=sha(pg))
    spec = dict(minimal, initial_shave=False, iter_shave=False, compress=False, player="both",
                k=None, t=None, host_mode="none", policy="", backend_request="")
    for request in (spec, minimal):
        summary = compare(work, pg, request, doc, True, verify=VERIFY)
        assert summary["complete"]
    for bad in [dict(compress=True), dict(player="even"),
                dict(k=1, t=0), dict(k=0, t=0), dict(t=0), dict(host_mode="search"),
                dict(policy="ratio"), dict(leaf_cap=10), dict(pad_levels=1),
                dict(backend_request="dirty"), dict(iter_shave=True), dict(initial_shave=True),
                dict(prefix_floors=True), dict(repeat_fixed=True), dict(scc=True)]:
        compare(work, pg, dict(spec, **bad), doc, False)

    even, odd = doc["trees"]
    for bad in [dict(shaves={}), dict(regions=doc["regions"] + [[]]), dict(trees=[even, odd, None]),
                dict(regions=[[0]]),
                dict(trees=[dict(even, h=2.0), odd]), dict(trees=[even, dict(odd, h=True)]),
                dict(trees=[even, dict(odd, children={})]), dict(regions=[[0.0], [1]]),
                dict(game=dict(doc["game"], vertices=2.0)), dict(game=dict(doc["game"], edges=2.0)),
                dict(game=dict(doc["game"], priorities=[False, 1])),
                dict(complete=False, regions=[[0], []], trees=[even, None], unresolved=[1]),
                dict(complete=False, regions=[[], []], trees=[None, None], unresolved=[0, 1]),
                dict(complete=False), dict(unresolved=[1]), dict(shaves=[{}]),
                dict(initial_won=[[0], []]), dict(parameters=[dict(H=2, K=1, t=0), {}]),
                dict(parameters=[{}, dict(H=1)]), dict(budget_exhausted=True),
                dict(round_pairs=[[1, 0]]), dict(round_pairs=[])]:
        compare(work, pg, spec, dict(doc, **bad), False)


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

    proof = work / "exact.json"
    ad = Path(sys.argv[1]).resolve().with_name("pg2adot")
    proof.write_bytes(subprocess.check_output([ad, "--algorithm=exact", "--format=json", pg]))
    exact = dict(solver="ad", algorithm="exact", iter_shave=False, pg_sha256=sha(pg))
    result = run(work, pg, proof, exact)
    assert result.returncode == 0 and json.loads(result.stdout)["even"] == 10, result.stderr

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
        for k, t, fits in [(1, 1, False), (2, 0, False), (2, 1, True), (3, 2, True)]:
            compare(work, pg, dict(spec, k=k, t=t), doc, fits)
        # At height 3 with ten vertices, both K and t are capped at 3.
        for k, t, valid in [(3, 3, True), (4, 3, False), (3, 4, False)]:
            doc["parameters"][0] = dict(H=3, K=k, t=t)
            compare(work, pg, spec, doc, valid)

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


def solve(work, pg, arm):
    build = Path(sys.argv[1]).resolve().parent
    paths = dict(pm=str(build/"pg2pmdot"), ad=str(build/"pg2adot"))
    if arm in ("exact", "succinct"):
        solver = "ad" if arm == "exact" else "pm"
        spec = dict(solver=solver, algorithm=arm, iter_shave=False, k=None, t=None)
        argv = [paths[solver], "--algorithm="+arm, "--format=json", "--stats",
                "--priority-mode=compact", "--initial-shave=none", "--no-iter-shave", pg]
    else:
        spec = plan.command(paths, arm, pg, work, "rq2")
        argv = [arg for arg in spec["argv"] if not arg.startswith("--max-host-leaves=")]
    proc = subprocess.run(argv, check=True, capture_output=True, text=True)
    v, answer = re.search(r"start: vertex=(\d+) winner=(\w+)", proc.stderr).groups()
    spec.update(pg_sha256=sha(pg), native_start=dict(id=int(v), winner=answer))
    return spec, json.loads(proc.stdout)


def host_boundaries(work):
    pg = work / "chain.pg"
    pg.write_text("parity 1;\n0 0 0 0;\n1 1 0 0;\n")
    for arm in ("A.1.1", "A.2.0"):
        spec, doc = solve(work, pg, arm)
        compare(work, pg, spec, doc, True)

    for arm in ("A.2.1", "Y.2.1"):
        spec, doc = solve(work, pg, arm)
        assert doc["parameters"] == [dict(H=2, K=2, t=1), dict(H=1, K=1, t=1)]
        assert not doc["shaves"] and "round_pairs" not in doc
        compare(work, pg, spec, doc, True)

    for arm, empty_valid in [("P.1.1", True), ("P.2.0", False)]:
        spec, doc = solve(work, pg, arm)
        row = doc["rounds"][0]
        edges = row["trees"][0]["tree"]["children"]
        assert row["unresolved"] == [1] and [e["label"] for e in edges] == ["0"]
        compare(work, pg, spec, doc, True)
        edges[0]["label"] = ""
        compare(work, pg, spec, doc, empty_valid)
        edges[0]["label"] = "0"
        # The empty label cannot give vertex 1 a second rank on a chain.
        edges.append(dict(label="", node=dict(priority=None, vertices=[1], children=[])))
        row.update(complete=True, unresolved=[])
        compare(work, pg, spec, doc, False)

    # U(2,1,2) has exactly the labels 00, 0, 01 in that order.
    spec, doc = solve(work, pg, "P.2.1")
    edges = doc["rounds"][0]["trees"][0]["tree"]["children"]
    assert [e["label"] for e in edges] == ["00", "0"]
    for label, valid in [("0", True), ("01", True), ("1", False), ("011", False)]:
        edges[1]["label"] = label
        compare(work, pg, spec, doc, valid)


def sparse_ids(work):
    pg = work / "sparse.pg"
    high = 2**64-1
    pg.write_text(f"start 1; {high} 1 1 {high}; 1 0 0 1;\n")
    for arm in ("Z", "A0", "Y0", "exact", "P0", "succinct"):
        spec, doc = solve(work, pg, arm)
        summary = compare(work, pg, spec, doc, True, verify=VERIFY)
        assert summary["start_winner"] == 0
        assert (work / "partition").read_bytes() == check.RECORD.pack(1, 0) + check.RECORD.pack(high, 1)
        assert (work / "verify.pg").read_text() == "parity 1;\n0 0 0 0;\n1 1 1 1;\n"
        assert (work / "verify.sol").read_text() == "paritysol 2;\n0 0 0;\n1 1 1;\n"

        # Index 0 has original ID 1. Check each copy of the ID independently.
        spec.pop("native_start")
        if spec["solver"] == "ad":
            even, odd = doc["trees"]
            left, right = even["children"][0]["H"], odd["H"]
            doc["regions"][0][0] = 0
            compare(work, pg, spec, doc, False)
            doc["regions"][0][0] = 1
        else:
            left, right = [t["tree"]["children"][0]["node"]["vertices"]
                           for t in doc["rounds"][0]["trees"]]
        left[0] = 0
        compare(work, pg, spec, doc, False)
        left[0], right[0] = high, 1
        if spec["solver"] == "ad":
            doc["regions"] = [left, right]
        compare(work, pg, spec, doc, False)

    pg.write_text("parity 20;\n20 0 0 5,20;\n5 0 0 5;\n")
    spec, doc = solve(work, pg, "exact")
    compare(work, pg, spec, doc, True)
    compare(work, pg, spec, dict(doc, trees=doc["trees"][:1]), False)
    for ids in (doc["trees"][0]["H"], doc["regions"][0]):
        assert ids == [5, 20]
        ids.reverse()
        compare(work, pg, spec, doc, False)
        ids.reverse()

    spec = dict(solver="oink", pg_sha256=sha(pg))
    compare(work, pg, spec, b"paritysol 2;\n20 0 5,20;\n5 0 5;\n", True, verify=VERIFY)
    assert (work / "verify.pg").read_text() == "parity 1;\n0 0 0 0;\n1 0 0 0,1;\n"
    assert (work / "verify.sol").read_text() == "paritysol 2;\n1 0 0,1;\n0 0 0;\n"
    (work / "verify.sol").unlink()
    compare(work, pg, spec, b"paritysol 2;\n5 0 5;\n", False)
    assert not (work / "verify.sol").exists()
    for row in ("1 0 5", "20 0 5,1", "5 0 5"):
        compare(work, pg, spec, f"paritysol 2;\n{row};\n5 0 5;\n".encode(), False)
        assert not (work / "verify.sol").exists()


def readers(work):
    pg = work / "readers.pg"
    # Superseded edges, priorities and initial labels do not survive.
    pg.write_text('5 7 1 8,8 "initial"; 20 1 1 20 "initial"; 5 0 0 5;')
    spec, doc = solve(work, pg, "exact")
    assert compare(work, pg, spec, doc, True, knor=True)["start_winner"] == 1

    proof = b"paritysol 1;\n5 0 5;\n"
    for text, valid in [('5 0 0 5"initial";', True), ('005 00 00 005;', True),
                        ('5 0 0 5 "café";', False), ('5 0 0 5 "a\\"b";', False),
                        ('parity 5; 5 0 0 8; 5 0 0 5;', False), ('5 0 0 5; 5 0 0 5,8;', False)]:
        pg.write_text(text)
        compare(work, pg, dict(solver="oink", pg_sha256=sha(pg)), proof, valid, knor=True)

    pg.write_text("5 0 0 5;")
    spec = dict(solver="oink", pg_sha256=sha(pg))
    for valid in (b"\nparitysol 1;\n\n5 0 5;\n\n", b"paritysol 01;\n05 00 05;\n"):
        compare(work, pg, spec, valid, True, verify=VERIFY)
    for bad in (b"paritysol1;\n5 0 5;\n", b"paritysol 1;\n5 02;\n", "paritysol 1;\n5 ٠ 5;\n".encode()):
        compare(work, pg, spec, bad, False)


def native_starts(work):
    pg = work / "loops.pg"
    for directive, start, knor in [("", 0, False), ("start 1;\n", 1, False), ("", 0, True)]:
        pg.write_text(f'parity 1;\n{directive}0 0 0 0;\n1 1 1 1 "initial";\n')
        spec, doc = solve(work, pg, "P0")
        assert spec["native_start"]["id"] == start
        compare(work, pg, spec, doc, True, knor)
        # A correct winner at the other loop is still the wrong native answer.
        wrong = dict(id=1-start, winner="even" if start else "odd")
        compare(work, pg, dict(spec, native_start=wrong), doc, False, knor)

    for text, knor in [("parity 1;\nstart 3;\n0 0 0 0;\n1 1 1 1;\n", False),
                       ("5 0 0 5;\n", False), ("0 0 0 0;\n", True)]:
        pg.write_text(text)
        spec, doc = solve(work, pg, "P0")
        summary = compare(work, pg, spec, doc, True, knor, verify=VERIFY)
        assert summary["start_winner"] is None
        if not knor:
            assert spec["native_start"]["winner"] == "unresolved"
            for bad in (dict(spec["native_start"], winner="even"), dict(id=9, winner="unresolved")):
                compare(work, pg, dict(spec, native_start=bad), doc, False)

    pg.write_text('0 0 0 0 "initial";\n1 1 1 1 "initial";\n')
    spec, doc = solve(work, pg, "P0")
    compare(work, pg, spec, doc, False, knor=True)


def lexicographic_shave(work):
    pg = ROOT / "tests/games/strahler_two.pg"
    spec, doc = solve(work, pg, "A.lexicographic.on")
    assert len(doc["shaves"]) == 1
    assert doc["round_pairs"] == [[1, 0], [1, 0]]
    compare(work, pg, spec, doc, True)


def exports(work):
    pg, proof = work / "export.pg", work / "certificate"

    def verify(text, arm="P0", knor=False):
        pg.write_text(text)
        spec, doc = solve(work, pg, arm)
        proof.write_bytes(encode(doc))
        result = run(work, pg, proof, spec, knor)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    canonical = "parity 1;\n0 6 0 0;\n1 3 1 1;\n"
    assert verify("start 5; 5 0 0 5;")["start_winner"] == 0
    assert verify("0 0 0 0; 20 1 1 20;")["start_winner"] == 0
    for text, winner in [("  " + canonical, 0), (canonical.replace("0 6 0 0;", "0 6 0 0,0;"), 0),
                         ("parity 2;\nstart 1;\n1 3 1 1;\n0 6 0 0;\n", 1)]:
        summary = verify(text)
        assert summary["complete"] and summary["start_winner"] == winner
        assert (work / "verify.pg").read_text() == canonical

    partial = verify("parity 2;\n0 0 0 0;\n1 1 0 2;\n2 2 1 1;\n", "P.1.0")
    assert not partial["complete"] and partial["even"] == 1 and partial["unresolved"] == 2
    assert (work / "verify.pg").read_text() == "parity 2;\n0 0 0 0;\n1 1 0 1;\n2 2 1 2;\n"
    assert (work / "partition").read_bytes()[8::9] == bytes([0, 2, 2])

    # Even must avoid both odd self-loops and follow the attractor into 0.
    summary = verify("parity 2;\n0 0 0 0;\n1 1 0 1,0;\n2 1 0 2,1;\n")
    first = json.loads((work / "passes.json").read_bytes())[0]
    assert summary["even"] == 3 and first["finite"] == 1 and first["attracted"] == 2
    assert (work / "verify.sol").read_text() == "paritysol 3;\n0 0 0;\n1 0 0;\n2 0 1;\n"

    for arm in ("P0", "Z"):
        knor = verify('parity 1;\n0 0 0 0;\n1 1 1 1 "initial";\n', arm, knor=True)
        assert knor["start_winner"] == 1


def random_games(work):
    rng = random.Random(20261219)
    pg = work/"random.pg"
    for case in range(28):
        n = rng.randrange(2, 15)
        ids = range(n) if case < 24 else range(3*n, n, -2)
        lines = [f"parity {max(ids)};", f"start {rng.choice(ids)};"]
        for v in ids:
            moves = rng.sample(ids, rng.randint(1, min(n, 4)))
            lines.append(f"{v} {rng.randrange(8)} {rng.randrange(2)} {','.join(map(str, moves))};")
        pg.write_text("\n".join(lines)+"\n")
        # Same priorities and edge count, opposite owners. This tests trap,
        # attraction and progress semantics independently of metadata checks.
        changed = work / "changed.pg"
        changed.write_text(re.sub(r"^(\d+ \d+ )([01]) ", lambda m: m[1]+str(1-int(m[2]))+" ",
                                  pg.read_text(), flags=re.M))
        for arm in ("P0", "P.1.0", "P.2.2", "Z", "A0", "Y0", "A.1.0", "A.2.2"):
            spec, doc = solve(work, pg, arm)
            compare(work, pg, spec, doc, True)
            compare(work, changed, dict(spec, pg_sha256=sha(changed)), doc, None)
            if doc.get("shaves"):
                compare(work, pg, spec, dict(doc, round_pairs=[]), False)
                attracted = doc["shaves"][0]["attracted"]
                old, attracted[0] = attracted[0], [n]
                compare(work, pg, spec, doc, False)
                attracted[0] = old
            start = spec["native_start"]
            wrong = "even" if start["winner"] != "even" else "odd"
            compare(work, pg, dict(spec, native_start=dict(start, winner=wrong)), doc, False)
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
            work = Path(directory) / "résultats"
            (work / "oracle").mkdir(parents=True)
            exact_certificates(work)
            fixtures(work)
            host_boundaries(work)
            sparse_ids(work)
            readers(work)
            native_starts(work)
            lexicographic_shave(work)
            random_games(work)
            print(counts)
            solutions(work)
            exports(work)
