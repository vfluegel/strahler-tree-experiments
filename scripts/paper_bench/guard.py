"""Supervisor inside capped's scope, outside the measured leaf. Linux cgroup v2."""
import ctypes
import fcntl
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import sys
import time

CLOCK = time.monotonic_ns
CG = Path("/sys/fs/cgroup")


def utc():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return None


def numbers(path):
    return {k: int(v) for k, v in (s.split() for s in path.read_text().splitlines())}


def counters(group):
    io = {}
    for line in (read(group/"io.stat") or "").splitlines():
        for item in line.split()[1:]:
            name, value = item.split("=")
            io[name] = io.get(name, 0) + int(value)
    return dict(cpu_stat=numbers(group/"cpu.stat"), events=numbers(group/"memory.events"), io=io)


def snapshot(group):
    cpu = Path("/sys/devices/system/cpu/cpu0")
    return dict(load=os.getloadavg(), frequency=read(cpu/"cpufreq/scaling_cur_freq"),
                throttled=read(cpu/"thermal_throttle/core_throttle_count"),
                pressure={k: read(group/(k+".pressure")) for k in ("cpu", "io", "memory")},
                memory=read(Path("/proc/meminfo")).splitlines()[:4])


def save(name, value):
    path = Path(name)
    part = path.with_suffix(".part")
    with part.open("x") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    part.rename(path)
    fd = os.open(".", os.O_DIRECTORY)
    os.fsync(fd)
    os.close(fd)


def setup(limits, parent):
    scope = CG / read(Path("/proc/self/cgroup")).split("0::/")[1]
    memory = str(limits["memory_max_bytes"])
    if (scope.parent != Path(parent) or read(scope/"memory.max") != memory or
            read(scope/"pids.max") != "64" or os.sched_getaffinity(0) != {0}):
        raise RuntimeError("capped scope, affinity or limits mismatch")
    control, group = scope/"supervisor", scope/"measured"
    control.mkdir()
    group.mkdir()
    (control/"cgroup.procs").write_text(str(os.getpid()))
    available = (scope/"cgroup.controllers").read_text().split()
    wanted = {"memory", "pids"} | ({"cpu", "cpuset", "io"} & set(available))
    (scope/"cgroup.subtree_control").write_text(" ".join("+"+k for k in sorted(wanted)))
    values = {"memory.max": memory, "memory.swap.max": "0", "memory.oom.group": "1", "pids.max": "64"}
    if "cpu" in wanted:
        values["cpu.max"] = "100000 100000"
    if "cpuset" in wanted:
        values["cpuset.mems"] = read(scope/"cpuset.mems.effective")
        values["cpuset.cpus"] = "0"
    for name, value in values.items():
        (group/name).write_text(value)
        if read(group/name) != value:
            raise RuntimeError(f"cannot enforce {name}")
    if "cpuset" in wanted and read(group/"cpuset.cpus.effective") != "0":
        raise RuntimeError("CPU 0 not delegated")
    if not os.access(group/"cgroup.kill", os.W_OK) or read(group/"cgroup.procs"):
        raise RuntimeError("unusable cgroup leaf")
    ancestors = {str(a): {k: read(a/k) for k in ("memory.max", "cpu.max", "pids.max", "pids.current",
                                                 "cpuset.cpus.effective")} for a in group.parents if a.is_relative_to(CG)}
    for ancestor, settings in ancestors.items():
        cap = settings["memory.max"]
        if cap and cap != "max" and int(cap) < int(memory):
            raise RuntimeError(f"insufficient memory limit at {ancestor}")
    return group, dict(values=values, ancestors=ancestors, controllers=available, affinity=[0])


def lock_pin():
    # A user scope often lacks cpuset delegation. Prevent Lace and descendants widening the mask.
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ctypes.c_void_p
    ctx = ctypes.c_void_p(lib.seccomp_init(0x7fff0000))  # SCMP_ACT_ALLOW
    call = lib.seccomp_syscall_resolve_name(b"sched_setaffinity")
    if not ctx or call < 0 or lib.seccomp_rule_add(ctx, 0x50001, call, 0) or lib.seccomp_load(ctx):
        raise RuntimeError("cannot lock CPU affinity")
    lib.seccomp_release(ctx)


