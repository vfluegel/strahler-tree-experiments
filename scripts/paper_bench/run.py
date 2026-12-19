"""One writer. Every reserve has exactly one durable terminal record before advancing."""
from collections import Counter
import gzip
from itertools import groupby
import json
import os
from pathlib import Path
import platform
import resource
import shutil
import signal
import re
import subprocess
import sys
import time
import tempfile
import zipfile

from . import GIB, HERE, NS, ROOT, digest, encode, freeze, publish, require, sha, sync
from . import check, guard, inputs, outcome, plan
from .outcome import read_json

CAPPED = Path.home()/".local/bin/capped"
SCHEMA = "strahler-bench/1"


def journal(root, name, phase=None):
    """Continue torn tails in a new segment. No byte of a prior file is edited."""
    paths = sorted(root.glob(name+"*.jsonl"))
    active = root/(name+".jsonl")
    records = []
    for path in sorted(paths, key=lambda p: (p != active, p.name)):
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
    require(set(paths) == {"ad", "pm", "knor", "oink", "checker"}, "expected five executable paths")
    binaries = {name: sha(Path(path)) for name,path in paths.items()}
    for key in ("library", "knor", "oink", "upstream"):
        require(re.fullmatch("[0-9a-f]{40}", config["commits"][key]), f"full {key} commit required")
    require(config["commits"]["knor"] == "9910afe5c31c4595381965ed3236762dd7653609", "Knor commit")
    harness = {p.name: sha(p) for p in [*HERE.glob("*.py"), HERE.parent/"gen_keiren.py"]}
    attachments = {}
    for name in config.get("build_records", []):
        source = Path(name).expanduser()
        key = sha(source)
        publish(Path(config["results"])/"builds"/key, source.read_bytes())
        attachments[name] = key
    return dict(schema=SCHEMA, protocol=config, machine=machine, binaries=binaries, capped=sha(CAPPED),
                build_records=attachments,
                harness_sha256=digest(harness), commits=config["commits"],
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


def preflight(paths, jobs, root, launcher=()):
    """Exercise each distinct solver argv/environment on the same tiny PG."""
    pg = ROOT/"tests/games/split_winners.pg"
    meta = check.read_pg(pg, load=False)[2]
    seen = set()
    with tempfile.TemporaryDirectory(dir=root) as directory:
        work = Path(directory)
        for arm, series in dict.fromkeys((j["arm"], j["series"]) for j in jobs):
            spec = plan.command(paths, arm, pg, work, series)
            argv = [*launcher, "env", "-i", *(f"{k}={v}" for k,v in spec["env"].items()), *spec["argv"]]
            if tuple(argv) in seen:
                continue
            seen.add(tuple(argv))
            proof = work/"solution.part"
            proof.unlink(missing_ok=True)
            stdout = work/"stdout"
            with stdout.open("wb") as out:
                proc = subprocess.run(argv, cwd=work, stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.PIPE, timeout=8, text=True)
            term = outcome.classify({"code":proc.returncode}, "", "solver", spec["solver"])
            row = dict(input=meta, arm=arm, exec=spec, result={}, checks={}, termination=term)
            outcome.native(row, work, stdout, proc.stderr)
            require(term["output_complete"], f"preflight {arm}: {term['status']} {proc.stderr}")
            spec["native_start"] = row["result"].get("native_start")
            audit = check.audit(pg, proof if arm in plan.OINK else stdout, spec, work)
            require(audit["complete"] and row["result"]["complete"], f"preflight {arm}: incomplete solution")
            if arm in plan.SIMD:
                print(arm, row["result"]["dispatch"])
    print(f"Preflight passed: {len(seen)} verified command vectors on {pg.name}")


def run_guard(work, request):
    publish(work/"request.json", encode(request))
    cap = request["limits"]["memory_max_bytes"]//GIB
    argv = [str(CAPPED), "-m", f"{cap}G", "-t", "64", "taskset", "-c", "0",
            sys.executable, str(HERE/"guard.py")]
    with (work/"supervisor.log").open("xb") as log:
        proc = subprocess.Popen(argv, cwd=work, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=log, start_new_session=True, pass_fds=(request["lock_fd"],))
        try:
            proc.wait(timeout=30+request["limits"]["wall_limit_ns"]/NS)
        except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
            killed = "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "interrupted"
            admission = read_json(work/"admission.json")
            publish(work/"watchdog.json", encode(dict(killed=killed, outer_watchdog=killed=="timeout")))
            try:
                if admission:
                    (Path(admission["cgroup"]).parent/"cgroup.kill").write_text("1")
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired as drain:
                raise RuntimeError(f"scope still running at {work}") from drain
            publish(work/"reaped.json", encode(time.monotonic_ns()))
            raise


def controller_ns():
    stats = resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time_ns()+round((stats.ru_utime+stats.ru_stime)*NS)


def verify_artifacts(root, row):
    for art in row["artifacts"].values():
        path = root/art["path"]
        require(path.stat().st_size == art["bytes"] and sha(path) == art["sha256"], f"corrupt {path}")


def artifacts(root, work, hashes):
    result = {}
    for path in sorted(work.iterdir()):
        if path.name in ("terminal.json", "terminal.json.part"):
            continue
        sync(path)
        key, size = hashes.get(path.name) or sha(path), path.stat().st_size
        name, codec = path.name, "raw"
        if name in ("solution.part", "result.json.part", "err", "oink.log", "partition",
                    "passes.json"):
            codec = "gzip" if name != "partition" else "raw"
            target = root/"objects"/(key+(".gz" if codec == "gzip" else ""))
            target.parent.mkdir(exist_ok=True)
            if not target.exists():
                if codec == "raw":
                    os.link(path, target)
                else:
                    part = target.with_suffix(".part")
                    with path.open("rb") as source, part.open("wb") as file:
                        with gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0) as compressed:
                            shutil.copyfileobj(source, compressed)
                    sync(part)
                    part.rename(target)
                sync(target.parent)
            path = target
        result[name] = dict(path=str(path.relative_to(root)), sha256=sha(path) if codec == "gzip" else key, bytes=path.stat().st_size,
                            raw_sha256=key, raw_bytes=size, codec=codec)
    sync(work)
    return result


