"""Read-only joins over frozen inputs, attempts and original-ID partitions."""
from collections import Counter, defaultdict
from itertools import combinations, product
from math import ceil, log
from statistics import median

from . import NS, RECORD, digest, encode, publish, require, sha
from .outcome import dispatch, read_json
from .plan import BASELINES, ORDERS, RELEASE, SIMD, SIMD_ARMS
from .run import NON_TRIALS, intact, journal, outstanding

REPORT_VERSION = 2


def groups(rows, key):
    index = defaultdict(list)
    for row in rows:
        index[key(row)].append(row)
    return index


def difference(root, left, right):
    with (root/left["partition_ref"]).open("rb") as a, (root/right["partition_ref"]).open("rb") as b:
        while True:
            x, y = a.read(9*65536), b.read(9*65536)
            require(len(x) == len(y), "truncated partition")
            if not x:
                return None
            if x != y:
                for (u,p), (v,q) in zip(RECORD.iter_unpack(x), RECORD.iter_unpack(y)):
                    require(u == v, "partition ID mismatch")
                    if p != q and 2 not in (p,q):
                        return dict(vertex=u, left=p, right=q)


def joined(root, phase, captures=False):
    _, rows = journal(root, "runs", phase)
    checks = groups([r for r in rows if r["stage"]=="checker"], lambda r:r["parent_run_id"])
    solvers = [r for r in rows if r["stage"]=="solver"]
    verified = []
    for row in solvers:
        row["export_bytes"] = sum(a["raw_bytes"] for k,a in row["artifacts"].items() if k in ("solution.part","result.json.part"))
        audits = checks[row["run_id"]]
        check = next((r for r in audits if not r.get("replay") and r["termination"]["status"] not in NON_TRIALS), None)
        outcome = row["status"] = row["termination"]["status"]
        row["classification"] = "native_only" if outcome in ("partial","complete") else "unavailable"
        if not check:
            continue
        evidence = row["checks"]
        status = check["termination"]["status"]
        evidence.update(checker_run_ids=[r["run_id"] for r in audits], independent=status,
                        audit_ref=check["exec"]["cwd_ref"])
        row["check_cpu_ns"] = check["observed"].get("cpu_ns")
        if status not in ("complete","partial"):
            if status in ("independent_check_failed","invalid_output"):
                row.update(classification="quarantined", status=status)
            continue
        result = row["result"]
        result.update(check["result"])
        require(sha(root/result["partition_ref"]) == result["winner_sha256"], "changed partition")
        evidence["independent"] = "passed"
        if outcome != status or any(r["termination"]["status"]=="independent_check_failed" or
                r["result"].get("winner_sha256", result["winner_sha256"]) != result["winner_sha256"] for r in audits):
            row.update(classification="quarantined", status="disagreement")
            continue
        row["classification"] = "verified_"+status
        if status == "complete" and row["arm"] in SIMD_ARMS and result.get("handoff") is None:
            row.update(status="route_unknown", classification="route_unknown")
        answer = row["input"].get("original_answer")
        if answer and result["start_winner"] is not None:
            evidence["start_match"] = "agree" if result["start_winner"] == int(answer=="false") else "dispute"
        verified.append(row)
    for game in groups(verified, lambda r:r["input"]["pg_sha256"]).values():
        partitions = groups(game, lambda r:r["result"]["winner_sha256"])
        bad = None
        for a,b in combinations(partitions.values(), 2):
            diff = difference(root, a[0]["result"], b[0]["result"])
            if diff:
                bad = dict(diff, runs=[a[0]["run_id"],b[0]["run_id"]])
                break
        for row in game:
            peers = [r["run_id"] for r in game if r is not row]
            row["checks"].update(adjudication="uncontested", partition_match="disagreement" if bad else "consistent" if peers else "no_peer",
                                 peer_run_ids=peers)
            if bad:
                row.update(classification="quarantined", status="disagreement", first_difference=bad)
    for row in solvers:
        if row["classification"]=="quarantined":
            row["checks"]["adjudication"] = "quarantined"
    if captures:
        for work, row in outstanding(root, journal(root,"events",phase)[1], rows):
            if row.get("status")=="not_started":
                continue
            if row["stage"]=="solver" and row["arm"] in SIMD_ARMS and "termination" not in row:
                log = "\n".join(p.read_text(errors="replace") for p in (work/row["stdout"], work/"err") if p.exists())
                row["result"] = dispatch(row["arm"], log, row["input"]["n"])
            solvers.append(dict(row, classification="uncommitted"))
    return solvers


