"""Decode native evidence even on timeout. A missing handoff marker alone proves nothing."""
from collections import Counter
import json
import re

from . import NS
from .plan import SIMD


def dispatch(arm, log, n):
    evidence = dict(dispatch="native other", handoff_n=None, handoff_m=None, pm_passes=None,
                    final_k=None, final_t=None, handoff=None)
    if arm not in SIMD:
        return evidence
    pairs = re.findall(r"\bk\s*=\s*(\d+)\s*,\s*t\s*=\s*(\d+)", log, re.I)
    succinct = re.findall(r"after (?:even|odd)\s+with k=(\d+),.*? (\d+) unsolved left", log)
    handed = re.search(r"falling back to (?:tangle learning|TL)|hand(?:ing|ed)? (?:off )?.*?\bTL\b|\bTL handoff\b",
                       log, re.I)
    solved = re.search(r"solved with k\s*=\s*\d+,\s*t\s*=\s*\d+", log, re.I)
    if pairs:
        evidence.update(final_k=int(pairs[-1][0]), final_t=int(pairs[-1][1]))
    if arm == "sspm-simd":
        solved = succinct and succinct[-1][1] == "0"
        if succinct:
            evidence.update(final_k=int(succinct[-1][0]), pm_passes=len(succinct))
    if handed:
        size = re.findall(r"(\d+) vertices unsolved|residual(?: size)?[ :=]+(\d+)", log, re.I)
        residual = int("".join(size[-1])) if size else int(succinct[-1][1]) if succinct else None
        edges = re.search(r"residual.*?\b(\d+) edges", log, re.I)
        evidence.update(handoff=True, handoff_n=residual, handoff_m=int(edges[1]) if edges else None,
                        dispatch="whole-game TL" if residual == n else "residual TL" if residual else "unknown")
    elif solved:
        evidence.update(dispatch="PM-only", handoff=False, handoff_n=0, handoff_m=0)
    else:
        evidence.update(dispatch="unknown")
    return evidence


def classify(observed, err, stage):
    code = observed.get("code")
    oom = bool(observed.get("events_delta", {}).get("oom_kill"))
    hit = observed.get("killed") == "timeout" or observed.get("overshoot_ns", 0) > 0
    interrupted = observed.get("killed") == "interrupted"
    if interrupted:
        status = "interrupted"
    elif hit:
        status = "timeout"
    elif oom:
        status = "oom"
    elif code is None or observed.get("errno") or re.search("no space left|disk quota|file too large", err, re.I):
        status = "infrastructure_error"
    elif not code:
        status = "complete"
    elif re.search("failed to allocate|bad_alloc|out of memory|cannot allocate", err, re.I):
        status = "allocation_failed"
    elif stage == "conversion":
        status = "conversion_error"
    elif stage == "checker" and "invalid certificate:" in err:
        status = "independent_check_failed"
    elif re.search("verification (failed|error)|failed to verify", err, re.I):
        status = "native_check_failed"
    elif re.search("host .*exceed|leaf budget|host limit", err, re.I):
        status = "host_limit"
    elif "search exhausted" in err:
        status = "schedule_exhausted"
    elif "unsupported" in err:
        status = "unsupported"
    elif "pars" in err.lower():
        status = "invalid_input"
    else:
        status = "crash"
    return dict(status=status, reason=status, failed_phase=stage if status != "complete" else None,
                exit_code=code if code is not None and code >= 0 else None,
                signal=-code if code is not None and code < 0 else None, errno=observed.get("errno"),
                deadline_hit=hit, oom_kill=oom, interrupted=interrupted, output_complete=False)


def native(row, work, stdout, err):
    oink = row["exec"]["solver"] == "oink"
    log = stdout.read_text(errors="replace") if oink and stdout.exists() else ""
    result, term, g = row["result"], row["termination"], row["input"]
    result.update(dispatch(row["arm"], log+"\n"+err, g["n"]))
    result["partial_stream"] = term["status"] != "complete"
    if not oink:
        stats = []
        for line in err.splitlines():
            if line.startswith(("even:", "odd:", "iter-shave:", "lifting", "scc-rank:", "AD reach ", "PM ")):
                fields = {k:int(v) for k,v in re.findall(r"\b(\w+)=(\d+)\b(?!\.)",line)}
                if {"depth", "k", "t"} <= fields.keys():
                    fields["packed_range"] = (0 < fields["depth"] < 32767 and
                                              2 <= fields["k"] <= min(9,fields["depth"]+1) and fields["t"] <= 7)
                stats.append(dict(line=line, fields=fields))
        (work/"native-stats.json").write_text(json.dumps(stats))
        result["native_stats_ref"] = "native-stats.json"
    result["timing_parts_ns"] = {name: round(float(value)*NS) for name, value in
        re.findall(r"(parsing|solving|verification|preprocessing) took (\d+(?:\.\d+)?) sec", log)}
    result["backend_counts"] = dict(Counter(re.findall(r"(?:PM strahler backend |AD reach )([\w-]+)", err))) or None
    for field in ("attempts", "lifts"):
        counts = re.findall(r"\b"+field+r"=(\d+)", err)
        result[field] = sum(map(int, counts)) if counts else None
    if term["status"] != "complete":
        return
    if oink:
        ok = "solution verified (" in log and f'{g["n"]} nodes and {g["m"]} edges' in log
        proof = work/"solution.part"
        complete = True
    else:
        ok = bool(re.search(r"start: vertex=\d+ winner=(?:odd|even|unresolved)", err))
        proof = stdout
        states = re.findall(r"\bresult=(partial|complete)\b", err)
        complete = bool(states and states[-1] == "complete")
    if not ok:
        term.update(status="native_check_failed", reason="missing verification or graph mismatch")
    elif not proof.is_file() or not proof.stat().st_size:
        term.update(status="invalid_output", reason="missing export")
    else:
        row["checks"]["native"] = "passed"
        term.update(output_complete=True, status="complete" if complete else "partial")
        result["complete"] = complete


def conversion(game, term):
    name = game.get("acceptance")
    if name == "":
        term.update(status="malformed_ehoa", reason="invalid HOA header")
    elif name and name.split()[0] != "parity":
        term.update(status="unsupported_acceptance", reason=name)


def read_json(path, default=None):
    return json.loads(path.read_bytes()) if path.exists() else default