def reconcile(root, events, rows, path):
    done = {r["run_id"] for r in rows}
    require(len(done) == len(rows), "duplicate terminal run")
    for event in events:
        if event["type"] != "reserve" or event["run_id"] in done:
            continue
        work = root/event["cwd_ref"]
        row = read_json(work/"terminal.json")
        if row is None:
            # The global lock excludes a live guard, even after controller exit.
            row = finish(root, work, read_json(work/"row.json"), interrupted=True)
        require(row["run_id"] == event["run_id"], "attempt identity mismatch")
        verify_artifacts(root, row)
        append(path, row)
        rows.append(row)


def finish(root, work, row, interrupted=False):
    stage, g, checks = row["stage"], row["input"], row["checks"]
    for field in ("release","source_sha256","raw_sha256","pg_sha256","prep_id","prep_status",
                  "repair_id","aliases_ref","map_ref","stratum","selection_rank","n","m",
                  "priority_count","priority_max","start_id"):
        g.setdefault(field,None)
    observed = read_json(work/"observed.json", {})
    admission = read_json(work/"admission.json")
    if admission:
        row["limits"].update(cgroup=admission["cgroup"], verified=admission["config"],
                             config_sha256=digest(admission["config"]))
    if not observed and interrupted:
        observed["killed"] = "interrupted"
    observed.update(read_json(work/"watchdog.json", {}))
    if admission and (reaped := read_json(work/"reaped.json")):
        observed["overshoot_ns"] = max(0, reaped-admission["admitted_ns"]-row["limits"]["wall_limit_ns"])
    observed.update(read_json(work/"exec-error.json", {}))
    observed["watchdog_fired"] = observed.get("killed") == "timeout"
    err = (work/"err").read_text(errors="replace") if (work/"err").exists() else ""
    solver = row.get("exec", {}).get("solver")
    diagnostic = (work/"oink.log").read_text(errors="replace") if solver == "oink" and observed.get("code") == 255 else ""
    term = outcome.classify(observed, diagnostic, stage, solver)
    result = row["result"]
    row.update(observed=observed, termination=term)
    stdout = work/row["stdout"]
    if stage == "solver":
        outcome.native(row, work, stdout, err)
        for field in ("complete","even","odd","unresolved","start_winner","winner_sha256",
                      "partition_ref","rounds","removals","host","occupied","passes_ref"):
            result.setdefault(field,None)
        result["stats_ref"] = str((work/"err").relative_to(root))
        ref = "solution_ref" if row["exec"]["solver"] == "oink" else "cert_ref"
        result[ref] = str(((work/"solution.part") if ref == "solution_ref" else stdout).relative_to(root))
    elif stage == "conversion":
        result.update(acceptance=g["acceptance"], stdout_sha256=sha(stdout) if stdout.exists() else None)
        outcome.conversion(g, term)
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
            require(sha(work/"partition") == result["winner_sha256"] and
                    (work/"partition").stat().st_size == 9*g["n"], "partition size or digest")
            result.update(partition_ref=str((work/"partition").relative_to(root)),
                          passes_ref=str((work/"passes.json").relative_to(root)))
            checks["independent"] = "passed"
            term.update(status="complete" if result["complete"] else "partial", output_complete=True)
        except (ValueError, KeyError, TypeError, FileNotFoundError) as exc:
            term.update(status="invalid_output", reason=str(exc))
    if not term["output_complete"]:
        term["failed_phase"] = stage
        checks["missing_reason"] = term["reason"]
    else:
        term.update(reason=term["status"], failed_phase=None)
    for field in ("start_utc","end_utc","start_ns","end_ns","wall_ns","cpu_ns","cpu_user_ns",
                  "cpu_system_ns","overshoot_ns","rss_peak_bytes","memory_peak_bytes","read_bytes",
                  "write_bytes","events_delta","cpu_stat_delta"):
        observed.setdefault(field,None)
    row["artifacts"] = artifacts(root, work, {row["stdout"]:result.get("stdout_sha256")})
    for field in ("solution_ref","cert_ref","stats_ref","partition_ref","passes_ref"):
        if result.get(field):
            result[field] = row["artifacts"].get(Path(result[field]).name, {}).get("path")
    publish(work/"terminal.json", encode(row))
    for name, art in row["artifacts"].items():
        if art["codec"] == "gzip":
            (work/name).unlink()
    return row


