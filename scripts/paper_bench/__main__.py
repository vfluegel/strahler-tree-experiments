"""Run from the checkout with python3 scripts/paper_bench ..."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paper_bench import digest, encode, freeze, inputs, plan, report, require, run, sha


def decision(root, path):
    value = json.loads(path.read_bytes())
    summary = run.read_json(root/"pilot-decision-input.json")
    require(summary and not summary["blocking_runs"] and value["pilot_sha256"] == digest(summary),
            "missing, stale or blocked pilot")
    current = [r for r in report.joined(root,"pilot") if r["status"] not in run.NON_TRIALS]
    ranks = run.read_json(root/"pilot-conversion.json")["ranks"]
    require(digest(report.pilot(current,ranks)) == value["pilot_sha256"], "pilot evidence changed")
    require(value.get("approved_by") and value.get("date") and value.get("preflight_passed")
            and (not summary["diagnose"] or value.get("diagnosis")), "pilot sign-off or diagnosis missing")
    if value["seconds"] != summary["recommended_seconds"] or value["rounds"] != 3:
        require(value.get("amendment"), "record reallocation decision")
    freeze(root/"decision.json", value)
    return value


def inventory(root, cfg):
    cache = Path(cfg["cache"])
    if "studies" in cfg:
        source = cache/"main-prepared.json"
        require(sha(source) == "f9f5db7346d9f2e997f30a0b8356cfc4bce1c3c48fb1ad0d048676fc410813ea",
                "expected the frozen cav27-a-06 input manifest")
        games = [g for g in run.read_json(source) if g["set"] != "S2" and g["prep_status"] == "ready"]
        if "counters" in cfg["studies"]:
            games.extend(inputs.counters(root, Path(cfg["benchmarks"])/"tc"))
        print(json.dumps(dict(inventory=freeze(root/"inventory.json", games))))
        return
    games = inputs.keiren_games(cache) + inputs.syntcomp(cache, Path(cfg["benchmarks"]), root) + inputs.fixtures()
    freeze(root/"inventory.json", games)
    freeze(root/"historical.json", inputs.recount(cache, root))
    print(json.dumps(dict(K=1037,S2=432,F=47,inventory=digest(games))))


def show_plan(cfg, root, schedule, plan_id):
    print(encode(dict(plan_sha256=plan_id, **{k:v for k,v in schedule.items() if k!="jobs"})).decode())
    for j in schedule["jobs"]:
        g = j["input"]
        pg = root/"inputs"/(g.get("pg_sha256") or g["source_sha256"])
        work = root/"attempts"/digest([j["job_id"],1])
        print(encode(dict(j,exec=plan.command(cfg["paths"],j["arm"],pg,work,j["series"]))).decode())


def run_phase(args, cfg, root, campaign):
    phase = args.phase
    if args.action == "inventory":
        return inventory(root,cfg)
    if args.action == "check":
        for row in list(campaign.rows):
            if row["phase"] == phase:
                campaign.check(row, args.replay)
        return
    pilot = phase=="pilot"
    prep = args.action=="prepare" or args.action=="plan" and args.preparation
    games = run.read_json(root/f"{phase}-prepared.json")
    if args.action==phase:
        prep = games is None or any(g.get("prep_status")=="missing_input" for g in games)
    policy = dict(seconds=15,rounds=3,studies=plan.STUDIES)
    if "studies" in cfg:
        policy.update(studies=cfg["studies"])
    elif not pilot:
        if args.action=="plan" and not args.decision and not (root/"decision.json").exists():
            policy.update(seconds=args.seconds, rounds=args.rounds)
        else:
            policy = decision(root,args.decision or root/"decision.json")
    protocol = digest([campaign.protocol,policy])
    if prep:
        games = run.read_json(root/"inventory.json")
        require(games, "inventory required")
        schedule = plan.plan(games,protocol,phase,studies=policy.get("studies",plan.STUDIES),preparation=True)
        if args.action=="plan":
            return show_plan(cfg,root,schedule,digest(schedule))
        games = run.prepare(campaign,schedule,freeze(root/f"{phase}-conversion.json",schedule))
        if args.action=="prepare":
            print(f"Prepared {len(games)} slots")
            return
    require(games, f"prepare --phase {phase} first")
    schedule = plan.plan(games,protocol,phase,policy["seconds"],policy["rounds"],policy.get("studies",plan.STUDIES))
    if args.action=="plan":
        return show_plan(cfg,root,schedule,digest(schedule))
    require(not any(g.get("prep_status")=="missing_input" for g in games), "restore missing inputs and resume before freezing")
    plan_id = freeze(root/f"{phase}-plan.json",schedule)
    receipt = root/f"{phase}-preflight.json"
    if run.read_json(receipt) != plan_id:
        run.preflight(cfg["paths"], schedule["jobs"], root, (run.CAPPED, "-m", "2G", "taskset", "-c", "0"))
        freeze(receipt, plan_id)
    campaign.execute(schedule["jobs"],plan_id)
    if pilot:
        destination, summary = report.generate(root,phase)
        info = summary["pilot"]
        if not info["blocking_runs"] and info["first_trials"]:
            freeze(root/"pilot-decision-input.json", info)
        print(destination, "pilot_sha256", digest(info))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("action", choices=["inventory","plan","prepare","pilot","main","resume",
                                           "check","tables","handoffs"])
    parser.add_argument("--phase", choices=["pilot","main"], default="main")
    parser.add_argument("--decision",type=Path)
    parser.add_argument("--replay", help="unique audit label for check")
    parser.add_argument("--preparation",action="store_true")
    parser.add_argument("--seconds",type=int,default=15,choices=[15,20])
    parser.add_argument("--rounds",type=int,default=3,choices=[3,5])
    args = parser.parse_args()
    if args.action in ("main","pilot"):
        args.phase = args.action
    if args.action=="resume":
        args.action = args.phase
    require(not args.replay or args.action=="check", "--replay requires check")
    cfg = json.loads(args.config.read_bytes())
    for section, fields in [(cfg, ("results","cache","benchmarks")), (cfg["paths"], cfg["paths"])]:
        for field in fields:
            section[field] = str(Path(section[field]).expanduser().resolve())
    root = Path(cfg["results"])
    require(args.action in ("tables","handoffs") or not (root/"FROZEN").is_file(),
            "FROZEN results allow only tables and handoffs")
    if "studies" in cfg:
        require(args.phase == "main" and cfg["studies"] and set(cfg["studies"]) <= set(plan.SUPPLEMENTARY),
                "expected supplementary studies only")
    run.validate_config(next(p for p in (root,*root.parents) if p.exists()),cfg)
    root.mkdir(exist_ok=True,parents=True)
    with (root/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action in ("tables","handoffs"):
            if args.action=="tables":
                destination, summary = report.generate(root,args.phase)
                print(destination)
            else:
                _, summary = report.handoff_summary(root,args.phase)
                for item in summary["handoffs"]:
                    print(json.dumps(item,sort_keys=True))
            require(not summary["uncommitted"], "uncommitted capture, resume first")
            if args.action=="handoffs":
                require(not any(c["route_unknown"] for c in summary["handoffs"]), "verified SIMD route unknown")
            return
        with run.CAPPED.open() as serial:
            fcntl.flock(serial,fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action not in ("plan","inventory"):
                allowed = os.sched_getaffinity(0)
                require(0 in allowed and allowed-{0}, "need CPU 0 and a separate supervisor CPU")
                os.sched_setaffinity(0,allowed-{0})
                signal.signal(signal.SIGTERM,signal.default_int_handler)
            run_phase(args,cfg,root,run.Campaign(cfg,args.phase,serial.fileno()))


if __name__=="__main__":
    try:
        main()
    except (ValueError,RuntimeError,OSError) as exc:
        sys.exit(str(exc))
