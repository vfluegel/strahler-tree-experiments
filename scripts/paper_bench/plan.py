"""Pure scheduling and command expansion. No solver observations enter the draw."""
from collections import Counter, defaultdict, deque
from hashlib import sha256
from itertools import product
import re

from . import GIB, NS, digest, require

SEED = "cav27-r3-019e769-v1"
SIMD = ("strpm-simd", "sspm-simd")
OLD_STRPM = "strpm-simd-v0.1.0"
RELEASE = (OLD_STRPM, "strpm-simd")
SIMD_ARMS = (*SIMD, OLD_STRPM)
BASELINES = ("zlk", "tl", "npp", "bsspm", "gpm-strahler")
OINK = (*BASELINES, *SIMD)
RQ1 = (*OINK, "Z", "A0", "Y0", "P0")
ORDERS = ("lexicographic", "ratio", "table", "monotone-tab")
RQ3 = [f"{m}.{order}.{s}" for order, m, s in product(ORDERS, "PA", ("off", "on"))] + [
    "P.skip-chain-tab.on", "A.skip-chain-tab.on", "A.skip-chain-scc.on", "P0"]
RQ4 = ("P.scalar", "P.simd", "A.scalar", "A.fused", "A.packed", "A.dirty")
STUDIES = ("rq1", "rq2", "rq3", "rq4", "rq5")
SUPPLEMENTARY = ("release", "nester", "counters")
RQ5 = ["P0", "Y0", "zlk", *SIMD]
CEILING = 540000
PILOT = 14400
OVERHEAD = 31275
LEAVES = 2**64 - 1


def rank(stage, purpose, collection="", key="", rep="", arm=""):
    fields = (SEED, stage, purpose, collection, key, str(rep), arm)
    return sha256("\0".join(fields).encode()).hexdigest(), fields