class Campaign:
    def __init__(self, config, phase, lock_fd=None):
        self.config, self.phase, self.lock_fd = config, phase, lock_fd
        self.session = digest([guard.utc(), os.getpid()])
        self.pending = None
        self.root = root = Path(config["results"])
        self.start = controller_ns()
        self.path, self.rows = journal(root, "runs")
        self.log, events = journal(root, "events")
        self.header = provenance(config)
        self.protocol = freeze(root/"header.json", self.header)
        reconcile(root, events, self.rows, self.path)
        for r in self.rows:
            require(r["protocol_sha256"] == self.protocol, "foreign journal entry")
            for art in r["artifacts"].values():
                require((root/art["path"]).stat().st_size == art["bytes"], f"changed {art['path']}")
        self.attempts = Counter(r["job_id"] for r in self.rows)
        self.last = {r["job_id"]: r for r in self.rows}
        self.debits = Counter()
        charged = set()
        for e in events:
            if e["type"] == "debit":
                self.debits[e["phase"]] += e["cpu_ns"]
                charged.add(e["run_id"])
        for e in events:
            if e["type"] == "reserve" and e["run_id"] not in charged:
                self.debits[e["phase"]] += e["reserved_ns"]
        self.debits["main"] += config.get("prior_cpu_seconds", 0)*NS
        self.previous = next((r["arm"] for r in reversed(self.rows) if r["stage"]=="solver"), None)
        append(self.log, dict(type="session", phase=phase, boot=guard.read(Path("/proc/sys/kernel/random/boot_id")),
                              utc=guard.utc(), protocol=self.protocol, session_id=self.session))

    def debit(self, minimum=0):
        now = controller_ns()
        amount = max(minimum, now-self.start)
        self.debits[self.phase] += amount
        append(self.log, dict(type="debit", phase=self.phase, cpu_ns=amount, run_id=self.pending or self.session))
        self.start, self.pending = now, None

    def reserve(self, seconds):
        require(seconds > 0, "positive reservation required")
        self.debit()
        required = (seconds+self.config["guard_seconds"])*NS
        require(sum(self.debits.values())+required <= plan.CEILING*NS and
                (self.phase != "pilot" or self.debits["pilot"]+required <= plan.PILOT*NS), "CPU budget exhausted")
        require(shutil.disk_usage(self.root).free > self.config["disk_reserve_bytes"], "storage reserve exhausted")
        return required

    def execute(self, jobs, plan_id):
        for _, block in groupby(jobs, lambda j:j["block_id"]):
            block = list(block)
            prior = [self.last[j["job_id"]] for j in block if j["job_id"] in self.last]
            restart = block[0]["rq"]=="rq4" and prior and (
                len(prior)<len(block) or any(r["termination"]["status"]=="interrupted" for r in prior))
            if restart:
                self.reserve(plan.cost(block))
            for _, trial in groupby(block, lambda j:j["repetition"]):
                captures = [self.invoke(j,plan_id,restart=restart) for j in trial]
                for row in captures:
                    audit = self.check(row)
                    if self.phase=="pilot":
                        require(row["termination"]["status"] not in ("invalid_output","native_check_failed")
                                and (not audit or audit["termination"]["status"] in ("complete","partial")),
                                f"pilot stopped at {row['run_id']}")

    def invoke(self, job, plan_id, parent=None, restart=False):
        jid = job["job_id"]
        old = self.last.get(jid)
        if old and old["termination"]["status"] != "interrupted":
            require(old["termination"]["status"] != "infrastructure_error",
                    f"unresolved infrastructure failure {old['run_id']}")
            if not restart:
                return old
        cfg, root, g = self.config, self.root, job["input"]
        reserved = self.reserve(job["limits"]["wall_limit_ns"]//NS)
        attempt = self.attempts[jid]+1
        rid = digest([jid, attempt])
        work = root/"attempts"/rid
        work.mkdir(parents=True, exist_ok=True)
        pg = root/"inputs"/(g.get("pg_sha256") or g["raw_sha256"])
        require(pg.is_file(), f"missing input {pg}")
        if job["stage"]=="conversion":
            require(sha(pg) == pg.name, "input changed")
        if parent:
            verify_artifacts(root, parent)
            output = parent["result"].get("solution_ref") or parent["result"]["cert_ref"]
            source = dict(parent["exec"], run_id=parent["run_id"], phase=parent["phase"],
                          native_start=parent["result"].get("native_start"))
            publish(work/"audit.json", encode(dict(pg=str(pg), output=str(root/output),
                                                  exec=source, knor=g["set"]=="S2")))
            spec = dict(solver="checker", algorithm="audit", argv=[cfg["paths"]["checker"], "-m",
                        "paper_bench.check", str(work/"audit.json")], env=dict(PATH="/usr/bin:/bin",
                        LC_ALL="C", PYTHONPATH=str(HERE.parent), PYTHONDONTWRITEBYTECODE="1", TMPDIR=str(work)))
        else:
            spec = plan.command(cfg["paths"], job["arm"], pg, work, job["series"])
        binary = self.header["binaries"][spec["solver"]]
        require(sha(Path(spec["argv"][0])) == binary, "changed executable")
        spec.update(cwd_ref=str(work.relative_to(root)), binary_sha256=binary, build_id=digest(self.header["binaries"]),
                    machine_id=digest(self.header["machine"]), harness_sha256=self.header["harness_sha256"])
        stdout = dict(oink="oink.log", checker="audit-result.json", knor="knor.out").get(spec["solver"], "result.json.part")
        checks = dict(native="unknown", independent="pending", partition_match="unknown", start_match="unknown",
                      reference_quality="published" if g.get("original_answer") else "missing",
                      adjudication="pending", checker_run_ids=[], peer_run_ids=[], audit_ref=None,
                      first_difference_ref=None, missing_reason=None)
        row = dict(job, input=g.copy(), limits=job["limits"].copy(),
                   schema=SCHEMA, campaign=cfg["campaign"], protocol_sha256=self.protocol, plan_sha256=plan_id,
                   previous_arm=self.previous, realized_order=len(self.rows), session_id=self.session,
                   attempt=attempt, run_id=rid, parent_run_id=parent and parent["run_id"],
                   supersedes=old and old["run_id"], stdout=stdout, checks=checks, result={}, exec=spec)
        # No reservation can refer to this attempt yet.
        (work/"row.json").write_bytes(encode(row))
        sync(work/"row.json")
        sync(work.parent)
        self.pending = rid
        append(self.log, dict(type="reserve", phase=self.phase, run_id=rid, cwd_ref=spec["cwd_ref"],
                              reserved_ns=reserved, utc=guard.utc()))
        request = dict(lock_fd=self.lock_fd, limits=job["limits"], parent=cfg["cgroup_parent"], supervisor=sorted(os.sched_getaffinity(0)),
                       stdout=stdout, argv=spec["argv"], env=spec["env"])
        try:
            run_guard(work, request)
        except (OSError, subprocess.TimeoutExpired) as exc:
            publish(work/"runner-error", str(exc).encode())
        observed = read_json(work/"observed.json", {})
        self.debit(observed.get("cpu_ns") or reserved)
        self.last[jid] = row
        self.attempts[jid] += 1
        self.rows.append(row)
        if job["stage"]=="solver":
            self.previous = row["arm"]
            if observed:
                return row
        self.commit(row)
        return row

    def commit(self, row):
        work = self.root/row["exec"]["cwd_ref"]
        finish(self.root, work, row)
        append(self.path, row)
        if row["termination"]["status"] in ("interrupted","infrastructure_error"):
            raise RuntimeError(f"runner failure, inspect {work}")

    def check(self, row, replay=None):
        if row["stage"] != "solver":
            return
        if "termination" not in row:
            self.reserve(self.config["check_seconds"])
            self.commit(row)
        if not row["termination"]["output_complete"]:
            return
        job = {k: row[k] for k in ("input","phase","rq","series","block_id","arm","order","repetition","warmup")}
        job.update(job_id=digest(["check", row["run_id"], replay]), stage="checker", replay=replay,
                   limits=plan.limits(self.config["check_seconds"]))
        return self.invoke(job, row["plan_sha256"], row)


def prepare(campaign, schedule, plan_id):
    root, phase = campaign.root, campaign.phase
    cache = Path(campaign.config["cache"])
    prepared, verified = {}, set()
    for game in schedule["slots"]:
        key = game["key"]
        ref = root/phase/(digest(key)+".json")
        if ref.exists():
            prepared[key] = read_json(ref)
            continue
        campaign.reserve(campaign.config["check_seconds"])
        work = root/phase/"staging"
        work.mkdir(exist_ok=True, parents=True)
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
        if "prep_status" in g:
            continue
        row = campaign.invoke(dict(job, input=g), plan_id)
        result = row["result"].get("game") or dict(g, prep_status=row["termination"]["status"])
        prepared[key] = dict(result, prep_id=row["run_id"], extra=phase=="pilot" and g.get("stratum") is None)
    games = list(prepared.values())
    if phase == "main":
        inputs.family_panel(games)
    manifest = root/f"{phase}-prepared.json"
    if manifest.exists() and not (root/f"{phase}-plan.json").exists() and any(
            g.get("prep_status")=="missing_input" for g in read_json(manifest)):
        # Keep the old content-addressed snapshot, replace only the staging link.
        manifest.rename(root/f"{phase}-missing-{sha(manifest)}.json")
    freeze(manifest, games)
    return games