def measure(request):
    limits = request["limits"]
    group, config = setup(limits, request["parent"])
    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER
        raise RuntimeError("cannot reap descendants")
    stdout, stderr = open(request["stdout"], "xb"), open("err", "xb")
    pid = os.fork()
    if not pid:
        try:
            os.dup2(stdout.fileno(), 1)
            os.dup2(stderr.fileno(), 2)
            if "cpuset.cpus" not in config["values"]:
                lock_pin()
            os.kill(os.getpid(), signal.SIGSTOP)
            argv = request["argv"]
            os.execve(argv[0], argv, request["env"])
        except BaseException as exc:
            save("exec-error.json", dict(errno=getattr(exc, "errno", None), error=str(exc)))
            os._exit(127)
    stdout.close()
    stderr.close()
    try:
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGCHLD})
        os.sched_setaffinity(0, set(request["supervisor"]))
        if not os.WIFSTOPPED(os.waitpid(pid, os.WUNTRACED)[1]):
            raise RuntimeError("child setup failed")
        (group/"cgroup.procs").write_text(str(pid))
        if os.sched_getaffinity(pid) != {0} or read(group/"cgroup.procs") != str(pid):
            raise RuntimeError("child containment failed")
        before = counters(group)
        state = dict(cgroup=str(group), config=config, pid=pid, before=before, host=snapshot(group),
                     admitted_ns=CLOCK(), utc=utc())
        save("admission.json", state)
        start_utc, start = utc(), CLOCK()
        deadline = start+limits["wall_limit_ns"]
        os.kill(pid, signal.SIGCONT)
        rss, code, killed = 0, None, None
        while True:
            try:
                child, status, usage = os.wait4(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if child:
                rss = max(rss, usage.ru_maxrss*1024)
                if child == pid:
                    code = os.waitstatus_to_exitcode(status)
                continue
            if killed is None:
                if Path("stop").exists():
                    killed = "interrupted"
                elif CLOCK() >= deadline or numbers(group/"cpu.stat")["usage_usec"]*1000 >= limits["cpu_limit_ns"]:
                    killed = "timeout"
                if killed:
                    (group/"cgroup.kill").write_text("1")
            signal.sigtimedwait({signal.SIGCHLD}, min(.05, max(.0001, (deadline-CLOCK())/1e9)))
        end = CLOCK()
        if numbers(group/"cgroup.events")["populated"]:
            raise RuntimeError("unreaped cgroup")
        after = counters(group)
        delta = {kind: {k: v-before[kind].get(k, 0) for k, v in data.items()} for kind,data in after.items()}
        cpu, io = delta["cpu_stat"], delta["io"]
        save("observed.json", dict(start_utc=start_utc, end_utc=utc(), start_ns=start, end_ns=end,
             wall_ns=end-start, overshoot_ns=max(0,end-deadline), cpu_ns=cpu["usage_usec"]*1000,
             cpu_user_ns=cpu["user_usec"]*1000, cpu_system_ns=cpu["system_usec"]*1000,
             rss_peak_bytes=rss, memory_peak_bytes=int(read(group/"memory.peak")),
             swap_peak_bytes=int(read(group/"memory.swap.peak") or 0), read_bytes=io.get("rbytes"),
             write_bytes=io.get("wbytes"), events_delta=delta["events"], cpu_stat_delta=cpu,
             code=code, killed=killed, host=snapshot(group)))
    finally:
        if numbers(group/"cgroup.events")["populated"]:
            (group/"cgroup.kill").write_text("1")
        if not Path("admission.json").exists():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


if __name__ == "__main__":
    with open("owner", "a") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX)
        if not Path("stop").exists():
            measure(json.loads(Path("request.json").read_bytes()))
