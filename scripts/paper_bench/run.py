"""Serial capture and recovery. Finalize solver artifacts between timed rounds."""
from collections import Counter, defaultdict
import gzip
from itertools import groupby
import json
import os
from pathlib import Path
import platform
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile

from . import HERE, NS, ROOT, digest, encode, freeze, publish, require, sha, sync
from . import guard, inputs, outcome, plan
from .outcome import read_json

CAPPED = Path.home()/".local/bin/capped"
SCOPE_OOM_POLICY = "continue"
SCHEMA = "strahler-bench/1"
TINY = ROOT/"tests/games/split_winners.pg"
NON_TRIALS = {"interrupted", "infrastructure_error", "not_started"}
VERIFY_INPUTS = ("verify.pg", "verify.sol")


def journal(root, name, phase=None):
    """Continue torn tails in a new segment. No byte of a prior file is edited."""
    paths = sorted(root.glob(name+"*.jsonl"), key=lambda p:p.stem)
    active = root/(name+".jsonl")
    records = []
    for path in paths:
        active = path
        with path.open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    active = root/f"{name}-{len(paths):05d}.jsonl"
                    break
                record = json.loads(line)
                if phase is None or record["phase"] == phase:
                    records.append(record)
    return active, records


def append(path, record):
    fresh = not path.exists()
    with path.open("a+b") as stream:
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            require(stream.read() == b"\n", "torn journal, resume in a new segment")
        stream.write(encode(record)+b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    if fresh:
        sync(path.parent)


def provenance(config):
    cpu = dict(line.split(":", 1) for line in Path("/proc/cpuinfo").read_text().split("\n\n")[0].splitlines()
               if ":" in line)
    policy = Path("/sys/devices/system/cpu/cpu0/cpufreq")
    machine = dict(kernel=platform.release(), arch=platform.machine(), libc=platform.libc_ver(),
                   cpu={k.strip():v.strip() for k,v in cpu.items() if k.strip() in
                        ("model name", "microcode", "flags", "siblings", "cpu cores")},
                   governor=guard.read(policy/"scaling_governor"), driver=guard.read(policy/"scaling_driver"),
                   thp=guard.read(Path("/sys/kernel/mm/transparent_hugepage/enabled")),
                   machine_id=digest(guard.read(Path("/etc/machine-id"))),
                   ram=Path("/proc/meminfo").read_text().splitlines()[0],
                   rlimits={k:resource.getrlimit(getattr(resource,k)) for k in dir(resource) if k.startswith("RLIMIT_")})
    paths = config["paths"]
    require(set(paths) - {"oink_v010"} == {"ad", "pm", "knor", "oink", "checker", "verify"},
            "expected six executable paths and optional oink_v010")
    require("release" not in config.get("studies", ()) or "oink_v010" in paths, "release requires oink_v010")
    binaries = {name: sha(Path(path)) for name,path in paths.items()}
    for key in ("library", "knor", "oink", "upstream"):
        require(re.fullmatch("[0-9a-f]{40}", config["commits"][key]), f"full {key} commit required")
    require(config["commits"]["knor"] == "9910afe5c31c4595381965ed3236762dd7653609", "Knor commit")
    harness = {p.name: sha(p) for p in [*HERE.glob("*.py"), HERE.parent/"gen_keiren.py", TINY]
               if p.name != "check.py"}
    attachments = {}
    for name in config.get("build_records", []):
        source = Path(name).expanduser()
        key = sha(source)
        publish(Path(config["results"])/"builds"/key, source.read_bytes())
        attachments[name] = key
    return dict(schema=SCHEMA, protocol=config, machine=machine, binaries=binaries, capped=sha(CAPPED),
                scope_oom_policy=SCOPE_OOM_POLICY,
                build_records=attachments, harness_sha256=digest(harness), commits=config["commits"],
                revision=subprocess.check_output(["git","-C",ROOT,"rev-parse","HEAD"],text=True).strip(),
                limits=dict(solver=plan.limits(15), knor=plan.limits(60,True), pilot=plan.PILOT, total=plan.CEILING))


def validate_config(root, config):
    require(not root.is_relative_to("/tmp"), "results must be on permanent disk")
    fs = subprocess.check_output(["stat", "-f", "-c", "%T", root], text=True).strip()
    require(fs not in ("tmpfs", "ramfs"), "results filesystem is memory backed")
    require(config["schema"] == SCHEMA and config.get("seed", plan.SEED) == plan.SEED, "protocol version or seed")
    require(config.get("cpu", 0) == 0 and config.get("jobs", 1) == 1, "only serial CPU 0 is supported")
    require(config["check_seconds"] > 0 and config["disk_reserve_bytes"] > 0
            and config["guard_seconds"] > 0 and config.get("prior_cpu_seconds", 0) >= 0,
            "positive reserves required")


def audit_command(paths, work):
    # The C audit execs verify in the same measured leaf. No second reservation.
    return dict(solver="checker", algorithm="audit", argv=[paths["checker"], "audit.json", paths["verify"]],
                env=dict(PATH="/usr/bin:/bin", LC_ALL="C", TMPDIR=str(work)))


def preflight(paths, jobs, root, launcher=()):
    """Exercise each distinct solver command on a tiny PG."""
    def command(spec):
        return (*launcher, "env", "-i", *(f"{k}={v}" for k,v in spec["env"].items()), *spec["argv"])

    seen = set()
    with tempfile.TemporaryDirectory(dir=root) as directory:
        work = Path(directory)
        chain = work/"chain.pg"
        for arm, series in dict.fromkeys((j["arm"], j["series"]) for j in jobs):
            pg = chain if series == "nester" else TINY
            spec = plan.command(paths, arm, pg, work, series)
            if series == "nester":
                # Reach Y's rank threshold and force propagation past eight sweeps.
                chain.write_text("parity 63;\n0 2 0 0;\n" +
                                 "".join(f"{v} 1 0 {(v+1)%64};\n" for v in range(1,64)))
                spec["env"]["STRAHLER_BACKEND_REPORT"] = "1"
            argv = command(spec)
            if argv in seen:
                continue
            seen.add(argv)
            proof, stdout = work/"solution.part", work/"stdout"
            proof.unlink(missing_ok=True)
            with stdout.open("wb") as out:
                proc = subprocess.run(argv, cwd=work, stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.PIPE, timeout=8, text=True)
            log = stdout.read_text() if spec["solver"] == "oink" else ""
            term = outcome.classify({"code":proc.returncode}, log or proc.stderr, "solver", spec["solver"])
            meta = inputs.read_pg(pg, load=False)[2]
            row = dict(input=meta, arm=arm, exec=spec, result={}, checks={}, termination=term)
            outcome.native(row, work, stdout, proc.stderr, log)
            require(term["output_complete"], f"preflight {arm}: {term['status']} {proc.stderr}")
            if series == "nester":
                prefix = r"^AD symmetric recursive rank check: .*\nAD reach .*" if arm.startswith("Y") else ""
                require(re.search(prefix+r"\b[1-9]\d* dirty visits", proc.stderr, re.M),
                        f"preflight {arm}: dirty backend not exercised")
            spec.update(pg_sha256=meta["pg_sha256"], native_start=row["result"].get("native_start"))
            output = proof if spec["solver"] == "oink" else stdout
            (work/"audit.json").write_bytes(encode(dict(pg=str(pg), output=str(output), exec=spec, knor=False)))
            audit = audit_command(paths, work)
            proc = subprocess.run(command(audit), cwd=work,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=8, text=True)
            require(proc.returncode == 0, f"preflight {arm}: {proc.stderr}")
            require(json.loads(proc.stdout)["complete"] and row["result"]["complete"],
                    f"preflight {arm}: incomplete solution")
            if arm in plan.SIMD_ARMS:
                print(arm, row["result"]["dispatch"])
    print(f"Preflight passed: {len(seen)} verified command vectors")


def reap(work, proc, admission, deadline):
    try:
        proc.wait(timeout=(deadline-time.monotonic_ns())/NS)
        group = Path(admission["cgroup"])
        while True:
            try:
                empty = guard.numbers(group/"cgroup.events")["populated"] == 0
            except FileNotFoundError:
                procs = guard.read(group/"cgroup.procs")
                if procs is None and group.exists():
                    raise
                empty = not procs
            now = time.monotonic_ns()
            if now >= deadline:
                raise TimeoutError("measured cgroup did not drain")
            if empty:
                break
            time.sleep(min(.01, (deadline-now)/NS))
    except (OSError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
        publish(work/"teardown-incomplete.json", encode(dict(error=str(exc))))
        raise RuntimeError(f"incomplete teardown at {work}") from exc
    publish(work/"reaped.json", encode(now))


def run_guard(work, request):
    publish(work/"request.json", encode(request))
    limits = request["limits"]
    cap = limits["scope_memory_max_bytes"]//1024**2
    argv = ["systemd-run", "--user", "--scope", "-q", "--slice=experiments.slice",
            "-p", f"MemoryMax={cap}M", "-p", f"TasksMax={limits['tasks']}", "-p", f"OOMPolicy={SCOPE_OOM_POLICY}",
            "nice", "-n", "19", "taskset", "-c", "0", sys.executable, str(HERE/"guard.py")]
    with (work/"supervisor.log").open("xb") as log:
        proc = subprocess.Popen(argv, cwd=work, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=log, start_new_session=True, pass_fds=(request["lock_fd"],))
        try:
            proc.wait(timeout=30+request["limits"]["wall_limit_ns"]/NS)
        except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
            killed = "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "interrupted"
            admission = read_json(work/"admission.json", {})
            publish(work/"watchdog.json", encode(dict(killed=killed, outer_watchdog=killed=="timeout")))
            try:
                (Path(admission["cgroup"]).parent/"cgroup.kill").write_text("1")
            except (OSError, KeyError):
                os.killpg(proc.pid, signal.SIGKILL)
            reap(work, proc, admission, time.monotonic_ns()+5*NS)
            raise


def verify_artifacts(root, row):
    for art in row["artifacts"].values():
        path = root/art["path"]
        require(path.stat().st_size == art["bytes"] and sha(path) == art["sha256"], f"corrupt {path}")


def artifacts(root, work):
    result = {}
    for path in sorted(work.iterdir()):
        if path.name in ("terminal.json", "terminal.json.part", "game.part", *VERIFY_INPUTS):
            continue
        sync(path)
        key, size, name = sha(path), path.stat().st_size, path.name
        compressed = name in ("solution.part", "result.json.part", "err", "oink.log", "passes.json")
        if compressed or name=="partition":
            target = root/"objects"/(key+(".gz" if compressed else ""))
            target.parent.mkdir(exist_ok=True)
            if not target.exists():
                if compressed:
                    part = target.with_suffix(".part")
                    with path.open("rb") as source, gzip.GzipFile(part, "wb", mtime=0) as out:
                        shutil.copyfileobj(source, out)
                    sync(part)
                    part.rename(target)
                else:
                    os.link(path, target)
                sync(target.parent)
            path = target
        result[name] = dict(path=str(path.relative_to(root)), sha256=sha(path) if compressed else key,
                            bytes=path.stat().st_size, raw_sha256=key, raw_bytes=size, codec="gzip" if compressed else "raw")
    sync(work)
    return result


def outstanding(root, events, rows):
    done = {r["run_id"] for r in rows}
    require(len(done) == len(rows), "duplicate terminal run")
    done.update(e["run_id"] for e in events if e["type"]=="not_started")
    for event in events:
        if event["type"] != "reserve" or event["run_id"] in done:
            continue
        work = root/event["cwd_ref"]
        row = read_json(work/"terminal.json") or read_json(work/"row.json")
        require(row["run_id"] == event["run_id"], "attempt identity mismatch")
        if "termination" not in row and not (work/"admission.json").exists() and not (work/"observed.json").exists():
            row["status"] = "not_started"
        yield work, row


def finish(root, work, row, interrupted=False):
    stage, g, checks = row["stage"], row["input"], row["checks"]
    for field in ("raw_sha256","pg_sha256","prep_status","n","m","start_id"):
        g.setdefault(field,None)
    observed = read_json(work/"observed.json", {})
    admission = read_json(work/"admission.json")
    if admission:
        row["limits"].update(cgroup=admission["cgroup"], verified=admission["config"],
                             config_sha256=digest(admission["config"]))
    if interrupted and not observed:
        observed["killed"] = "interrupted"
    observed.update(read_json(work/"watchdog.json", {}))
    if "outer_watchdog" in observed:
        observed["teardown_incomplete"] = not (work/"reaped.json").exists()
    observed.update(read_json(work/"exec-error.json", {}))
    observed["watchdog_fired"] = observed.get("killed") == "timeout"
    solver = row.get("exec", {}).get("solver")
    stdout = work/row["stdout"]
    log = stdout.read_text(errors="replace") if solver=="oink" and stdout.is_file() else ""
    err = (work/"err").read_text(errors="replace") if stage=="solver" and (work/"err").exists() else ""
    term = outcome.classify(observed, log or err, stage, solver, g.get("acceptance"))
    result = row["result"]
    files = artifacts(root, work)
    row.update(observed=observed, termination=term, artifacts=files)
    if stage == "solver":
        outcome.native(row, work, stdout, err, log)
        result["stats_ref"] = files.get("err", {}).get("path")
        ref, name = ("solution_ref","solution.part") if solver=="oink" else ("cert_ref",row["stdout"])
        result[ref] = files.get(name, {}).get("path")
    elif stage == "conversion":
        result.update(acceptance=g["acceptance"], stdout_sha256=files.get(row["stdout"], {}).get("raw_sha256"))
        if term["status"] == "complete":
            try:
                part = work/"game.part"
                if not part.exists():
                    os.link(stdout, part)
                result["game"] = inputs.validate(root, g, part, result["stdout_sha256"])
                term.update(status="converted", output_complete=True)
            except ValueError as exc:
                term.update(status="malformed_pg", reason=str(exc))
        result["parse_outcome"] = term["status"]
    elif term["status"] == "complete":
        try:
            result.update(read_json(stdout))
            partition = files["partition"]
            require(partition["sha256"] == result["winner_sha256"] and partition["bytes"] == 9*g["n"],
                    "partition size or digest")
            result.update(partition_ref=partition["path"], passes_ref=files["passes.json"]["path"])
            checks["independent"] = "passed"
            term.update(status="complete" if result["complete"] else "partial", output_complete=True)
        except (ValueError, KeyError, TypeError, FileNotFoundError) as exc:
            term.update(status="invalid_output", reason=str(exc))
    if not term["output_complete"]:
        if stage == "checker":
            checks["independent"] = term["status"]
        term["failed_phase"] = stage
        checks["missing_reason"] = term["reason"]
    else:
        term.update(reason=term["status"], failed_phase=None)
    for field in ("wall_ns","cpu_ns","rss_peak_bytes","memory_peak_bytes","swap_peak_bytes","overshoot_ns",
                  "events_delta","cpu_stat_delta"):
        observed.setdefault(field,None)
    if stage == "checker":
        result["verify_sha256"] = {name: sha(work/name) for name in VERIFY_INPUTS if (work/name).is_file()}
    publish(work/"terminal.json", encode(row))
    if stage == "checker":
        for name in result["verify_sha256"]:
            (work/name).unlink()
    for name, art in row["artifacts"].items():
        if art["codec"] == "gzip":
            (work/name).unlink()
    return row


def intact(jobs, rows):
    return (len({r["session_id"] for r in rows}) == 1 and
            Counter(r["job_id"] for r in rows if r["termination"]["status"] not in NON_TRIALS) ==
            Counter(j["job_id"] for j in jobs))


def retry_key(job):
    if job["stage"] == "checker":
        return ("checker", job["parent_job_id"], job["replay"])
    return job["job_id"]


class Campaign:
    def __init__(self, config, phase, lock_fd=None):
        self.config, self.phase, self.lock_fd = config, phase, lock_fd
        self.session = digest([guard.utc(), os.getpid()])
        self.root = root = Path(config["results"])
        self.path, self.rows = journal(root, "runs")
        self.log, events = journal(root, "events")
        self.header = provenance(config)
        self.protocol = freeze(root/"header.json", self.header)
        for work, row in outstanding(root, events, self.rows):
            if row.get("status")=="not_started":
                append(self.log, dict(type="not_started", phase=row["phase"], run_id=row["run_id"]))
                continue
            if "termination" not in row:
                finish(root, work, row, interrupted=True)
            verify_artifacts(root, row)
            append(self.path, row)
            self.rows.append(row)
        self.failures = defaultdict(list)
        for r in self.rows:
            require(r["protocol_sha256"] == self.protocol, "foreign journal entry")
            if r["termination"]["status"] == "infrastructure_error":
                self.failures[retry_key(r)].append(r["run_id"])
            for art in r["artifacts"].values():
                require((root/art["path"]).stat().st_size == art["bytes"], f"changed {art['path']}")
        self.last = {r["job_id"]: r for r in self.rows}
        self.debits = Counter(main=config.get("prior_cpu_seconds", 0)*NS)
        charges = {e["run_id"]:e for e in events if e["type"] in ("reserve","debit")}
        for e in charges.values():
            self.debits[e["phase"]] += e.get("cpu_ns", e.get("reserved_ns"))
        self.previous = next((r["arm"] for r in reversed(self.rows) if r["stage"]=="solver"), None)
        append(self.log, dict(type="session", phase=phase, boot=guard.read(Path("/proc/sys/kernel/random/boot_id")),
                              utc=guard.utc(), protocol=self.protocol, session_id=self.session))

    def reserve(self, seconds):
        require(seconds > 0, "positive reservation required")
        required = (seconds+self.config["guard_seconds"])*NS
        require(sum(self.debits.values())+required <= plan.CEILING*NS and
                (self.phase != "pilot" or self.debits["pilot"]+required <= plan.PILOT*NS), "CPU budget exhausted")
        require(shutil.disk_usage(self.root).free > self.config["disk_reserve_bytes"], "storage reserve exhausted")
        return required

    def execute(self, jobs, plan_id):
        for _, block in groupby(jobs, lambda j:j["block_id"]):
            block = list(block)
            prior = [self.last[j["job_id"]] for j in block if j["job_id"] in self.last]
            restart = block[0]["rq"]=="rq4" and prior and not intact(block,prior)
            if restart:
                self.reserve(plan.cost(block))
            for _, trial in groupby(block, lambda j:j["repetition"]):
                captures = [self.invoke(j,plan_id,restart=restart) for j in trial]
                for row in captures:
                    audit = self.check(row)
                    if self.phase=="pilot":
                        require(row["termination"]["status"] not in ("invalid_output","native_check_failed","native_rejected")
                                and (not audit or audit["termination"]["status"] in ("complete","partial")),
                                f"pilot stopped at {row['run_id']}")

    def check_infrastructure(self, job):
        failures = self.failures.get(retry_key(job), ())
        if len(failures) > 1:
            raise RuntimeError(f"unresolved infrastructure failure {failures[-1]}")

    def invoke(self, job, plan_id, parent=None, restart=False):
        jid = job["job_id"]
        old = self.last.get(jid)
        if old and not restart and old["termination"]["status"] not in NON_TRIALS:
            return old
        self.check_infrastructure(job)
        cfg, root, g = self.config, self.root, job["input"]
        reserved = self.reserve(job["limits"]["wall_limit_ns"]//NS)
        attempt = old["attempt"]+1 if old else 1
        rid = digest([jid, attempt])
        if (root/"attempts"/rid).exists():  # Preserve an abandoned reservation without advancing the attempt.
            rid = digest([jid, attempt, self.session])
        work = root/"attempts"/rid
        work.mkdir(parents=True)
        pg = root/"inputs"/(g.get("pg_sha256") or g["raw_sha256"])
        if parent:
            verify_artifacts(root, parent)
            output = parent["result"].get("solution_ref") or parent["result"]["cert_ref"]
            source = dict(parent["exec"], run_id=parent["run_id"], phase=parent["phase"],
                          pg_sha256=g["pg_sha256"], native_start=parent["result"].get("native_start"))
            publish(work/"audit.json", encode(dict(pg=str(pg), output=str(root/output),
                                                  exec=source, knor=g["set"]=="S2")))
            spec = audit_command(cfg["paths"], work)
            require(sha(Path(cfg["paths"]["verify"])) == self.header["binaries"]["verify"],
                    "changed verifier")
        else:
            require(sha(pg) == pg.name, "input changed")
            spec = plan.command(cfg["paths"], job["arm"], pg, work, job["series"])
        binary = self.header["binaries"][spec.get("binary",spec["solver"])]
        require(sha(Path(spec["argv"][0])) == binary, "changed executable")
        spec.update(cwd_ref=str(work.relative_to(root)), binary_sha256=binary, build_id=digest(self.header["binaries"]),
                    machine_id=digest(self.header["machine"]), harness_sha256=self.header["harness_sha256"])
        stdout = dict(oink="oink.log", checker="audit-result.json", knor="knor.out").get(spec["solver"], "result.json.part")
        checks = dict(native="unknown", independent="pending", partition_match="unknown", start_match="unknown",
                      reference_quality="published" if g.get("original_answer") else "missing",
                      adjudication="pending", checker_run_ids=[], peer_run_ids=[])
        row = dict(job, input=g.copy(), limits=job["limits"].copy(),
                   schema=SCHEMA, campaign=cfg["campaign"], protocol_sha256=self.protocol, plan_sha256=plan_id,
                   previous_arm=self.previous, realized_order=len(self.rows), session_id=self.session,
                   attempt=attempt, run_id=rid, parent_run_id=parent and parent["run_id"],
                   supersedes=old and old["run_id"], stdout=stdout, checks=checks, result={}, exec=spec)
        publish(work/"row.json", encode(row))
        sync(work.parent)
        append(self.log, dict(type="reserve", phase=self.phase, run_id=rid, cwd_ref=spec["cwd_ref"],
                              reserved_ns=reserved, utc=guard.utc()))
        request = dict(lock_fd=self.lock_fd, limits=job["limits"], parent=cfg["cgroup_parent"], stdout=stdout,
                       supervisor=sorted(os.sched_getaffinity(0)), argv=spec["argv"], env=spec["env"])
        try:
            run_guard(work, request)
        except (OSError, subprocess.TimeoutExpired) as exc:
            publish(work/"runner-error", str(exc).encode())
        observed = read_json(work/"observed.json", {})
        charge = observed.get("cpu_ns", reserved)
        self.debits[self.phase] += charge
        append(self.log, dict(type="debit", phase=self.phase, cpu_ns=charge, run_id=rid))
        self.last[jid] = row
        self.rows.append(row)
        if job["stage"]=="solver":
            self.previous = row["arm"]
            if observed:
                return row
        return self.commit(row)

    def commit(self, row):
        work = self.root/row["exec"]["cwd_ref"]
        append(self.path, finish(self.root, work, row))
        if row["termination"]["status"] == "infrastructure_error":
            self.failures[retry_key(row)].append(row["run_id"])
            self.check_infrastructure(row)
        require(row["termination"]["status"] not in NON_TRIALS, f"runner failure, inspect {work}")
        return row

    def check(self, row, replay=None):
        if "termination" not in row:
            self.reserve(self.config["check_seconds"])
            self.commit(row)
        if row["stage"]!="solver" or not row["termination"]["output_complete"]:
            return
        job = {k: row[k] for k in ("input","phase","rq","series","block_id","arm","order","repetition","warmup")}
        job.update(job_id=digest(["check", row["run_id"], replay]), parent_job_id=row["job_id"],
                   stage="checker", replay=replay,
                   limits=plan.limits(self.config["check_seconds"]))
        return self.invoke(job, row["plan_sha256"], row)


def prepare(campaign, schedule, plan_id):
    root, phase = campaign.root, campaign.phase
    cache = Path(campaign.config["cache"])
    prepared, verified = {}, set()
    work = root/phase/"staging"
    work.mkdir(exist_ok=True, parents=True)
    for game in schedule["slots"]:
        key = game["key"]
        ref = root/phase/(digest(key)+".json")
        if ref.exists():
            prepared[key] = read_json(ref)
            continue
        campaign.reserve(campaign.config["check_seconds"])
        try:
            item = inputs.extract(root, cache, game, work, verified)
        except (ValueError, KeyError, FileNotFoundError, EOFError, zipfile.BadZipFile) as exc:
            item = dict(game, prep_status="missing_input" if isinstance(exc,(FileNotFoundError,KeyError))
                        else "invalid_input", reason=str(exc))
        if item.get("prep_status") != "missing_input":
            freeze(ref, item)
        prepared[key] = item
    for job in schedule["jobs"]:
        key = job["input"]["key"]
        g = prepared[key]
        if "prep_status" not in g:
            row = campaign.invoke(dict(job, input=g), plan_id)
            g = row["result"].get("game") or dict(g, prep_status=row["termination"]["status"])
            g = dict(g, prep_id=row["run_id"])
        prepared[key] = dict(g, extra=phase=="pilot" and g.get("stratum") is None)
    games = list(prepared.values())
    if phase == "main" and "studies" not in campaign.config:
        inputs.family_panel(games)
    manifest = root/f"{phase}-prepared.json"
    if any(g.get("prep_status")=="missing_input" for g in read_json(manifest,[])):
        # Keep the old content-addressed snapshot, replace only the staging link.
        manifest.rename(root/f"{phase}-missing-{sha(manifest)}.json")
    freeze(manifest, games)
    return games
