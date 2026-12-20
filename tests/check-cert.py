#!/usr/bin/env python3
"""Exercise the audit CLI offline. Use OINK_VERIFY when available."""
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paper_bench import check, encode, sha


def run(work, pg, proof, spec):
    request = dict(pg=str(pg), output=str(proof), exec=spec, knor=False)
    (work / "audit.json").write_bytes(encode(request))
    return subprocess.run([Path(sys.argv[1]).resolve(), "audit.json", os.getenv("OINK_VERIFY", str(Path(__file__).resolve()))],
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


if __name__ == "__main__":
    if len(sys.argv) == 3:
        # Stand in for the external executable on builders without Oink.
        try:
            check.solution(Path(sys.argv[2]), check.read_pg(Path(sys.argv[1]))[0])
        except ValueError:
            sys.exit(255)
    else:
        with tempfile.TemporaryDirectory() as directory:
            solutions(Path(directory))