def draw(pool, stage, bins, quota, log, *, depth=False):
    cells = defaultdict(list)
    field = "member_bytes" if stage == "pilot" else "n"
    ordered = sorted(pool, key=lambda g: (g[field], g["key"]))
    for i, g in enumerate(ordered):
        cells[i * bins // len(pool)].append(g)
    queues = {}
    for i in range(bins):
        group = cells[i]
        if depth:
            group.sort(key=lambda g: (max(g["depth"]), g["key"]))
        for j in range(3 if depth else 1):
            cell = f"{i}.{j}"
            families = defaultdict(list)
            for pos, g in enumerate(group):
                if not depth or pos * 3 // len(group) == j:
                    families[g["family"]].append(g)
            collection = pool[0]["set"] if pool else ""
            def order(purpose, key):
                return rank(stage, purpose, collection, key)
            queue = queues[cell] = deque()
            groups = deque()
            for f in sorted(families, key=lambda f: order("family", f)):
                groups.append(deque(sorted(families[f], key=lambda g: order("sample", g["key"]))))
            while groups:
                family = groups.popleft()
                g = family.popleft()
                queue.append(dict(g, stratum=cell, selection_rank=str(len(queue))))
                if family:
                    groups.append(family)
            log.append(dict(stage=stage, set=collection, cell=cell, quota=quota,
                            ranked=[g["key"] for g in queue], deficit=max(0, quota-len(queue))))
    chosen = [q.popleft() for q in queues.values() for _ in range(min(quota, len(q)))]
    if stage != "pilot":
        target = min(len(pool), quota * len(queues))
        while len(chosen) < target:
            for cell in sorted(queues, key=lambda c: rank(stage, "stratum", collection, c)):
                if queues[cell] and len(chosen) < target:
                    chosen.append(queues[cell].popleft())
    return chosen


def controls(pool, sample):
    def eligible(g):
        return g["n"] >= 4 and min(g["height"]) >= 3 and all(2 <= d <= 32766 for d in g["depth"])
    preferred = {g["key"] for g in sample}
    return sorted(filter(eligible, pool), key=lambda g: (
        g["key"] not in preferred, rank("rq4", "control", g["set"], g["key"])))[:4]


def block_order(stage, game, arms, rep):
    ordered = sorted(arms, key=lambda a: rank(stage, "arm", game["set"], game["key"], 0, a))
    offset = rep % len(ordered)
    ordered = ordered[offset:] + ordered[:offset]
    return ordered[::-1] if rep % 2 else ordered


def fixed(k, t):
    return [f"{method}.{k}.{t}" for method in "PA"]


def command(paths, arm, pg, work, series):
    env = dict(PATH="/usr/bin:/bin", LC_ALL="C", OMP_NUM_THREADS="1",
               OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", TMPDIR=str(work))
    info = dict(player="both", workers=1, initial_shave=False, iter_shave=False, repeat_fixed=False,
                prefix_floors=False, scc=False, compress=False, native_verify=True, k=None, t=None,
                pad_levels=None, leaf_cap=None, host_mode="none", backend_request="", policy="")
    if arm == "knor":
        argv = [paths[arm], "--print-game", str(pg)]
        info.update(solver=arm, algorithm="conversion", native_verify=False)
    elif arm in OINK or arm == OLD_STRPM:
        # v0.1.0 has a built-in ratio queue and uses the same Oink solution format.
        if arm == OLD_STRPM:
            info.update(binary="oink_v010")
        options = ["-c", "ratio"] if arm == "strpm-simd" else []
        algorithm = "strpm-simd" if arm in RELEASE else arm
        argv = [paths[info.get("binary","oink")], "--"+algorithm, *options, "-w", "1", "--no", "-v",
                "-o", str(work / "solution.part"), str(pg)]
        info.update(solver="oink", algorithm=algorithm, policy="ratio" if arm in RELEASE else "")
    else:
        method, *args = arm.split(".")
        pm = method.startswith("P")
        solver = "pm" if pm else "ad"
        algo = dict(P="strahler", Y="lifting-sym", A="lifting", Z="zielonka")[method[0]]
        argv = [paths[solver], "--algorithm=" + algo, "--player=both", "--initial-shave=none",
                "--priority-mode=compact", "--format=json", "--stats"]
        info.update(solver=solver, algorithm=algo)
        if arm != "Z":
            rq4 = series.startswith("rq4")
            backend = args.pop(0) if rq4 else "simd" if pm else "dirty"
            shave = rq4 or not args or args[-1]=="on"
            env["STRAHLER_" + solver.upper() + "_BACKEND"] = backend
            if series != "nester":
                env["STRAHLER_BACKEND_REPORT"] = "1"
            info.update(backend_request=backend, iter_shave=shave, prefix_floors=pm and (rq4 or arm=="P0"))
            if pm:
                argv.append("--prefix-floors" if info["prefix_floors"] else "--no-prefix-floors")
            else:
                argv.append(f"--max-host-leaves={LEAVES}")
                info.update(leaf_cap=LEAVES)
            if args and args[0].isdigit():
                prefix = "--" if pm else "--tree-"
                argv.extend([prefix+"k="+args[0], prefix+"t="+args[1]])
                info.update(host_mode="fixed", k=int(args[0]), t=int(args[1]), repeat_fixed=pm and rq4)
            else:
                default = "skip-chain-tab" if pm or method=="Y0" else "skip-chain-scc"
                info.update(host_mode="search", policy=args[0] if args else default)
                argv.append("--search="+info["policy"])
            if shave:
                argv.append("--iter-shave")
            if info["repeat_fixed"]:
                argv.append("--repeat-fixed")
        argv.append(str(pg))
    return dict(info, argv=argv, env=env)


def limits(seconds, conversion=False):
    memory = (4 if conversion else 2)*GIB
    return dict(cpu=0, workers=1, tasks=64, wall_limit_ns=seconds*NS, cpu_limit_ns=seconds*NS,
                memory_max_bytes=memory, scope_memory_max_bytes=memory+256*1024**2, swap_max_bytes=0)


def job(protocol, phase, series, g, arm, rep, seconds):
    warmup = series.startswith("rq4") and rep == 0
    key = [protocol, phase, series, g["set"], g["key"], g.get("pg_sha256") or g["source_sha256"],
           arm, rep, warmup, seconds]
    return dict(job_id=digest(key), phase=phase, series=series, rq=series.split("-")[0],
                stage="conversion" if arm == "knor" else "solver", arm=arm, repetition=rep,
                warmup=warmup, block_id=digest([series, g["set"], g["key"]]), input=g,
                limits=limits(seconds, arm == "knor"))


def plan(games, protocol, phase, seconds=15, rounds=3, studies=STUDIES, preparation=False):
    pilot = phase == "pilot"
    supplement = bool(studies) and set(studies) <= set(SUPPLEMENTARY)
    require(seconds in (15, 20) and rounds in (3, 5) and
            (set(studies) <= set(STUDIES) or supplement and not pilot), "bad plan")
    log, skipped, jobs, full = [], [], [], {}
    pools = [[g for g in games if g["set"] == s] for s in ("K", "S2")]
    if pilot and preparation:
        chosen = [g for pool in pools for g in draw(pool, "pilot", 4, 4, log)]
        keys = {g["key"] for g in chosen}
        games = chosen + [g for g in pools[1] if g["new_bytes"] and g["key"] not in keys]
    ready = [g for g in games if g.get("prep_status") == "ready" and not g.get("extra")]
    if not preparation:
        skipped = [dict(key=g["key"], reason=g.get("prep_status") if not g.get("extra")
                        else "preparation only") for g in games if g not in ready]
    panels = [g for g in ready if g["set"] != "F"]
    families = [g for g in ready if g["set"] == "F"]
    pools = [[g for g in panels if g["set"] == s] for s in ("K", "S2")]

    def sample(stage, bins, quota):
        return [g for pool in pools for g in draw(pool, stage, bins, quota, log, depth=stage=="rq4")]

    def blocks(stage, pool, arms, limit=seconds, repeats=None, count=1):
        if stage in ("pilot","rq1","rq2","rq5"):
            full[stage] = (limit, arms(None, 0) if callable(arms) else arms)
        for g in sorted(pool, key=lambda g: rank(stage, "game", g["set"], g["key"])):
            for rep in range(count if repeats is None or g["key"] in repeats else 1):
                choices = arms(g, rep) if callable(arms) else arms
                for arm in block_order(stage, g, choices, rep):
                    jobs.append(job(protocol, phase, stage, g, arm, rep, limit))

    def upper(g):
        return fixed(2, min(7, g["n"].bit_length()-1)) if g else ["P.upper","A.upper"]

    if supplement:
        games = []
        if "release" in studies:
            sample_k = pools[0]
            if preparation or not all("stratum" in g for g in sample_k):
                sample_k = draw(sample_k, "rq3", 3, 20, log)
            require(len(sample_k) == 60, "expected the 60 RQ3 Keiren games")
            games.extend(sample_k)
            if not preparation:
                blocks("release", sample_k, RELEASE, 15)
        if "nester" in studies:
            panel = [g for g in families if g["family"] == "nester-mu" or
                     g["family"] == "nester" and g["key"].startswith("K/")]
            require(Counter(g["family"] for g in panel) == {"nester":14, "nester-mu":7},
                    "expected 14 Keiren Nester and 7 Nester-mu games")
            games.extend(panel)
            log.append(dict(stage="nester", rule="Fixed experimental bound for family parameter n: "
                            "k=floor(n/2)+1 (nu-first AD index), t=k-1. "
                            "A partial counts as unverified, with no retry."))
            def hosts(g, _):
                n = int(re.search(r"n=(\d+)", g["member"])[1])
                t = n // 2
                return [f"{m}.{t+1}.{t}" for m in "AY"]
            if not preparation:
                blocks("nester", panel, hosts, 180)
        if "counters" in studies:
            panel = [g for g in families if g["family"] == "tc"]
            require(len(panel) == 6, "expected six two-counter games")
            games.extend(panel)
            if not preparation:
                blocks("counters", panel, RQ5, 180)
    elif preparation:
        blocks(phase+"-conversion", [g for g in games if g["set"] == "S2"], ["knor"], 60)
    elif pilot:
        blocks("pilot", panels, lambda g, r: [*RQ1, *(upper(g) if not r else [])], 20,
               {g["key"] for g in panels if g["selection_rank"] == "0"}, 3)
    else:
        core = seconds == 20
        if "rq1" in studies:
            selected = {g["key"]: g for g in sample("rq1", 3, 10)}
            blocks("rq1", [selected.get(g["key"], g) for g in panels], RQ1, seconds, set(selected), 3)
        if "rq2" in studies:
            blocks("rq2", panels, lambda g, _: fixed(1, 0) + upper(g))
            if not core:
                grid = [a for k, t in product(range(2, 5), range(1, 5)) for a in fixed(k, t)]
                def distinct(g, _):
                    for arm in sorted(set(grid).intersection(upper(g))):
                        linked = job(protocol, phase, "rq2", g, arm, 0, seconds)
                        skipped.append(dict(key=g["key"], arm=arm, reason="grid alias", link=linked["job_id"]))
                    return [a for a in grid if a not in upper(g)]
                blocks("rq2-grid", sample("rq2-grid", 3, 4), distinct)
        if "rq3" in studies and not core:
            blocks("rq3", sample("rq3", 3, 20), RQ3)
        if "rq4" in studies and not core:
            chosen = sample("rq4", 4, 2)
            fixed_pool = [g for pool in pools for g in controls(pool, chosen)]
            log.append(dict(stage="rq4-control", quota=8, ranked=[g["key"] for g in fixed_pool]))
            blocks("rq4", chosen, RQ4, count=rounds+1)
            for k, t in [(1, 0), (3, 2)]:
                blocks(f"rq4-{k}-{t}", fixed_pool, [f"{a}.{k}.{t}" for a in RQ4], count=rounds+1)
        if core:
            skipped.append(dict(reason="20s core only", series=["rq2-grid", "rq3", "rq4", "rq5"]))
        if "rq5" in studies and not core:
            available = CEILING - OVERHEAD - PILOT - 432*60 - cost(jobs)
            if 180*len(RQ5)*len(families) > available:
                skipped.append(dict(reason="budget", series="rq5"))
                families = []
            else:
                blocks("rq5", families, RQ5, 180)
            extra = [g for g in families if g.get("extension")]
            ladders = [g for g in families if g["family"] in ("ladder", "recursiveladder")]
            skipped.append(dict(reason="padding hook absent", series="rq5-padded"))
            available = CEILING - OVERHEAD - PILOT - 432*60 - cost(jobs)
            if 1200*len(extra) + 360*len(ladders) <= available:
                blocks("rq5-extension", extra, ["P0", "Y0"], 600)
                available -= 1200*len(extra)
            else:
                skipped.append(dict(reason="budget", series="rq5-extension"))
            if 360*len(ladders) <= available:
                blocks("rq5-fixed", ladders, [a for t in (1, 3, 5) for a in fixed(2, t)], 60)
            else:
                skipped.append(dict(reason="budget", series="rq5-fixed"))
    for i, j in enumerate(jobs):
        j.update(order=i, previous_arm=jobs[i-1]["arm"] if i else None)
    worst = cost(jobs)
    if not supplement:
        worst += (1000 + (0 if preparation else 26*60) if pilot else
                  OVERHEAD + PILOT + (0 if preparation else 432*60))
    require(worst <= (PILOT if pilot else CEILING), f"oversubscribed plan {worst}s")
    return dict(jobs=jobs, counts=dict(Counter(j["series"] for j in jobs)), ranks=log, skipped=skipped,
                worst_seconds=worst, slots=games, full=full)


def cost(jobs):
    return sum(j["limits"]["wall_limit_ns"] for j in jobs) // NS