def handoffs(rows):
    counts = defaultdict(Counter)
    for r in rows:
        if r["arm"] not in SIMD_ARMS or r["stage"]!="solver":
            continue
        result, status = r["result"], r["classification"]
        handoff, route = result["handoff"], result["dispatch"]
        counts[r["input"]["set"],r["arm"]].update(
            attempts=1, uncommitted=int(status=="uncommitted"), handoffs=int(handoff is True), unknown=int(handoff is None),
            missing_size=int(handoff is True and result["handoff_n"] is None),
            whole_game_tl=int(route=="whole game"), residual_tl=int(route.startswith("residual ")),
            missing_final_budget=int(result["final_k"] is None or r["arm"] in RELEASE and result["final_t"] is None),
            verified_pm_only=int(route=="PM-only" and success(r)), route_unknown=int(status=="route_unknown"),
            unverified=int(not success(r)))
    return [dict(set=s,arm=a,**c) for (s,a),c in sorted(counts.items())]


def handoff_summary(root, phase):
    rows = joined(root,phase,captures=True)
    committed = [r for r in rows if r["classification"]!="uncommitted"]
    return committed, dict(handoffs=handoffs(rows), uncommitted=len(rows)-len(committed))


def quantile(values, q):
    return sorted(values)[ceil(len(values)*q)-1] if values else None


def first(r):
    return r["repetition"] == int(r["rq"]=="rq4") and not r["warmup"]


COMPLETE = ("verified_complete", "route_unknown")


def success(r):
    return r["classification"] in COMPLETE


def wall(r):
    return (r["observed"].get("wall_ns") or 0)/NS


def point(r):
    fields = ("series","arm","run_id","supersedes","classification","status","block_id","session_id",
              "repetition","order","previous_arm","export_bytes","result","checks")
    return dict({k:r[k] for k in fields}, **{k:r["input"].get(k) for k in ("set","family","key","n","m","stratum")},
                **{k:r["observed"].get(k) for k in ("wall_ns","cpu_ns","memory_peak_bytes")},
                repaired=bool(r["input"].get("repair_id")), solve_ns=r["result"]["timing_parts_ns"].get("solving"),
                check_cpu_ns=r.get("check_cpu_ns"), limit_ns=r["limits"]["wall_limit_ns"],
                artifact_volume_bytes=sum(a["raw_bytes"] for a in r["artifacts"].values()),
                k=r["exec"]["k"], t=r["exec"]["t"], first_difference=r.get("first_difference"))


def key(r):
    series, arm = r["series"], r["arm"]
    if series in ("pilot","rq2") and arm.startswith(("P.2.","A.2.")):
        arm = arm[0]+".upper"
    if series == "nester":
        arm = arm[0]
    return series,r["input"]["set"],arm


def distribution(rows):
    for (series,s,arm), block in sorted(groups(rows,key).items()):
        split = [("all",block)]
        for field in ("stratum","family"):
            split.extend((f"{field}={name}",items) for name,items in
                         groups(block, lambda r:r["input"].get(field)).items() if name is not None)
        split.extend(groups(block, lambda r:"repaired" if r["input"].get("repair_id") else "unmodified").items())
        for label, items in split:
            times = sorted(wall(r) for r in items if success(r))
            cap = block[0]["limits"]["wall_limit_ns"]/NS
            n = len(items)
            cpu = [r["observed"]["cpu_ns"] for r in items if success(r)]
            audited = [r for r in items if r.get("check_cpu_ns") is not None]
            audit_ns = sum(r["check_cpu_ns"] for r in audited)
            volume = sum(r["export_bytes"] for r in audited)
            classes = Counter(r["classification"] for r in items)
            planned = n-classes["unprepared"]
            yield dict(series=series,set=s,arm=arm,group=label,n=n,planned=planned,verified=len(times),
                keys=[r["input"]["key"] for r in items],run_ids=[r.get("run_id") for r in items], classes=classes,
                cpu_median_ns=median(cpu) if cpu else None, cpu_p90_ns=quantile(cpu,.9),
                audit_ns_per_byte=audit_ns/volume if volume else None,
                audit_ns_per_game=audit_ns/len(audited) if audited else None,
                peak_bytes=max((r["observed"]["memory_peak_bytes"] or 0 for r in items if "observed" in r), default=None),
                statuses=Counter(r["status"] for r in items), median=median(times) if times else None,
                p90=quantile(times,.9), censored={q:times[ceil(n*q)-1] if len(times)>=ceil(n*q) else None
                                                for q in (.5,.9)},
                by={t:sum(time <= t for time in times) for t in (.1,1,5,10,15,20) if t<=cap},
                par2=(sum(times)+2*cap*(planned-len(times)))/planned if planned and not classes["pending"] else None)


