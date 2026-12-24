"""Decode native evidence even on timeout. A missing handoff marker alone proves nothing."""
from collections import Counter
import json
import re

from . import NS
from .plan import OLD_STRPM, SIMD


def dispatch(arm, log, n):
    if arm == OLD_STRPM:
        arm = "strpm-simd"
    evidence = dict(dispatch="unknown", handoff_n=None, handoff_m=None, pm_passes=None,
                    final_k=None, final_t=None, handoff=None)
    if arm not in SIMD:
        return dict(evidence, dispatch="native other")
    residual = None
    if arm == "strpm-simd":
        progress = re.search(r"Trial [01] k = \d+, t = \d+ solved [1-9]", log)
        handed = re.search(r"(\d+) vertices unsolved; falling back to tangle learning\.", log)
        if handed:
            residual = int(handed[1])
        solved = re.search(r"\bSolved with k = (\d+), t = (\d+)\b", log)
    else:
        handed = "sspm-simd exhausted its bit budget, falling back to tangle learning." in log
        passes = re.findall(r"after (?:even|odd)\s+with k=(\d+),.*? (\d+) unsolved left", log)
        progress = any(int(left) < n for _,left in passes)
        if passes:
            evidence.update(final_k=int(passes[-1][0]), pm_passes=len(passes))
            residual = int(passes[-1][1])
        solved = re.search(r"\bsolved with \d+ lifts, \d+ lift attempts, max l (\d+)\.", log)
    if handed:
        label = "whole game" if residual == n and not (progress or solved) else f"residual {residual} of {n}"
        evidence.update(handoff=True, handoff_n=residual, dispatch=label if residual is not None else "unknown")
    elif solved:
        evidence.update(dispatch="PM-only", handoff=False, handoff_n=0, handoff_m=0,
                        final_k=int(solved[1]), final_t=int(solved[2]) if arm=="strpm-simd" else None)
    return evidence


def classify(observed, diagnostic, stage, solver=None, acceptance=None):
    code = observed.get("code")
    events = observed.get("events_delta") or {}
    oom = bool(events.get("oom_kill") or events.get("oom_group_kill"))
    hit = observed.get("killed") == "timeout" or (observed.get("overshoot_ns") or 0) > 0
    interrupted = observed.get("killed") == "interrupted"
    if interrupted:
        status = "interrupted"
    elif hit:
        status = "timeout"
    elif oom:
        status = "oom"
    elif code is None or observed.get("errno"):
        status = "infrastructure_error"
    elif code < 0:
        status = "crash"
    elif code and events.get("oom"):
        status = "resource_refused" if solver in ("pm","ad") else "allocation_failed"
    elif stage == "conversion":
        # parseHoa, isParityGFG and knor.cpp. Process exits truncate 300 and -1.
        if code in (1,2,3) or not code and acceptance == "":
            status = "malformed_ehoa"
        elif 100 <= code <= 103 or not code and acceptance and acceptance.split()[0] != "parity":
            status = "unsupported_acceptance"
        elif code in (200,201,202,300 % 256,255):
            status = "semantic_rejected"
        else:
            status = "conversion_error" if code else "complete"
    elif not code:
        status = "complete"
    elif stage == "checker":
        # pg2cert-check rejects with 2. Oink verify returns -1 on rejection.
        status = {2:"independent_check_failed", 3:"unsupported", 127:"infrastructure_error",
                  255:"independent_check_failed"}.get(code, "crash")
    elif solver == "oink" and code == 255 and "verification error:" in diagnostic:
        status = "native_rejected"
    elif solver == "oink":
        status = "invalid_input" if code == 255 and "parsing error:" in diagnostic else "crash"
    elif re.search("failed to allocate|cannot allocate memory", diagnostic, re.I) or code == 4 and re.search(
            r"--max-host-leaves|host tree is too large|more than (?:the limit|\d+ leaves)|"
            r"within the leaf limit|budget_exhausted=yes", diagnostic):
        status = "resource_refused"
    else:
        status = {2:"infrastructure_error", 3:"invalid_input", 5:"infrastructure_error"}.get(code, "crash")
    return dict(status=status, reason=status, failed_phase=stage if status != "complete" else None,
                exit_code=code if code is not None and code >= 0 else None,
                signal=-code if code is not None and code < 0 else None, errno=observed.get("errno"),
                deadline_hit=hit, oom_kill=oom, interrupted=interrupted, output_complete=False)


def native(row, work, stdout, err, log=""):
    oink = row["exec"]["solver"] == "oink"
    result, term, g = row["result"], row["termination"], row["input"]
    result.update(dispatch(row["arm"], log+"\n"+err, g["n"]))
    result["partial_stream"] = term["status"] != "complete"
    result["timing_parts_ns"] = {name: round(float(value)*NS) for name, value in
        re.findall(r"(parsing|solving|verification|preprocessing) took (\d+(?:\.\d+)?) sec", log)}
    result["backend_counts"] = dict(Counter(re.findall(r"(?:PM strahler backend |AD reach )([\w-]+)", err))) or None
    for field in ("attempts", "lifts", "attractors"):
        counts = re.findall(r"\b"+field+r"=(\d+)", err)
        result[field] = sum(map(int, counts)) if counts else None
    if term["status"] != "complete":
        return
    if oink:
        ok = ("List of solvers:" not in log and "solution verified (" in log and
              f'{g["n"]} nodes and {g["m"]} edges' in log)
        proof, complete = work/"solution.part", True
    else:
        ok = re.search(r"^start: vertex=(\d+) winner=(odd|even|unresolved)$", err, re.M)
        if ok:
            result["native_start"] = dict(id=int(ok[1]), winner=ok[2])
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


def read_json(path, default=None):
    return json.loads(path.read_bytes()) if path.exists() else default
