"""Frozen input inventories. The schema-2 journals are read only."""
import bz2
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import zipfile

import gen_keiren as keiren
from . import ROOT, digest, freeze, require, sha, sync

VERTEX_FIELDS = rb'(\d+)\s+(\d+)\s+(\d+)\s+(\d+(?:\s*,\s*\d+)*)'
VERTEX = re.compile(VERTEX_FIELDS + rb'(?:\s+"((?:[^"\\]|\\.)*)")?\s*;')
J = ROOT/"jupyter-examples"
H = J/"data/kt-heatmap"
REV = "3472fb6c383ce88c64a85bbd0a4d37afa5ecc4e3"
DIR = "selection/releases/syntcomp26v2/"
NEW = {"tlsf_based/"+stem+".tlsf.ehoa" for stem in (
    "EnemeyModule Gamemodule Radarboard SPIReadSdi TwoCountersInRangeM0 Zoo0 full_arbiter "
    "ltl2dpa07 ltl2dpa11 prioritized_arbiter_unreal_pb_1_pe_").split()}
REPAIRS = {"mlsolver/games/"+name+".gm.bz2" for name in
           ("LTMucalcBinaryCountern=2", "Petrin=3_compact", "Petrin=4")} | {
    f"pgsolver/games/steadygame(1000,_1,_20,_1,_20)id={i}.gm.bz2" for i in (5, 6, 10)}
SUFFIX = re.compile(rb"timeout: WARNING: Wait\(\d+\) failed: No child processes(?:\r?\n)?\Z")


def declaration(match, bound, number=int):
    v, q, owner = map(number, match.groups()[:3])
    edges = tuple(map(number, match[4].split(b",")))
    require(v <= bound and q < 2**64 and owner <= 1, f"range at {v}")
    return v, q, owner, edges, match[5] == b"initial"