def pilot(rows, ranks=()):
    triples, deviations, relative = [], [], []
    flips = attempted = 0
    for (_,s,a,g), group in groups(rows,lambda r:(*key(r),r["input"]["key"])).items():
        if len(group) != 3:
            continue
        attempted += 1
        crosses = {str(t):len({success(r) and wall(r)<=t for r in group})>1 for t in (5,10,15)}
        flips += crosses["15"]
        info = dict(set=s,arm=a,key=g,crossings=crosses,run_ids=[r["run_id"] for r in group])
        if all(success(r) and wall(r)>0 for r in group):
            times = list(map(wall,group))
            mid = median(times)
            info.update(median=mid,range=[min(times),max(times)],mad_ratio=median(abs(t-mid) for t in times)/mid,
                        log_ratios=[log(x/y) for x,y in combinations(times,2)],short=mid<.1)
            if mid >= .1:
                deviations.extend(abs(log(t/mid)) for t in times)
                relative.extend(abs(t/mid-1) for t in times)
        triples.append(info)
    initial = [r for r in rows if first(r)]
    sizes = {(c["set"],c["cell"]):len(c["ranked"]) for c in ranks}
    occupancy = []
    for (s,cell,arm), block in groups(initial, lambda r:(
            r["input"]["set"],r["input"].get("stratum"),r["arm"])).items():
        if (s,cell) in sizes:
            occupancy.append(dict(set=s,cell=cell,arm=arm,draws=len(block),population=sizes[s,cell],
                                  estimated_seconds={limit:sizes[s,cell]*sum(min(limit,wall(r))
                                                     for r in block)/len(block) for limit in (15,20)}))
    n = len(initial)
    timeouts = sum(wall(r)>15 or r["status"]=="timeout" for r in initial)
    rescues = sum(success(r) and 15<wall(r)<=20 for r in initial)
    p90 = quantile(relative,.9)
    blocked = [r["run_id"] for r in rows if r["classification"] in ("quarantined","native_only","route_unknown")
               or r["status"] in ("native_check_failed","native_rejected","infrastructure_error","invalid_output")]
    return dict(triples=triples,eligible=len(deviations)//3,attempted_triples=attempted,occupancy=occupancy,
                timeout20=sum(r["status"]=="timeout" for r in initial),
                status_flips=flips,p90_relative=p90,delta=max(log(1.05),quantile(deviations,.9) or 0),
                diagnose=len(deviations)<30 or (p90 or 0)>.10 or flips>.05*attempted,
                first_trials=n,timeout15=timeouts,rescued=rescues,blocking_runs=blocked,
                recommended_seconds=20 if n and timeouts>=.2*n and rescues>=.05*n else 15)


CONTRASTS = {
    "rq1": [*product((*SIMD,"P0","A0","Y0"), (*BASELINES,"Z")), SIMD, ("P0","A0"), ("P0","Y0")],
    "rq2": [("P.1.0","A.1.0"), ("P.upper","A.upper")],
    "rq3": ([(f"{m}.{o}.off", f"{m}.{o}.on") for m,o in product("PA",ORDERS)] +
            [(f"{m}.{a}.{s}", f"{m}.{b}.{s}") for m,s,(a,b) in product("PA",("on","off"),combinations(ORDERS,2))] +
            [(f"{m}.monotone-tab.on", f"{m}.skip-chain-tab.on") for m in "PA"] +
            [("A.skip-chain-tab.on","A.skip-chain-scc.on"), ("P.skip-chain-tab.on","P0")]),
    "rq4": [("P.scalar","P.simd"), ("A.scalar","A.fused"), ("A.fused","A.dirty"), ("A.packed","A.dirty")],
    "rq5": [(a,"zlk") for a in ("P0","Y0",*SIMD)],
    "release": [RELEASE],
    "nester": [("A","Y")],
}
CONTRASTS["counters"] = CONTRASTS["rq5"]


def nester_medians(values):
    ratios = [a/y for a,y in values if y > 0]
    return dict(ordinary=median(a for a,y in values) if values else None,
                symmetric=median(y for a,y in values) if values else None,
                ratio=median(ratios) if ratios else None)


def pairs(rows, delta):
    results = defaultdict(list)
    partials = defaultdict(lambda: dict(ordinary=[],symmetric=[]))
    for (series,s,g), block in groups(rows, lambda r:(r["series"],r["input"]["set"],r["input"]["key"])).items():
        arms = groups(block,lambda r:key(r)[2])
        suffix = series[3:].replace("-", ".") if series.startswith("rq4") else ""
        variant = ""
        if series == "nester":
            game = block[0]["input"]
            variant = ("plain-mu" if game["family"]=="nester-mu" else
                       "compact-nu" if "_compact" in game["member"] else "plain-nu")
        for left,right in CONTRASTS.get("rq4" if suffix else series,()):
            a,b = left+suffix,right+suffix
            x,y = arms[a],arms[b]
            group = series,s,a,b,variant
            if series == "nester":
                for arm,trials in (("ordinary",x),("symmetric",y)):
                    if any(r["status"]=="partial" for r in trials):
                        partials[group][arm].append(g)
            if not x or [r["repetition"] for r in x] != [r["repetition"] for r in y]:
                continue
            row = dict(key=g, left=x[0]["classification"],right=y[0]["classification"],
                       statuses=[x[0]["status"],y[0]["status"]], runs=[r["run_id"] for r in x+y])
            if all(success(r) for r in x+y):
                if series == "nester":
                    row["wall_seconds"] = [wall(x[0]),wall(y[0])]
                    row["attractors"] = [x[0]["result"]["attractors"],y[0]["result"]["attractors"]]
                for field in ("wall_ns","cpu_ns","memory_peak_bytes"):
                    u,v = [median(r["observed"][field] for r in items) for items in (x,y)]
                    if field == "memory_peak_bytes":
                        row["peak_difference"] = u-v
                    elif min(u,v)>0:
                        row["log_"+field] = log(u/v)
                row["within_margin"] = abs(row.get("log_wall_ns",0))<=delta
                row["round_log_ratios"] = [log(wall(u)/wall(v)) for u,v in zip(x,y) if min(wall(u),wall(v))>0]
            results[group].append(row)
    for group in sorted(results.keys() | partials.keys()):
        series,s,a,b,variant = group
        points = results[group]
        ratios = [r["log_wall_ns"] for r in points if "log_wall_ns" in r]
        counts = Counter(("both" if l and r else "left" if l else "right" if r else "neither")
                         for l,r in [(p["left"] in COMPLETE,p["right"] in COMPLETE) for p in points])
        result = dict(series=series,set=s,left=a,right=b,points=points,counts=counts,
                      quartiles=[quantile(ratios,q) for q in (.25,.5,.75)])
        if series == "nester":
            joint = [p for p in points if "wall_seconds" in p]
            result.update(variant=variant, counts=dict(both=counts["both"], ordinary_only=counts["left"],
                          symmetric_only=counts["right"], neither=counts["neither"]),
                          partials=partials[group],
                          median_wall_seconds=nester_medians([p["wall_seconds"] for p in joint]),
                          median_attractors=nester_medians([p["attractors"] for p in joint
                                                           if None not in p["attractors"]]))
        yield result


def frontier(rows):
    for (s,g,method), block in groups([r for r in rows if r["rq"]=="rq2"],
            lambda r:(r["input"]["set"],r["input"]["key"],r["arm"][0])).items():
        good = {(r["exec"]["k"],r["exec"]["t"]):r["run_id"] for r in block if success(r)}
        yield dict(set=s,key=g,method=method,chain=(1,0) in good,
                   upper=any(success(r) and r["series"]=="rq2" and r["exec"]["k"]==2 for r in block),
                   tiny=any(success(r) and r["series"]=="rq2" for r in block),
                   nondominated=[rid for (k,t),rid in good.items()
                                 if not any(a<=k and b<=t and (a,b)!=(k,t) for a,b in good)])