def game_info(graph, checksum, n, m, priorities, **start):
    compact, level = {}, -1
    for q in sorted(priorities):
        level += 1 if level % 2 != q % 2 else 2
        compact[q] = level
    depth = [(level+1)//2, level//2+1]
    meta = dict(pg_sha256=checksum.hexdigest(), n=n, m=m, priority_count=len(priorities), priority_max=max(priorities),
                **start, depth=depth, height=[depth[0]+1, depth[1]])
    return graph, compact, meta


def read_pg(path, knor=False, load=True):
    """The releases use dense IDs, one declaration per line and either n or n-1."""
    seen, graph, priorities, initial = bytearray(), {}, set(), []
    bound = start = None
    largest, m = -1, 0
    size = path.stat().st_size
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for i, line in enumerate(stream, 1):
            checksum.update(line)
            line = line.strip()
            if not line:
                continue
            if bound is None:
                match = re.fullmatch(rb"parity\s+(\d+)\s*;", line)
                require(match, "missing parity header")
                bound = int(match[1])
                continue
            if not seen and start is None and (match := re.fullmatch(rb"start\s+(\d+)\s*;", line)):
                start = int(match[1])
                continue
            match = VERTEX.fullmatch(line)
            require(match and match[3] in (b"0", b"1"), f"invalid declaration on line {i}")
            v, q, owner, edges, labelled = declaration(match, min(bound, size-1))
            if v >= len(seen):
                seen.extend(bytes(v+1-len(seen)))
            require(not seen[v], f"duplicate vertex {v}")
            seen[v] = 1
            if labelled:
                initial.append(v)
            priorities.add(q)
            largest = max(largest, max(edges))
            m += len(edges)
            if load:
                graph[v] = (q, owner, edges)
    n = len(seen)
    require(n and n in (bound, bound+1) and all(seen) and largest < n, "header, ID or edge mismatch")
    source = "default" if start is None else "explicit"
    if knor:
        require(len(initial) == 1 and start in (None, initial[0]), "ambiguous Knor initial vertex")
        start, source = initial[0], "initial"
    require((start or 0) < n, "missing start ID")
    return game_info(graph, checksum, n, m, priorities, start_id=start or 0, start_source=source)


def selector(repo, path, expected):
    data = subprocess.check_output(["git", "-C", repo, "show", f"{REV}:{path}"])
    require(hashlib.sha256(data).hexdigest() == expected, f"selector digest mismatch {path}")
    return list(csv.DictReader(data.decode().splitlines()))


def aliases(repo):
    old = selector(repo, DIR+"parity-v2026.csv", "98b9e0c0b61c5815338d0d4dfcfb31214428214e5d359a8d335111b623d0eb09")
    new = selector(repo, DIR+"parity.csv", "6838090e7242aa85785689de65e633acd27a8ced754a4240ca1c8bad024a3248")
    dups = selector(repo, "parity/duplicates.csv", "6b8952349123b9d9d7ee7d011ea343edd40b7c6880c6e4d4f8ff1cb0101fb0eb")
    levels = {r["path"]: r["level"] for r in dups}
    groups = defaultdict(list)
    for r in old:
        groups[r["representative"]].append(dict(r, level=levels.get(r["path"])))
    enabled = [r["pattern"] for r in new if r["enabled"] == "1"]
    require(len({r["path"] for r in old}) == len({r["v2026_filename"] for r in old}) ==
            len(old) == 484 and len(enabled) == len(groups) == 432 and set(groups) == set(enabled),
            "S2 representative mismatch")
    return groups


def syntcomp(cache, repo, root):
    groups = aliases(repo)
    audit = cache/"selection-audit.json"
    require(sha(audit) == "f7bfc77337500bad3e4c3031b15a961481e844a10a129f8182927353f224ac10",
            "wrong selection audit")
    hashes = json.loads(audit.read_bytes())["sha256"]["parity"]
    del hashes["parity/selection.json"]
    require(len(hashes) == 432 and set(hashes) == {"parity/"+Path(p).name for p in groups}, "S2 audit")
    freeze(root/"aliases.json", groups)
    fresh, games = set(), []
    with zipfile.ZipFile(cache/"parity.zip") as archive:
        counts = Counter(archive.namelist())
        for key, group in sorted(groups.items()):
            member = "parity/"+Path(key).name
            require(counts[member] == 1, f"missing or duplicate {member}")
            if all(r["sha256"] != hashes[member] for r in group):
                fresh.add(key)
            games.append(dict(set="S2", family=key.split("/")[0], key=key, member=member,
                              release="syntcomp26v2", member_bytes=archive.getinfo(member).file_size,
                              source_sha256=hashes[member], new_bytes=key in fresh,
                              group_size=len(group), aliases_ref="aliases.json"))
    require(fresh == NEW, "unexpected S2 byte changes")
    return games


def keiren_games(cache):
    with (ROOT/"keiren/results.csv").open() as stream:
        expected = {(r["archive"], r["game"]+".bz2") for r in csv.DictReader(stream)}
    with (H/"keiren-extra.jsonl").open() as stream:
        history = {(r["archive"], r["member"]): r for r in map(json.loads, stream) if r.get("type") == "game"}
    require(expected == history.keys() and len(expected) == 1037, "K history mismatch")
    references = keiren.reference_solutions(cache/"data.yaml")
    release = {f["id"]: f for f in json.loads((cache/"figshare.json").read_bytes())["files"]}
    games = []
    for name, file_id in keiren.ARCHIVES.items():
        path = cache/(name+".zip")
        info = release[file_id]
        with path.open("rb") as stream:
            require(path.stat().st_size == info["size"] and
                    hashlib.file_digest(stream, "md5").hexdigest() == info["computed_md5"], f"bad {name}")
        archive_hash = sha(path)
        with zipfile.ZipFile(path) as archive:
            for entry in keiren.game_members(archive):
                mode = entry.external_attr >> 16
                if stat.S_IFMT(mode) and not stat.S_ISREG(mode):
                    continue
                member = entry.filename
                require((name, member) in expected, f"unexpected {member}")
                with keiren.open_member(archive, entry) as stream:
                    member_hash = hashlib.file_digest(stream, "sha256").hexdigest()
                previous = history[name, member]
                answer = keiren.reference_for_game(references, member[:-4])
                games.append(dict(set="K", family=name, key=name+"/"+member, member=member,
                                  member_bytes=entry.file_size, release="6004130.v1", file_id=file_id,
                                  source_sha256=archive_hash, member_sha256=member_hash, original_answer=answer or None,
                                  historical_start=previous.get("published_start"),
                                  historical_pg=previous.get("pg_sha256")))
    require(len(games) == len(expected) and {(g["family"], g["member"]) for g in games} == expected,
            "missing or duplicate K member")
    return games


def fixtures():
    games = []
    for manifest in ("nester/compact-8-generation-provenance.json", "nester-mu/plain-manifest.json",
                     "cabp/manifest.json", "cabp/generated/manifest.json",
                     "ladder/manifest.json", "recursiveladder/manifest.json"):
        path = J/manifest
        for row in json.loads(path.read_bytes())["games"]:
            source = path.parent/row["file"]
            key = "J/"+source.relative_to(J).as_posix()
            games.append(dict(set="F", family=key.split("/")[1], key=key, release="repository",
                              member=row["file"], source_sha256=row["sha256"],
                              expected_pg=row.get("pg_sha256", row.get("gm_sha256")),
                              generated=row.get("generated", "generated/" in key or "nester" in key),
                              extension=row["file"] in ("Nester-mu-n=6.gm.bz2", "Nestern=8_compact.gm.bz2"),
                              generator_ref=manifest, manifest_sha256=sha(path)))
    require(len(games) == 33, "fixture count")
    return games


def family_panel(prepared):
    copies = []
    for g in prepared:
        if g["set"] != "K" or not re.fullmatch(r"mlsolver/games/Nestern=[1-7](_compact)?\.gm.bz2", g["member"]):
            continue
        if g["member"].endswith("=7_compact.gm.bz2") and g["prep_status"] == "ready":
            record = json.loads((J/"nester/compact-generation-provenance.json").read_bytes())["games"][0]
            require(g["pg_sha256"] == record["gm_sha256"], "compact 7 regeneration mismatch")
        copies.append(dict(g, set="F", family="nester", key="K/"+g["member"],
                           extension=g["member"].endswith("=6.gm.bz2")))
    require(len(copies) == 14, "Nester count")
    prepared.extend(copies)
    panel = defaultdict(list)
    for g in prepared:
        if g["set"] != "F" and g.get("pg_sha256"):
            panel[g["pg_sha256"]].append(g["key"])
    for g in prepared:
        if g["set"] == "F":
            g["overlaps"] = panel[g.get("pg_sha256")]


def store(root, path, key=None):
    key = key or sha(path)
    target = root/"inputs"/key
    target.parent.mkdir(exist_ok=True)
    sync(path)
    if target.exists():
        require(sha(target) == key, f"damaged input {key}")
        path.unlink()
    else:
        path.rename(target)
        sync(target.parent)
    return key


def validate(root, game, path, key=None):
    _, mapping, meta = read_pg(path, knor=game["set"] == "S2", load=False)
    require(key in (None, meta["pg_sha256"]), "PG digest mismatch")
    key = store(root, path, meta["pg_sha256"])
    raw = game.get("raw_sha256", key)
    require(game.get("historical_pg") in (None,raw), "Keiren raw PG hash mismatch")
    require(game.get("expected_pg") in (None,key), "fixture expanded hash")
    ref = "map-"+digest(mapping)+".json"
    freeze(root/ref, dict(ids="identity", priorities=mapping))
    return dict(game, **meta, raw_sha256=raw, map_ref=ref, prep_status="ready")


def counters(root, tc):
    binary = sha(tc)
    for size in range(4, 25, 4):
        argv = [str(tc), str(size)]
        part = root/"tc.part"
        with part.open("wb") as stream:
            subprocess.run(argv, stdout=stream, check=True)
        yield validate(root, dict(set="F", family="tc", key=f"tc/{size}", generated=True,
                                  generator_argv=argv, generator_sha256=binary, source_sha256=sha(part)), part)


def expand(root, game, source, work):
    part = work/"expanded.part"
    unpack = bz2.BZ2Decompressor()
    with part.open("wb") as target:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            require(not unpack.eof, "trailing compressed bytes")
            target.write(unpack.decompress(chunk))
    require(unpack.eof and not unpack.unused_data, "incomplete bzip2 stream")
    if game["member"] in REPAIRS:
        with part.open("rb") as stream:
            stream.seek(max(0, part.stat().st_size-256))
            suffix = stream.read().splitlines(keepends=True)[-1]
        if SUFFIX.fullmatch(suffix):
            raw = store(root, part)
            shutil.copyfile(root/"inputs"/raw, part)
            os.truncate(part, part.stat().st_size-len(suffix))
            game = dict(game, raw_sha256=raw, removed=suffix.decode(), repair_id=digest([raw, suffix.decode()]))
    return validate(root, game, part)


def extract(root, cache, game, work, verified=None):
    if game.get("prep_status") == "ready":
        if game["family"] == "tc":
            return game
        pg = game["pg_sha256"]
        shutil.copyfile(cache/"inputs"/pg, work/"pg.part")
        return validate(root, game, work/"pg.part", pg)
    member = game["member"]
    if game["set"] == "F":
        source = J/game["key"][2:]
        if source.suffix == ".bz2":
            require(sha(source) == game["source_sha256"], "fixture source mismatch")
            with source.open("rb") as stream:
                return expand(root, game, stream, work)
        require(game.get("expected_pg") in (None,game["source_sha256"]), "fixture source mismatch")
        return validate(root, dict(game,expected_pg=game["source_sha256"]), Path(shutil.copyfile(source, work/"pg.part")))
    name = "parity" if game["set"] == "S2" else game["family"]
    part = work/"source.part"
    with zipfile.ZipFile(cache/(name+".zip")) as archive:
        if game["set"] == "K":
            info = os.fstat(archive.fp.fileno())
            version = (info.st_dev, info.st_ino, info.st_ctime_ns, game["source_sha256"])
            if verified is None or version not in verified:
                archive.fp.seek(0)
                require(hashlib.file_digest(archive.fp, "sha256").hexdigest() == game["source_sha256"],
                        "Keiren archive hash mismatch")
                if verified is not None:
                    verified.add(version)
        with keiren.open_member(archive, archive.getinfo(member)) as stream, part.open("wb") as target:
            shutil.copyfileobj(stream, target)
    key = store(root, part)
    if game["set"] == "S2":
        require(key == game["source_sha256"], "eHOA hash mismatch")
        return dict(game, raw_sha256=key, acceptance=acceptance(root/"inputs"/key))
    require(key == game["member_sha256"], "Keiren member hash mismatch")
    with (root/"inputs"/key).open("rb") as stream:
        return expand(root, dict(game, stored_sha256=key), stream, work)


def acceptance(path):
    with path.open("rb") as stream:
        name = None
        for line in stream:
            if line.startswith(b"acc-name:"):
                name = line.partition(b":")[2].decode(errors="replace").strip()
            if line.strip() == b"--BODY--":
                return name
    return ""


def recount(cache, root):
    groups = json.loads((root/"aliases.json").read_bytes())
    original = {Path(r["path"]).stem: Path(r["v2026_filename"]).stem for rows in groups.values() for r in rows}
    host = (ROOT/"src/host_order_data.h").read_text()
    report = dict(groups=Counter(map(len, groups.values())), renamed=sum(k != v for k,v in original.items()),
                  host_order=dict(re.findall(r"HOST_ORDER_(\w+) = (\d+)", host)),
                  K=Counter(), competition={}, detectors={})
    with (ROOT/"keiren/results.csv").open() as stream:
        report["K"].update(r["outcome"] for r in csv.DictReader(stream))
    detectors = {
        "identical_games_syntcomp.txt": "d14958f30d93568d20e57a46ce99e77b25b2dc09d3c85a8128fe8f4faa4fbb07",
        "identical_games_renumbered_syntcomp.txt": "35574d0d2d3c50750daf97263a5a6d4164a8a2d6e62d17ac634c8f443f265a22",
    }
    for file, expected in detectors.items():
        if (cache/file).exists():
            require(sha(cache/file) == expected, "wrong detector attachment")
            blocks = (cache/file).read_text().strip().split("\n\n")
            names = [name.removesuffix(".pg") for block in blocks for name in block.splitlines()]
            require(len(set(names)) == len(names) and set(names) <= {n+".ehoa" for n in original.values()},
                    "duplicate or unknown detector member")
            report["detectors"][file] = dict(groups=len(blocks), members=len(names), sha256=sha(cache/file),
                                             omitted=sorted({n+".ehoa" for n in original.values()}-set(names)))
    path = cache/"SyntComp26_prelim.zip"
    if path.exists():
        require(sha(path) == "d64b3648c8109395669292cc5b386f86eaa7d2b9e1f60661fb2d8cf34cf8830b", "competition hash")
        with zipfile.ZipFile(path) as archive:
            for version in (0, 1):
                def rows(file):
                    data = archive.read(f"SyntComp26_prelim/pgReal_v{version}/{file}.csv")
                    return list(csv.DictReader(data.decode().splitlines()))
                results = rows("results")
                for i, score in enumerate(rows("sumUp")):
                    ok = [r for r in results if r["id"] == str(i) and r["statusSolve"] == "ok"
                          and r["realStatus"] in ("REALIZABLE", "UNREALIZABLE")]
                    require(len(ok) == int(score["NoSolved"]), "competition scores")
                    report["competition"][f"v{version}/{score['tool']}"] = dict(
                        published=score, solves=len(ok), wall=str(sum(Decimal(r["timeSolveWall"]) for r in ok)),
                        cpu=str(sum(Decimal(r["timeSolveCPU"]) for r in ok)),
                        missing=sorted(set(original.values())-{original.get(r["inst"],r["inst"]) for r in ok}))
    return report