def generate(root, phase):
    rows, totals = handoff_summary(root,phase)
    active = [r for r in rows if not r["warmup"] and r["status"] not in NON_TRIALS]
    schedule = read_json(root/f"{phase}-plan.json",{})
    jobs = schedule.get("jobs",[])
    slots = schedule.get("slots",[]) or read_json(root/f"{phase}-prepared.json",[])
    done = {r["job_id"]:r for r in reversed(active) if first(r)}
    coverage = [done.get(j["job_id"]) or dict(j,status="pending",classification="pending")
                for j in jobs if first(j)]
    for series,(limit,arms) in schedule.get("full",{}).items():
        coverage.extend(dict(series=series,arm=a,input=g,classification="unprepared",status=g.get("prep_status","unprepared"),
                             limits=dict(wall_limit_ns=limit*NS)) for g in slots
                        if (series=="rq5") == (g["set"]=="F") and not g.get("extra") and g.get("prep_status")!="ready"
                        for a in arms)
    superseded = {r["supersedes"] for r in rows}
    live = groups((r for r in rows if r["run_id"] not in superseded), lambda r:r["block_id"])
    expected = groups((j for j in jobs if j["rq"]=="rq4"),lambda j:j["block_id"])
    split = {bid for bid,block in live.items() if block[0]["rq"]=="rq4" and not intact(expected[bid],block)}
    matched = [r for r in active if r["run_id"] not in superseded and r["block_id"] not in split]
    initial = [r for r in matched if first(r)]
    if phase=="pilot":
        pilot_report = pilot(active,read_json(root/"pilot-conversion.json",{}).get("ranks",[]))
    else:
        pilot_report = read_json(root/"pilot-decision-input.json",{})
    delta = pilot_report.get("delta", log(1.05))
    summary = dict(slots=Counter(g["set"] for g in slots),ready=Counter(g["set"] for g in slots
                   if g.get("prep_status")=="ready" and not g.get("extra")), **totals,
                   statuses=Counter(r["classification"] for r in coverage), split_blocks=sorted(split),
                   preparation=Counter(g.get("prep_status","unprepared") for g in slots),
                   pilot=pilot_report if phase=="pilot" else None)
    version = digest([REPORT_VERSION,digest(schedule),slots,delta,totals,
                      [(r["run_id"],r["checks"]["checker_run_ids"]) for r in rows]])
    destination = root/"tables"/phase/version
    def table(name, items):
        publish(destination/(name+".jsonl"), (encode(item)+b"\n" for item in items))

    table("points", map(point,active))
    table("excluded", (point(r) for r in rows if not success(r) or r["warmup"]))
    table("inputs", slots)
    table("new-ehoa", (g for g in slots if g.get("new_bytes")))
    table("coverage", distribution(coverage))
    table("pairs", pairs(initial,delta))
    blocks = groups(matched, lambda r:(r["block_id"],r["arm"]))
    repeated = (r for block in blocks.values()
                if block[0]["rq"]=="rq4" or [r["repetition"] for r in block]==[0,1,2] for r in block)
    table("repeats", pairs(repeated,delta))
    table("witnesses", frontier(initial))
    publish(destination/"summary.json", encode(summary))
    for collection, panel in groups((r for r in coverage if r["series"]=="rq1"),lambda r:r["input"]["set"]).items():
        cap = panel[0]["limits"]["wall_limit_ns"]/NS
        svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="900" height="400">',
               f'<text x="40" y="24">{collection} · wall seconds (0–{cap:g}) vs verified solves</text>',
               '<path d="M40 50 V350 H700" fill="none" stroke="black"/>']
        for i,(arm,block) in enumerate(sorted(groups(panel,lambda r:r["arm"]).items())):
            times = sorted(wall(r) for r in block if success(r))
            coords = " ".join(f"{40+660*j/len(block):.2f},{350-300*t/cap:.2f}" for j,t in enumerate(times,1))
            color = f"hsl({i*137%360},75%,35%)"
            svg.append(f'<polyline points="40,350 {coords}" stroke="{color}" fill="none"/>'
                       f'<text x="708" y="{65+25*i}" fill="{color}">{arm} {len(times)}/{len(block)}</text>')
        publish(destination/f"rq1-{collection}.svg", ("".join(svg)+"</svg>").encode())
    return destination, summary
