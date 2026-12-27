"""Disposable, offline protocol tests. No production solver or campaign."""
import bz2
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from paper_bench import GIB, NS, check, digest, encode, inputs, outcome, plan, report, run, sha


GAME = b'parity 2;\nstart 1;\n0 0 0 0;\n1 7 1 1;\n'
PATHS = dict(oink="/oink",pm="/pm",ad="/ad",knor="/knor")


def pool(size=90):
    return [dict(set=s,key=f"{s}/{i}",family=str(i%4),n=128+i,depth=[3,3],height=[4,3],
                 member_bytes=i,prep_status="ready",pg_sha256=str(i),source_sha256=str(i),
                 new_bytes=i<10) for s in ("K","S2") for i in range(size)]


def test_plans():
    games = pool()
    prep = plan.plan(games,"p","pilot",preparation=True)
    ready = [g for g in prep["slots"] if "stratum" in g]
    assert len(ready)==32 and 16<=len(prep["jobs"])<=26
    pilot = plan.plan(ready,"p","pilot")
    assert len(pilot["jobs"])==592 and pilot["worst_seconds"]==14400
    main = plan.plan(games,"p","main")
    assert main["counts"]=={"rq1":300*11,"rq2":180*4,"rq2-grid":576,"rq3":2400,
                            "rq4":1152,"rq4-1-0":192,"rq4-3-2":192}
    assert len({j["job_id"] for j in main["jobs"]})==len(main["jobs"])
    assert sum(j["warmup"] for j in main["jobs"])==384
    assert set(plan.plan(games,"p","main",20)["counts"])=={"rq1","rq2"}
    assert plan.rank("rq1","game","K","é")[0]==hashlib.sha256(
        (plan.SEED+"\0rq1\0game\0K\0é\0\0").encode()).hexdigest()
    a = plan.block_order("rq1",games[0],plan.RQ1,0)
    assert plan.block_order("rq1",games[0],plan.RQ1,1)==(a[1:]+a[:1])[::-1]
    assert plan.block_order("rq1",games[0],plan.RQ1,2)==a[2:]+a[:2]
    assert plan.cost(main["jobs"])==15*len(main["jobs"])
    assert len(inputs.fixtures())==33


def test_grid_alias_and_controls():
    games = pool(5)
    for g in games:
        g.update(n=4)
    schedule = plan.plan(games,"x","main")
    assert schedule["counts"]["rq2-grid"]==220
    assert sum("link" in s for s in schedule["skipped"])==20
    assert all(s["link"] in {j["job_id"] for j in schedule["jobs"]} for s in schedule["skipped"] if "link" in s)
    assert schedule["counts"]["rq4-1-0"]==192
    assert not plan.controls([dict(games[0],depth=[32767,1])],[])
    with pytest.raises(ValueError,match="oversubscribed"):
        plan.plan(pool(1250),"x","main",studies=["rq1","rq2"])


def test_frozen_commands(tmp_path):
    def command(arm,study="rq1"):
        return plan.command(PATHS,arm,"/a b.pg",tmp_path,study)
    assert command("strpm-simd")["argv"]==["/oink","--strpm-simd","-c","ratio","-w","1",
                                            "--no","-v","-o",str(tmp_path/"solution.part"),"/a b.pg"]
    for arm in plan.OINK:
        assert command(arm)["argv"][1]=="--"+arm
    assert "-c" not in command("sspm-simd")["argv"]
    assert "strpm" not in plan.RQ1
    assert command("P0")["argv"][-3:-1]==["--search=skip-chain-tab","--iter-shave"]
    for spec in (command("P0"), command("P.simd","rq4"), command("P.scalar.1.0","rq4-1-0")):
        assert spec["prefix_floors"] and "--prefix-floors" in spec["argv"]
    off = command("P.skip-chain-tab.on","rq3")
    assert not off["prefix_floors"] and "--no-prefix-floors" in off["argv"]
    assert command("P0")["env"]["STRAHLER_PM_BACKEND"]=="simd"
    assert command("A0")["env"]["STRAHLER_AD_BACKEND"]=="dirty"
    assert command("Y0")["env"]["STRAHLER_AD_BACKEND"]=="dirty"
    assert command("Z")["argv"][1]=="--algorithm=zielonka"
    for a in plan.RQ3:
        assert command(a,"rq3")["backend_request"] in ("dirty","simd")
    assert command("P.scalar.1.0","rq4-1-0")["argv"][-2]=="--repeat-fixed"
    assert command("A.2.7","rq2")["argv"][-4:-1]==["--max-host-leaves=18446744073709551615",
                                                    "--tree-k=2","--tree-t=7"]
    assert command("knor")["argv"]==["/knor","--print-game","/a b.pg"]
    assert plan.limits(60,True)["memory_max_bytes"]==4*GIB


def test_supplementary(tmp_path):
    tc = tmp_path/"tc"
    tc.write_bytes(b"#!/bin/sh\ncat <<'PG'\n"+GAME+b"PG\n")
    tc.chmod(0o755)
    counters = list(inputs.counters(tmp_path,tc))
    assert [g["generator_argv"] for g in counters] == [[str(tc),str(i)] for i in range(4,25,4)]
    for g in counters:
        assert g["generator_sha256"] == sha(tc)
        assert sha(tmp_path/"inputs"/g["pg_sha256"]) == g["source_sha256"]
    games = pool()
    fixtures = [dict(games[0],set="F",family="nester",key="K/"+name,member=name)
                for n in range(1,8) for name in (f"Nestern={n}.gm.bz2",f"Nestern={n}_compact.gm.bz2")]
    fixtures += [dict(g,prep_status="ready",pg_sha256=g["source_sha256"]) for g in inputs.fixtures()]
    games += fixtures+counters
    prep = plan.plan(games,"p","main",studies=plan.SUPPLEMENTARY,preparation=True)
    assert not prep["jobs"] and len(prep["slots"]) == 87
    schedule = plan.plan(prep["slots"],"p","main",studies=plan.SUPPLEMENTARY)
    assert schedule["counts"] == dict(release=120,nester=42,counters=30)
    assert schedule["worst_seconds"] == 14760
    rows = [dict(j,status="timeout",classification="unavailable",run_id=j["job_id"]) for j in schedule["jobs"]]
    pairs = list(report.pairs(rows,0))
    assert {(p.get("variant",p["series"]),p["left"],p["right"]):len(p["points"]) for p in pairs} == {
        ("release",*plan.RELEASE):60, **{(v,"A","Y"):7 for v in ("plain-nu","plain-mu","compact-nu")},
        **{("counters",arm,"zlk"):6 for arm in ("P0","Y0",*plan.SIMD)}}
    for pair in pairs:
        if pair["series"]=="nester":
            assert pair["counts"]==dict(both=0,ordinary_only=0,symmetric_only=0,neither=7)
            assert pair["median_wall_seconds"]==pair["median_attractors"]==dict(ordinary=None,symmetric=None,ratio=None)
    assert any(r["stage"]=="nester" and "floor(n/2)" in r["rule"] for r in schedule["ranks"])
    rq3 = plan.plan(games,"p","main",studies=["rq3"])
    expected = {j["input"]["key"] for j in rq3["jobs"] if j["input"]["set"]=="K"}
    assert {g["key"] for g in prep["slots"] if g["set"]=="K"} == expected
    for block in report.groups(schedule["jobs"],lambda j:j["block_id"]).values():
        game, series = block[0]["input"], block[0]["series"]
        if series == "nester":
            t = int(game["member"].split("=")[1][0])//2
            arms = [f"{m}.{t+1}.{t}" for m in "AY"]
            for arm in arms:
                cmd = plan.command(PATHS,arm,"pg",tmp_path,series)
                assert (cmd["host_mode"],cmd["k"],cmd["t"],cmd["backend_request"])==("fixed",t+1,t,"dirty")
                assert cmd["env"]["STRAHLER_AD_BACKEND"]=="dirty" and "STRAHLER_BACKEND_REPORT" not in cmd["env"]
                assert not any(cmd[k] for k in ("initial_shave","iter_shave","repeat_fixed","policy"))
        else:
            arms = plan.RELEASE if series=="release" else plan.RQ5
        assert [j["arm"] for j in block] == plan.block_order(series,game,arms,0)
        assert all(j["limits"] == plan.limits(15 if series=="release" else 180)
                   and not j["warmup"] and j["repetition"]==0 for j in block)
    with pytest.raises(ValueError,match="bad plan"):
        plan.plan(games,"p","main",studies=["rq1","release"])


def test_nester_pairs():
    rows = []
    for i,(times,work) in enumerate([((2,1),(2,2)), ((9,3),(8,0)), ((4,8),(0,4)),
                                     ((30,None),(20,None)), ((None,40),(None,10)), ((None,None),(None,None))]):
        game = dict(set="F",family="nester",key=str(i),member=f"Nestern={i+1}.gm.bz2")
        for arm,t,w in zip("AY",times,work):
            status = "complete" if t is not None else "partial"
            rows.append(dict(series="nester",arm=arm+".1.0",input=game,repetition=0,run_id=arm+str(i),
                             status=status,classification="verified_"+status,result=dict(attractors=w),
                             observed=dict(wall_ns=(t or 0)*NS,cpu_ns=1,memory_peak_bytes=1)))
    pair, = report.pairs(rows,0)
    assert pair["variant"]=="plain-nu"
    assert pair["counts"]==dict(both=3,ordinary_only=1,symmetric_only=1,neither=1)
    assert pair["partials"]==dict(ordinary=["4","5"],symmetric=["3","5"])
    assert pair["median_wall_seconds"]==dict(ordinary=4,symmetric=3,ratio=2)
    assert pair["median_attractors"]==dict(ordinary=2,symmetric=2,ratio=.5)
    pair, = report.pairs(rows[:-1],0)
    assert pair["partials"]==dict(ordinary=["4","5"],symmetric=["3"])
    pair, = report.pairs(rows[-1:],0)
    assert not pair["points"] and pair["partials"]==dict(ordinary=[],symmetric=["5"])


def test_supplementary_copy(tmp_path):
    source = tmp_path/"frozen"
    source.mkdir()
    path = source/"game"
    path.write_bytes(GAME)
    game = inputs.validate(source,dict(set="F",family="nester",key="K/test"),path)
    campaign = SimpleNamespace(phase="main",root=tmp_path,reserve=lambda s:None,
                               config=dict(cache=str(source),check_seconds=1,studies=["nester"]))
    copy, = run.prepare(campaign,dict(slots=[game],jobs=[]),"p")
    assert copy == game
    pg = Path("inputs")/game["pg_sha256"]
    assert not (tmp_path/pg).samefile(source/pg) and (source/pg).read_bytes()==GAME
    (source/"inputs"/"bad").write_bytes(GAME)
    with pytest.raises(ValueError,match="PG digest mismatch"):
        inputs.extract(tmp_path,source,dict(game,pg_sha256="bad"),tmp_path)


def test_handoff_evidence():
    logs = ["Solved with k = 2, t = 5", "strpm-simd exhausted representable parameters (k <= 9, t <= 7) "
            "with 12 vertices unsolved; falling back to tangle learning.", "solution verified (1 strategies)."]
    results = [outcome.dispatch("strpm-simd",log,13) for log in logs]
    assert [r["dispatch"] for r in results]==["PM-only","residual 12 of 13","unknown"]
    assert [outcome.dispatch(plan.OLD_STRPM,log,13) for log in logs] == results
    assert results[0]["final_t"]==5 and results[1]["handoff_n"]==12 and results[1]["final_k"] is None
    for solved,label in [(0,"whole game"),(1,"residual 12 of 12")]:
        log = f"Trial 0 k = 1, t = 1 solved {solved}\n"+logs[1]
        assert outcome.dispatch("strpm-simd",log,12)["dispatch"]==label
    text = ("after odd  with k=16, 5 lifts, 6 lift attempts, 9 unsolved left.\n"
            "sspm-simd exhausted its bit budget, falling back to tangle learning.")
    succinct = outcome.dispatch("sspm-simd",text,13)
    assert succinct["handoff_n"]==9 and succinct["final_k"]==16 and succinct["final_t"] is None
    rows = [dict(stage="solver",arm="strpm-simd",result=r,input={"set":"K"},classification="verified_complete") for r in results]
    summary, = report.handoffs(rows)
    assert (summary["verified_pm_only"],summary["handoffs"],summary["unknown"])==(1,1,1)


def test_repair_and_wrapped_member(tmp_path):
    game = dict(set="K",member=sorted(inputs.REPAIRS)[0])
    data = GAME+b"timeout: WARNING: Wait(42) failed: No child processes\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w") as archive:
        archive.writestr(game["member"],bz2.compress(data))
    with zipfile.ZipFile(buf) as archive:
        info = archive.infolist()[0]
        info.header_offset += 2**32
        with inputs.keiren.open_member(archive,info) as stream:
            row = inputs.expand(tmp_path,game,stream,tmp_path)
    assert row["start_id"]==1 and row["repair_id"]
    assert (tmp_path/"inputs"/row["raw_sha256"]).read_bytes()==data
    assert (tmp_path/"inputs"/row["pg_sha256"]).read_bytes()==GAME
    with pytest.raises(ValueError):
        inputs.expand(tmp_path,dict(game,member="unlisted"),io.BytesIO(bz2.compress(data)),tmp_path)
    archive = tmp_path/"test.zip"
    game.update(key="k",family="test",source_sha256=hashlib.sha256(buf.getvalue()).hexdigest(),
                member_sha256=hashlib.sha256(bz2.compress(data)).hexdigest())
    campaign = SimpleNamespace(phase="pilot",root=tmp_path,reserve=lambda s:None,
                               config=dict(cache=str(tmp_path),check_seconds=1))
    schedule = dict(slots=[game],jobs=[])
    assert run.prepare(campaign,schedule,"p")[0]["prep_status"]=="missing_input"
    archive.write_bytes(buf.getvalue())
    for key in ("source_sha256","member_sha256"):
        with pytest.raises(ValueError,match="hash mismatch"):
            inputs.extract(tmp_path,tmp_path,{**game,key:"bad"},tmp_path,set())
    assert run.prepare(campaign,schedule,"p")[0]["prep_status"]=="ready"


def test_graph_and_conversion(tmp_path):
    path = tmp_path/"pg"
    path.write_bytes(GAME)
    _, mapping, meta = inputs.read_pg(path)
    assert mapping=={0:0,7:1} and meta["height"]==[2,1]
    assert inputs.read_pg(path,load=False)==({},mapping,meta)
    for data in [b"could not open file",GAME[:-4],GAME+GAME.splitlines(keepends=True)[-1],
                 GAME.replace(b" 0;",b" 2;"),GAME.replace(b"1 7",b"3 7"),
                 GAME.replace(b"1 7 1 1;",b"2 7 1 2;"),GAME.replace(b"1 7 1 1;",b"1 7 01 1;")]:
        path.write_bytes(data)
        with pytest.raises(ValueError):
            inputs.read_pg(path)
    path.write_bytes(GAME.replace(b"1 7 1 1;",b'1 7 1 1 "initial";'))
    assert inputs.read_pg(path,True)[2]["start_id"]==1
    row = dict(stage="conversion",input=dict(set="S2",acceptance="parity max even"),stdout="knor.out",checks={},result={})
    (tmp_path/"knor.out").write_text("diagnostic")
    (tmp_path/"observed.json").write_text('{"code":0}')
    assert run.finish(tmp_path,tmp_path,row)["termination"]["status"]=="malformed_pg"
    assert outcome.classify({"code":0},"","conversion",acceptance="Buchi")["status"]=="unsupported_acceptance"
    for codes,status in [((1,2,3),"malformed_ehoa"), (range(100,104),"unsupported_acceptance"),
                         ((200,201,202,44,255),"semantic_rejected")]:
        for code in codes:
            assert outcome.classify({"code":code},"","conversion","knor","parity max even")["status"]==status


def test_verifier_inputs_keep_only_hashes(tmp_path):
    work = tmp_path/"attempt"
    work.mkdir()
    (work/"verify.pg").write_bytes(GAME)
    (work/"verify.sol").write_text("paritysol 2;\n0 0 0;\n1 1 1;\n")
    hashes = {name: sha(work/name) for name in ("verify.pg", "verify.sol")}
    (work/"observed.json").write_text('{"code":0}')
    (work/"partition").write_bytes(check.RECORD.pack(0,0)+check.RECORD.pack(1,1))
    (work/"passes.json").write_text("[]")
    (work/"audit-result.json").write_bytes(encode(dict(complete=True, winner_sha256=sha(work/"partition"))))
    row = dict(stage="checker", input=dict(n=2), stdout="audit-result.json", checks={}, result={})
    run.finish(tmp_path,work,row)
    saved = json.loads((work/"terminal.json").read_bytes())
    assert saved["checks"]["independent"] == "passed"
    assert saved["result"]["verify_sha256"] == hashes
    for name, key in hashes.items():
        assert name not in saved["artifacts"] and not (work/name).exists()
        assert not list((tmp_path/"objects").glob(key+"*"))
    run.verify_artifacts(tmp_path,saved)


def test_strategy_and_thresholds(tmp_path):
    path = tmp_path/"sol"
    path.write_text("paritysol 2;\n0 0 1;\n1 0;\n")
    g = {0:(2,0,(1,)),1:(1,1,(0,))}
    assert check.solution(path,g)=={0:0,1:0}
    with pytest.raises(ValueError,match="losing cycle"):
        check.solution(path,{**g,1:(1,1,(0,1))})
    with pytest.raises(ValueError,match="illegal"):
        check.solution(path,{**g,0:(2,0,(0,))})
    for last,error in [("1 1 1;","escape"),("0 1;","duplicate"),("","incomplete")]:
        path.write_text("paritysol 2;\n0 0;\n"+last)
        with pytest.raises(ValueError,match=error):
            check.solution(path,{0:(0,1,(1,)),1:(1,1,(1,))})


def test_partitions(tmp_path):
    for i, vector in enumerate([(0,1),(1,0),(2,1)]):
        (tmp_path/str(i)).write_bytes(b"".join(check.RECORD.pack(v,p) for v,p in enumerate(vector)))
    a,b,c = [dict(partition_ref=str(i)) for i in range(3)]
    assert report.difference(tmp_path,a,b)["vertex"]==0
    assert report.difference(tmp_path,a,c) is None


def test_pm_and_ad(tmp_path):
    pg = ROOT/"tests/games/otj22-fig1.gm"
    for arm, name in [("P0","pmdot"),("Z","adot_zielonka")]:
        spec = plan.command(PATHS,arm,pg,tmp_path,"rq1")
        spec["pg_sha256"] = sha(pg)
        doc = json.loads((ROOT/f"tests/golden/json_pg2{name}.json").read_bytes())
        if arm=="P0":
            # The golden uses original priorities, the campaign requests compact.
            for row in doc["rounds"]:
                for item in row["trees"]:
                    node = item["tree"]
                    while node and node["children"]:
                        node["priority"]-=2
                        node = node["children"][0]["node"]
        path = tmp_path/"proof"
        path.write_bytes(encode(doc))
        assert check.audit(pg,path,spec,tmp_path)["even"]==10
        with pytest.raises(ValueError,match="native start"):
            check.audit(pg,path,dict(spec,native_start=dict(id=1,winner="odd")),tmp_path)
        if arm=="P0":
            doc["rounds"][0]["trees"][0]["attracted"]=[]
        else:
            doc["trees"][0]["children"][0]["S"]=[]
        path.write_bytes(encode(doc))
        with pytest.raises(ValueError):
            check.audit(pg,path,spec,tmp_path)


def test_deep_certificates():
    depth = 50_000
    graph = {0:(0,0,(1,)), 1:(0,0,(1,))}
    domain = set(graph)
    shape = dict(nodes=depth+1,height=depth+1,leaves=1,strahler=1)
    assert next(check.children(2,depth,2)) == (1,0,1)

    pm = pm_leaf = dict(priority=None,vertices=[0,1],children=[])
    for level in range(1,depth+1):
        edge = dict(label="0" if level == 1 else "",node=pm)
        pm = dict(priority=2*level-1,vertices=None,children=[edge])
    tree = dict(tree=pm,parameters=dict(k=2,t=1,bits=0,depth=depth),shaved=[])
    finite, host = check.pm_pass(graph,domain,0,tree,depth,(2,1))
    assert finite == domain
    assert check.leaves(*host) == 6*depth-3
    assert check.shape(pm) == shape
    pm_leaf["vertices"] = [0,2]
    with pytest.raises(ValueError,match="invalid PM vertex 2"):
        check.pm_pass(graph,domain,0,tree,depth,(2,1))

    ad = ad_leaf = dict(h=0,H=[0,1],T=[],S=[],children=[])
    for level in range(1,depth+1):
        ad = dict(h=2*level,H=[],T=[],S=[],children=[ad])
    assert check.ad_node(graph,domain,ad,0,2*depth,"root") == (domain,set())
    assert check.embeds(ad,host)
    assert check.shape(ad) == shape
    ad_leaf["h"] = 2
    with pytest.raises(ValueError) as error:
        check.ad_node(graph,domain,ad,0,2*depth,"root")
    assert str(error.value) == "AD level at root" + "/0"*depth


def test_prefix_top_chain_clipping():
    leaf = dict(priority=None,vertices=[0],children=[])
    tree = dict(tree=leaf,parameters=dict(k=1,t=0,bits=0,depth=0),shaved=[],attracted=[])
    g = {0:(0,0,(0,))}
    assert check.pm_pass(g,{0},0,tree,0,(2,0))[0]=={0}
    with pytest.raises(ValueError,match="progress"):
        check.pm_pass({0:(0,1,(1,)),1:(1,1,(1,))},{0,1},0,tree,0,None)
    with pytest.raises(ValueError,match="invalid PM vertex"):
        check.pm_pass(g,set(),0,tree,0,None)
    assert check.valid_word(("0","",""),2,0)
    assert not check.valid_word(("","0"),2,0)
    assert not check.valid_word(("1",),2,1)
    assert check.leaves(2,1,2)==3 and check.leaves(3,0,3)==1
    assert not check.embeds(dict(children=[dict(children=[])]*2),(1,0,2))


def test_outcomes_and_journal(tmp_path):
    for obs,err,expected in [({"code":-9},"","crash"),({"code":0,"killed":"timeout"},"","timeout"),
            ({"code":-9,"events_delta":{"oom_kill":1}},"","oom"),({"code":3},"line 2","invalid_input"),
            ({},"","infrastructure_error")]:
        assert outcome.classify(obs,err,"solver")["status"]==expected
    assert outcome.classify({"code":255},"parsing error: bad PG","solver","oink")["status"]=="invalid_input"
    assert outcome.classify({"code":255},"verification error: bad","solver","oink")["status"]=="native_rejected"
    for code,err in [(3,"failed to allocate the graph edges"), (4,"Failed to allocate memory"),
                     (4,"Use --adaptive-t, --tree-k, --kary, a larger --max-host-leaves")]:
        assert outcome.classify({"code":code},err,"solver","ad")["status"]=="resource_refused"
    for code in (2,255):
        assert outcome.classify({"code":code},"","checker")["status"]=="independent_check_failed"
    assert outcome.classify({"code":3},"","checker")["status"]=="unsupported"
    term = outcome.classify({"code":-11},"","conversion",acceptance="Buchi")
    assert term["status"]=="crash" and term["signal"]==11
    path = tmp_path/"runs.jsonl"
    path.write_bytes(b'{"id":1}\n{"torn"')
    new,rows = run.journal(tmp_path,"runs")
    assert rows==[dict(id=1)] and new!=path
    with pytest.raises(ValueError,match="torn"):
        run.append(path,{"id":2})
    run.append(new,{"id":2})
    assert run.journal(tmp_path,"runs")[1]==[dict(id=1),dict(id=2)]
    assert path.read_bytes().endswith(b'{"torn"')
    with pytest.raises(ValueError,match="permanent"):
        run.validate_config(Path("/tmp"),{})


@pytest.fixture
def solver(tmp_path,monkeypatch):
    fake = tmp_path/"fake solver"
    fake.write_text("""#!/usr/bin/python3
import pathlib,sys
arm = sys.argv[1]
if arm == "audit.json":
    import hashlib,json,os,struct
    request = json.loads(pathlib.Path(arm).read_bytes())
    assert pathlib.Path(request["output"]).is_file()
    records = b"".join(struct.pack("<QB",v,v) for v in (0,1))
    pathlib.Path("partition").write_bytes(records)
    pathlib.Path("passes.json").write_text("[]")
    print(json.dumps(dict(complete=True,even=1,odd=1,start_winner=1,
                          winner_sha256=hashlib.sha256(records).hexdigest())),flush=True)
    os.execl(sys.argv[2],sys.argv[2],request["pg"],request["output"])
if arm in ("--tl","--bsspm"):
    print("List of solvers:" if arm=="--tl" else "parsing took 1 sec.")
    sys.exit(0 if arm=="--tl" else 255)
assert pathlib.Path(sys.argv[-1]).is_file()
print("parity game with 2 nodes and 2 edges.")
if arm=="--strpm-simd":
    assert sys.argv[2:4]==["-c","ratio"]
    print("Solved with k = 2, t = 1")
print("solving took 0.000123 sec.")
print("solution verified (2 strategies).")
if arm!="--npp": pathlib.Path(sys.argv[sys.argv.index("-o")+1]).write_text("paritysol 2;\\n0 0 0;\\n1 1 1;\\n")
""")
    fake.chmod(0o755)
    invocations = []
    def fixture_guard(work, request):
        invocations.append(request["argv"][1])
        assert request["limits"]==plan.limits(15)
        with (work/request["stdout"]).open("wb") as out,(work/"err").open("wb") as err:
            result = subprocess.run(request["argv"],cwd=work,env=request["env"],stdin=subprocess.DEVNULL,
                                    stdout=out,stderr=err,timeout=3)
        (work/"observed.json").write_bytes(encode(dict(code=result.returncode,wall_ns=1000000,cpu_ns=100000,
                                                        memory_peak_bytes=2048,events_delta={})))
    monkeypatch.setattr(run,"run_guard",fixture_guard)
    monkeypatch.setattr(run,"CAPPED",fake)
    paths = dict.fromkeys(PATHS,str(fake))
    verify = tmp_path/"verify"
    verify.write_text("#!/bin/sh\ntest -s \"$1\" && test -s \"$2\"\n")
    verify.chmod(0o755)
    paths.update(checker=str(fake),verify=str(verify))
    cfg = dict(paths=paths,results=str(tmp_path),campaign="test",disk_reserve_bytes=1,guard_seconds=1,
               check_seconds=15,cgroup_parent="/nonexistent",
               commits=dict(library="a"*40,knor="9910afe5c31c4595381965ed3236762dd7653609",
                            upstream="b"*40,oink="c"*40))
    path = tmp_path/"part"
    path.write_bytes(GAME)
    g = inputs.validate(tmp_path,dict(set="K",key="test",family="test",original_answer="false"),path)
    job = plan.job("p","main","rq1",g,"strpm-simd",0,15)
    job.update(order=0,previous_arm=None)
    return cfg,job,invocations


def test_changed_priority(solver,tmp_path):
    cfg, job, calls = solver
    runner = run.Campaign(cfg,"main")
    pg = tmp_path/"inputs"/job["input"]["pg_sha256"]
    pg.write_bytes(GAME.replace(b"1 7", b"1 6"))
    with pytest.raises(ValueError,match="input changed"):
        runner.invoke(job,"p")
    assert not calls
    proof = tmp_path/"solution"
    proof.write_text("paritysol 2;\n0 0 0;\n1 0;\n")
    with pytest.raises(ValueError,match="PG digest"):
        check.audit(pg,proof,dict(solver="oink",pg_sha256=pg.name),tmp_path)


def test_frozen_results(tmp_path,monkeypatch):
    from paper_bench.__main__ import main
    config = tmp_path/"cfg"
    (tmp_path/"FROZEN").touch()
    monkeypatch.setattr(run,"validate_config",lambda *_:None)
    for studies in ({},dict(studies=["nester"])):
        config.write_bytes(encode(dict(results=str(tmp_path),cache="",benchmarks="",paths={},**studies)))
        for action in ("inventory","plan","prepare","pilot","main","resume","check"):
            monkeypatch.setattr(sys,"argv",["bench",str(config),action])
            with pytest.raises(ValueError,match="FROZEN"):
                main()
            assert not (tmp_path/"lock").exists()
    for action in ("tables","handoffs"):
        monkeypatch.setattr(sys,"argv",["bench",str(config),action])
        main()


def test_table_version(tmp_path,monkeypatch):
    before,_ = report.generate(tmp_path,"main")
    monkeypatch.setattr(report,"REPORT_VERSION",report.REPORT_VERSION+1)
    after,_ = report.generate(tmp_path,"main")
    assert before != after and (before/"summary.json").read_bytes()==(after/"summary.json").read_bytes()


def test_uncommitted_handoff(tmp_path,solver,monkeypatch,capsys):
    from paper_bench.__main__ import main
    cfg, job, _ = solver
    before, _ = report.generate(tmp_path,"main")
    row = run.Campaign(cfg,"main").invoke(job,"p")
    work = tmp_path/row["exec"]["cwd_ref"]
    (work/"oink.log").write_text("1 vertices unsolved; falling back to tangle learning.")
    config = tmp_path/"cfg"
    config.write_bytes(encode(dict(cfg,benchmarks="",cache="")))
    monkeypatch.setattr(run,"validate_config",lambda *_:None)
    monkeypatch.setattr(sys,"argv",["bench",str(config),"handoffs"])
    with pytest.raises(ValueError,match="uncommitted"):
        main()
    counts = json.loads(capsys.readouterr().out)
    assert counts["residual_tl"]==counts["uncommitted"]==1
    sys.argv[-1] = "tables"
    with pytest.raises(ValueError,match="uncommitted"):
        main()
    tables = Path(capsys.readouterr().out.strip())
    summary = run.read_json(tables/"summary.json")
    assert tables!=before and summary["handoffs"]==[counts] and summary["uncommitted"]==1
    assert not (tables/"points.jsonl").read_bytes()
    assert not (tmp_path/"runs.jsonl").exists()
    run.Campaign(cfg,"main")
    sys.argv[-1] = "handoffs"
    main()
    assert json.loads(capsys.readouterr().out)["attempts"]==1


def test_preflight(solver,tmp_path):
    cfg, job, _ = solver
    run.preflight(cfg["paths"],[job,job],tmp_path)
    for arm in ("tl","npp"):
        with pytest.raises(ValueError,match="preflight"):
            run.preflight(cfg["paths"],[job,dict(job,arm=arm)],tmp_path)


def test_nester_preflight(solver,tmp_path):
    cfg, job, _ = solver
    ad = tmp_path/"ad"
    cfg["paths"]["ad"] = str(ad)
    script = """#!/bin/sh
test "$STRAHLER_AD_BACKEND" = dirty && test "$STRAHLER_BACKEND_REPORT" = 1 || exit 1
echo '{}'
echo 'start: vertex=0 winner=even' >&2
echo 'result=complete' >&2
echo 'AD symmetric recursive rank check: 64 vertices' >&2
"""
    reach = "echo 'AD reach avx2: 1 snapshots, 8 sweeps, 0 queue switches, 62 dirty visits' >&2\n"
    ad.write_text(script+reach)
    ad.chmod(0o755)
    jobs = [dict(job,series="nester",arm=a+".1.0") for a in "AY"]
    run.preflight(cfg["paths"],jobs,tmp_path)
    fused = script+reach.replace("62 dirty","0 dirty")
    ad.write_text(fused)
    with pytest.raises(ValueError,match="dirty backend"):
        run.preflight(cfg["paths"],jobs,tmp_path)
    ad.write_text(fused+reach)
    with pytest.raises(ValueError,match="preflight Y.*dirty backend"):
        run.preflight(cfg["paths"],jobs,tmp_path)


def test_release_binary(solver,tmp_path):
    cfg, job, _ = solver
    old = tmp_path/"oink-v010"
    old.write_text(Path(cfg["paths"]["oink"]).read_text().replace(
        'assert sys.argv[2:4]==["-c","ratio"]', 'assert sys.argv[2:6]==["-w","1","--no","-v"]'))
    old.chmod(0o755)
    cfg["paths"]["oink_v010"] = str(old)
    jobs = plan.plan([dict(job["input"],key=str(i)) for i in range(60)],"p","main",studies=["release"])["jobs"][:2]
    run.preflight(cfg["paths"],jobs,tmp_path)
    runner = run.Campaign(cfg,"main")
    runner.execute(jobs,"p")
    rows = report.joined(tmp_path,"main")
    assert all(report.success(r) and r["result"]["dispatch"]=="PM-only" for r in rows)
    assert {r["arm"]:r["exec"]["binary_sha256"] for r in rows} == {
        plan.OLD_STRPM:sha(old), "strpm-simd":sha(Path(cfg["paths"]["oink"]))}
    pair, = report.pairs(rows,0)
    assert pair["counts"]=={"both":1}


def test_fake_solver_resume_and_tables(tmp_path,solver):
    cfg,job,invocations = solver
    fake = Path(cfg["paths"]["oink"])
    runner = run.Campaign(cfg,"main")
    assert runner.header["scope_oom_policy"]=="continue"
    row = runner.invoke(job,"p")
    assert "artifacts" not in row and not (tmp_path/"objects").exists()
    runner = run.Campaign(cfg,"main")
    row, = runner.rows
    assert row["termination"]["status"]=="complete" and row["result"]["timing_parts_ns"]["solving"]==123000
    events = run.journal(tmp_path,"events")[1]
    charges = {e["run_id"]:e["cpu_ns"] for e in events if e["type"]=="debit"}
    assert charges[row["run_id"]] and runner.debits["main"]==sum(charges.values())
    with pytest.raises(ValueError,match="positive"):
        runner.reserve(0)
    assert runner.invoke(job,"p")==row
    runner.check(row)
    runner.check(row)
    assert invocations==["--strpm-simd","audit.json"]
    audit = runner.rows[-1]
    assert audit["exec"]["argv"] == [cfg["paths"]["checker"], "audit.json", cfg["paths"]["verify"]]
    assert audit["checks"]["independent"] == "passed"
    assert len(run.journal(tmp_path,"runs")[1])==2
    assert report.joined(tmp_path,"pilot")==[]
    merged, = report.joined(tmp_path,"main")
    assert merged["classification"]=="verified_complete" and merged["checks"]["start_match"]=="agree"
    tables,summary = report.generate(tmp_path,"main")
    assert summary["handoffs"][0]["verified_pm_only"]==1
    assert report.generate(tmp_path,"main")== (tables,summary)
    assert len((tables/"points.jsonl").read_text().splitlines())==1
    fake.write_text("# changed")
    with pytest.raises(ValueError,match="changed"):
        run.Campaign(cfg,"main")


def test_round_and_coverage(solver,tmp_path):
    cfg,job,called = solver
    missing = dict(job["input"],key="lost",prep_status="missing_input")
    schedule = plan.plan([job["input"],dict(job["input"],key="next"),missing],"p","main",studies=["rq1","rq2"])
    (tmp_path/"main-plan.json").write_bytes(encode(schedule))
    first = {j["arm"]:j for j in schedule["jobs"] if j["input"]["key"]=="test" and report.first(j)}
    run.Campaign(cfg,"main").execute([first[a] for a in (*plan.SIMD,"bsspm")],"p")
    assert called==["--strpm-simd","--sspm-simd","--bsspm","audit.json","audit.json"]
    tables,summary = report.generate(tmp_path,"main")
    assert sum(c["route_unknown"] for c in summary["handoffs"])==1
    counts = {r["arm"]:r for r in map(json.loads,(tables/"coverage.jsonl").read_text().splitlines()) if r["group"]=="all"}
    assert counts["strpm-simd"]["classes"]==dict(verified_complete=1,pending=1,unprepared=1)
    assert counts["P.upper"]["classes"]==dict(pending=2,unprepared=1)
    assert counts["sspm-simd"]["verified"]==1 and counts["bsspm"]["statuses"]["crash"]==1
    assert sum(c["verified_pm_only"] for c in summary["handoffs"])==1
    pair, = [p for p in map(json.loads,(tables/"pairs.jsonl").read_text().splitlines())
             if (p["left"],p["right"])==plan.SIMD]
    assert pair["counts"]=={"both":1} and "log_wall_ns" in pair["points"][0]


def test_no_prepared_slots(tmp_path):
    games = [dict(g,prep_status="invalid_input") for g in pool(1)]
    (tmp_path/"main-plan.json").write_bytes(encode(plan.plan(games,"p","main",studies=["rq1","rq2"])))
    tables,_ = report.generate(tmp_path,"main")
    rows = [r for r in map(json.loads,(tables/"coverage.jsonl").read_text().splitlines()) if r["group"]=="all"]
    assert len(rows)==2*(len(plan.RQ1)+4) and all(r["classes"]=={"unprepared":1} for r in rows)


def test_split_block(solver,tmp_path,monkeypatch):
    cfg,job,_ = solver
    command = plan.command
    monkeypatch.setattr(plan,"command",lambda paths,arm,*args: command(paths,"zlk",*args))
    jobs = [dict(plan.job("p","main","rq4",job["input"],arm,rep,15),order=2*rep+i)
            for rep in range(4) for i,arm in enumerate(("P.scalar","P.simd"))]
    (tmp_path/"main-plan.json").write_bytes(encode(dict(jobs=jobs)))
    original = run.Campaign(cfg,"main")
    original.execute(jobs[:3],"p")
    trial = original.last[jobs[2]["job_id"]]["run_id"]
    partial = run.Campaign(cfg,"main")
    partial.check(partial.invoke(jobs[0],"p",restart=True))
    tables,summary = report.generate(tmp_path,"main")
    assert summary["split_blocks"]==[jobs[0]["block_id"]] and not (tables/"repeats.jsonl").read_bytes()
    runner = run.Campaign(cfg,"main")
    runner.execute(jobs,"p")
    attempts = [r for r in runner.rows if r["stage"]=="solver" and r["session_id"]==runner.session]
    assert [r["order"] for r in attempts]==list(range(8)) and attempts[0]["warmup"] and attempts[0]["supersedes"]
    tables,summary = report.generate(tmp_path,"main")
    pair = json.loads((tables/"repeats.jsonl").read_text())["points"][0]
    assert "log_wall_ns" in pair and set(pair["runs"])=={r["run_id"] for r in attempts[2:]}
    assert trial in (tables/"points.jsonl").read_text() and trial in (tables/"coverage.jsonl").read_text()


def test_decision_rules():
    rows = []
    for i in range(10):
        for rep in range(3):
            rows.append(dict(input=dict(set="K",key=str(i)),series="pilot",arm="Z",rq="pilot",
                             warmup=False,repetition=rep,run_id=str((i,rep)),status="complete",
                             classification="verified_complete",observed=dict(wall_ns=NS)))
    assert not report.pilot(rows)["diagnose"]
    assert digest(report.pilot(rows))==digest(json.loads(encode(report.pilot(rows))))
    rows[0]["observed"]["wall_ns"]=16*NS
    assert report.pilot(rows)["diagnose"]
    rows[3]["observed"]["wall_ns"]=20*NS
    assert report.pilot(rows)["recommended_seconds"]==20
    assert not report.first(dict(repetition=0,rq="rq4",warmup=True))


@pytest.fixture
def reservation(tmp_path,solver):
    cfg, job, _ = solver
    runner = run.Campaign(cfg,"main")
    rid = digest([job["job_id"],1])
    work = tmp_path/"attempts"/rid
    work.mkdir(parents=True)
    row = dict(job,run_id=rid,attempt=1,supersedes=None,session_id=runner.session,protocol_sha256=runner.protocol,
               stdout="oink.log",exec=dict(solver="oink",k=None,t=None),checks=dict(checker_run_ids=[]),result={})
    (tmp_path/"main-plan.json").write_bytes(encode(dict(jobs=[job])))
    (work/"row.json").write_bytes(encode(row))
    (work/"request.json").write_bytes(encode(dict(limits=job["limits"])))
    run.append(tmp_path/"events.jsonl",dict(type="reserve",phase="main",run_id=rid,
                                            cwd_ref=str(work.relative_to(tmp_path)),reserved_ns=NS))
    return work


def test_recovery_before_guard(tmp_path,solver,reservation):
    cfg, job, calls = solver
    _, summary = report.generate(tmp_path,"main")
    assert not summary["handoffs"] and summary["statuses"]=={"pending":1}
    for _ in range(2):
        runner = run.Campaign(cfg,"main")
        assert not runner.rows and runner.debits["main"]==NS
        assert not report.joined(tmp_path,"main",captures=True)
    assert sum(e["type"]=="not_started" for e in run.journal(tmp_path,"events")[1])==1
    row = runner.invoke(job,"p")
    assert row["attempt"]==1 and row["run_id"]!=reservation.name and calls==["--strpm-simd"]


def test_leaf_oom(solver,reservation):
    cfg, _, _ = solver
    (reservation/"observed.json").write_bytes(encode(dict(code=-9,events_delta={"oom_kill":1})))
    row, = run.Campaign(cfg,"main").rows
    assert row["termination"]["status"]=="oom" and row["termination"]["oom_kill"]


def test_infrastructure_error_leaves_slot_pending(tmp_path,solver,reservation):
    cfg, job, _ = solver
    (reservation/"observed.json").write_bytes(encode(dict(wall_ns=None)))
    runner = run.Campaign(cfg,"main")
    row, = runner.rows
    assert row["termination"]["status"]=="infrastructure_error"
    tables, _ = report.generate(tmp_path,"main")
    coverage = json.loads((tables/"coverage.jsonl").read_text().splitlines()[0])
    assert coverage["statuses"]=={"pending":1}
    assert coverage["par2"] is None
    runner.execute([job],"p")
    original, retry, _ = run.journal(tmp_path,"runs")[1]
    assert original==row and retry["supersedes"]==row["run_id"] and retry["attempt"]==2
    assert retry["termination"]["status"]=="complete"
    assert report.generate(tmp_path,"main")[1]["statuses"]=={"verified_complete":1}


def test_second_infrastructure_error_stops(tmp_path,solver,reservation):
    cfg, job, calls = solver
    observed = encode(dict(wall_ns=None))
    (reservation/"observed.json").write_bytes(observed)
    runner = run.Campaign(cfg,"main")
    retry = runner.invoke(job,"p")
    (tmp_path/retry["exec"]["cwd_ref"]/"observed.json").write_bytes(observed)
    with pytest.raises(RuntimeError,match="unresolved infrastructure failure"):
        runner.check(retry)
    with pytest.raises(RuntimeError,match="unresolved infrastructure failure"):
        run.Campaign(cfg,"main").invoke(job,"p")
    assert calls==["--strpm-simd"]
    assert [r["termination"]["status"] for r in run.journal(tmp_path,"runs")[1]]==["infrastructure_error"]*2


def test_checker_retry_limit_survives_rq4_restart(tmp_path,solver,monkeypatch):
    cfg, job, _ = solver
    jobs = [dict(plan.job("p","main","rq4",job["input"],job["arm"],rep,15),order=rep)
            for rep in range(2)]
    fixture_guard = run.run_guard
    def solver_only(work, request):
        if request["stdout"] != "audit-result.json":
            fixture_guard(work, request)
    monkeypatch.setattr(run,"run_guard",solver_only)

    with pytest.raises(ValueError,match="runner failure"):
        run.Campaign(cfg,"main").execute(jobs,"p")
    for _ in range(2):
        with pytest.raises(RuntimeError,match="unresolved infrastructure failure"):
            run.Campaign(cfg,"main").execute(jobs,"p")
    checks = [r for r in run.journal(tmp_path,"runs")[1] if r["stage"]=="checker"]
    assert [r["termination"]["status"] for r in checks]==["infrastructure_error"]*2
    assert checks[0]["parent_run_id"]!=checks[1]["parent_run_id"]


def test_first_measured_trial_after_interruption(tmp_path,solver,reservation):
    cfg, job, _ = solver
    (reservation/"admission.json").write_bytes(encode(dict(cgroup=cfg["cgroup_parent"],config={})))
    runner = run.Campaign(cfg,"main")
    assert report.generate(tmp_path,"main")[1]["statuses"]=={"pending":1}
    runner.execute([job],"p")
    interrupted, retry, _ = run.journal(tmp_path,"runs")[1]
    assert interrupted["termination"]["status"]=="interrupted" and interrupted["observed"]["wall_ns"] is None
    tables, summary = report.generate(tmp_path,"main")
    assert summary["handoffs"][0]["attempts"]==2
    coverage = json.loads((tables/"coverage.jsonl").read_text().splitlines()[0])
    assert coverage["verified"]==1 and coverage["run_ids"]==[retry["run_id"]]
    assert "strpm-simd 1/1" in (tables/"rq1-K.svg").read_text()


def test_vanished_group_with_live_supervisor(tmp_path):
    def wait(timeout):
        raise subprocess.TimeoutExpired("supervisor",timeout)
    with pytest.raises(RuntimeError,match="incomplete teardown"):
        run.reap(tmp_path,SimpleNamespace(wait=wait),dict(cgroup=tmp_path/"gone"),time.monotonic_ns()+NS)
    assert not (tmp_path/"reaped.json").exists()


@pytest.mark.parametrize("file,contents,empty",[
    ("cgroup.events","populated 0\n",True), ("cgroup.events","populated 1\n",False),
    (None,None,True), ("other","",False),
    ("cgroup.procs","",True), ("cgroup.procs","123\n",False)])
def test_watchdog_reap(tmp_path,solver,reservation,file,contents,empty):
    cfg, job, _ = solver
    group = tmp_path/"measured"
    if file:
        group.mkdir()
        (group/file).write_text(contents)
    admission = dict(cgroup=str(group),config={})
    (reservation/"admission.json").write_bytes(encode(admission))
    (reservation/"watchdog.json").write_bytes(encode(dict(killed="timeout",outer_watchdog=True)))
    pg = tmp_path/"inputs"/job["input"]["pg_sha256"]
    spec = plan.command(cfg["paths"],job["arm"],pg,reservation,job["series"])
    with subprocess.Popen(spec["argv"],cwd=reservation,env=spec["env"]) as proc:
        if empty:
            run.reap(reservation,proc,admission,time.monotonic_ns()+3*NS)
            assert proc.returncode==0
        else:
            assert proc.wait(timeout=3)==0
            with pytest.raises(RuntimeError,match="incomplete teardown"):
                run.reap(reservation,proc,admission,time.monotonic_ns()+NS//20)
    assert (reservation/"reaped.json").exists() == empty
    assert (reservation/"teardown-incomplete.json").exists() == (not empty)
    row, = run.Campaign(cfg,"main").rows
    assert row["observed"]["teardown_incomplete"] == (not empty)
    assert row["observed"]["wall_ns"] is None
    tables, _ = report.generate(tmp_path,"main")
    coverage = json.loads((tables/"coverage.jsonl").read_text().splitlines()[0])
    assert coverage["statuses"]=={"timeout":1}
    assert coverage["par2"]==2*job["limits"]["wall_limit_ns"]/NS
    assert "strpm-simd 0/1" in (tables/"rq1-K.svg").read_text()


@pytest.mark.parametrize("conversion,leaf,cap", [(False,2,"2304M"), (True,4,"4352M")])
def test_guard_scope_limit(tmp_path,monkeypatch,conversion,leaf,cap):
    limits = plan.limits(15,conversion)
    assert limits["memory_max_bytes"]==leaf*GIB
    assert limits["scope_memory_max_bytes"]==leaf*GIB+256*1024**2
    def fake_popen(argv,**kwargs):
        assert argv[:-2]==["systemd-run","--user","--scope","-q","--slice=experiments.slice",
                           "-p",f"MemoryMax={cap}","-p","TasksMax=64","-p","OOMPolicy=continue",
                           "nice","-n","19","taskset","-c","0"]
        return SimpleNamespace(wait=lambda timeout: 0)
    monkeypatch.setattr(subprocess,"Popen",fake_popen)
    run.run_guard(tmp_path,dict(limits=limits,lock_fd=0))


@pytest.mark.parametrize("controllers", ["cpu memory pids", "cpuset cpu io memory pids"])
def test_guard_optional_cpuset(tmp_path,monkeypatch,controllers):
    from paper_bench import guard
    scope = tmp_path/"scope"
    scope.mkdir()
    limits = plan.limits(1)
    (scope/"memory.max").write_text(str(limits["scope_memory_max_bytes"]))
    (scope/"pids.max").write_text("64")
    (scope/"cgroup.controllers").write_text(controllers)
    if "cpuset" in controllers:
        (scope/"cpuset.mems.effective").write_text("0-1")

    read = guard.read
    effective = scope/"measured"/"cpuset.cpus.effective"
    reads = set()

    def fake_read(path):
        reads.add(path)
        if path == Path("/proc/self/cgroup"):
            return "0::/scope"
        if path == effective and "cpuset" in controllers:
            return "0"
        return read(path)

    monkeypatch.setattr(guard,"CG",tmp_path)
    monkeypatch.setattr(guard,"read",fake_read)
    monkeypatch.setattr(os,"sched_getaffinity",lambda pid: {0})
    monkeypatch.setattr(os,"access",lambda path,mode: path == scope/"measured"/"cgroup.kill")
    group, config = guard.setup(limits,tmp_path)
    assert read(group/"memory.max")==str(limits["memory_max_bytes"])
    assert read(scope/"cgroup.subtree_control").split() == ["+"+k for k in sorted(controllers.split())]
    assert (effective in reads) == ("cpuset" in controllers)
    if "cpuset" in controllers:
        assert read(group/"cpuset.cpus") == "0"
        assert read(group/"cpuset.mems") == "0-1"
        assert "cpuset" not in config
    else:
        assert not list(group.glob("cpuset.*"))
        assert config["cpuset"] == "unavailable"


def test_packed_request_limits_and_cap_failure():
    from paper_bench import guard
    with pytest.raises(RuntimeError,match="scope"):
        guard.setup(plan.limits(1),"/not-delegated")
    result = outcome.dispatch("strpm-simd","k <= 9, t <= 7",10)
    assert result["dispatch"]=="unknown"
    term = outcome.classify(dict(code=-9,events_delta={"oom_kill":1},killed="timeout"),"","solver")
    assert term["deadline_hit"] and term["oom_kill"]


def test_local_frozen_selector():
    repo = Path.home()/"GIT-repos/benchmarks"
    if not repo.is_dir():
        pytest.skip("local frozen benchmark clone absent")
    aliases = inputs.aliases(repo)
    assert len(aliases)==432 and sum(map(len,aliases.values()))==484
    assert inputs.NEW<=aliases.keys()


def test_full_quotas_and_budget():
    panels = [g for g in pool(1037) if g["set"]=="K" or int(g["key"][3:]) < 432]
    family = [dict(g,set="F",key=f"F/{i}",family="ladder" if i<18 else "nester",extension=i>=44)
              for i,g in enumerate(panels[:47])]
    main = plan.plan(panels+family,"x","main")
    # Frozen before adding supplementary studies, including every ordered job and ID.
    assert digest(main)=="d0aaabdf1d3d58eb8cbe96c8a1148e785c66e454910ea7fee12e8e47665a80a5"
    assert main["counts"]["rq1"]==17479 and main["counts"]["rq2"]==5876
    assert main["counts"]["rq5"]==235 and main["counts"]["rq5-fixed"]==108
    assert main["worst_seconds"]==538380
    assert dict(reason="budget",series="rq5-extension") in main["skipped"]
    assert plan.plan(panels,"x","main",20)["worst_seconds"]==538695
    only = plan.plan(family,"x","main",studies=["rq5"])
    assert only["counts"]["rq5-extension"]==6


def test_plan_only_reference_import(tmp_path,capsys):
    from paper_bench.__main__ import show_plan
    schedule = plan.plan(pool(1),"x","main",studies=["rq1"])
    show_plan(dict(paths=PATHS),tmp_path,schedule,digest(schedule))
    header,*jobs = map(json.loads,capsys.readouterr().out.splitlines())
    assert len(jobs)==header["counts"]["rq1"]==66
    assert all(j["exec"]["argv"] and j["limits"]["workers"]==1 for j in jobs)
    assert not list(tmp_path.iterdir())
    schema = json.loads((ROOT/"scripts/paper_bench/run.schema.json").read_bytes())
    assert schema["properties"]["schema"]["const"]==run.SCHEMA


def test_backend_stats(tmp_path):
    row = dict(input=dict(n=2),arm="P0",exec=dict(solver="pm"),result={},termination=dict(status="timeout"))
    outcome.native(row,tmp_path,tmp_path/"stdout","PM strahler backend simd\neven: lifts=3 attempts=4")
    assert row["result"]["backend_counts"]==dict(simd=1)
    assert row["result"]["partial_stream"] and row["result"]["lifts"]==3
    outcome.native(row,tmp_path,tmp_path/"stdout","lifting: attractors=15")
    assert row["result"]["attractors"]==15


def test_nondeterministic_process_settings():
    code = """from paper_bench import plan,digest
games=[dict(set='K', family=str(i%4), key=str(i), n=4, depth=[2,2], height=[3,3],
            prep_status='ready',pg_sha256=str(i)) for i in range(24)]
print(digest(plan.plan(games,'protocol','main')))
"""
    def schedule(seed,locale):
        env = dict(os.environ,PYTHONHASHSEED=seed,LC_ALL=locale,PYTHONPATH=str(ROOT/"scripts"))
        return subprocess.check_output([sys.executable,"-c",code],env=env,timeout=3)
    assert schedule("1","C")==schedule("17","C.UTF-8")


def test_conversion_union_keeps_preparation_only(tmp_path):
    archive = tmp_path/"parity.zip"
    data = b"HOA: v1\nacc-name: parity max even 1\n--BODY--\n--END--\n"
    with zipfile.ZipFile(archive,"w") as stream:
        stream.writestr("parity/test.ehoa",data)
    g = dict(set="S2",key="extra",source_sha256=hashlib.sha256(data).hexdigest(),
             member="parity/test.ehoa",stratum=None)
    def converted(job,plan_id):
        assert job["input"]["acceptance"]=="parity max even 1"
        return dict(run_id="converted",result=dict(game=dict(job["input"],prep_status="ready")))
    campaign = SimpleNamespace(phase="pilot",config={"cache":str(tmp_path),"check_seconds":1},root=tmp_path,
                               reserve=lambda _s:None,invoke=converted)
    prepared = run.prepare(campaign,dict(slots=[g],jobs=[dict(input=g)]),"test")
    assert prepared[0]["extra"]
    assert plan.plan(prepared,"protocol","pilot")["jobs"]==[]


def test_audit_fixed_ad_and_truncated_stream(tmp_path):
    pg = tmp_path/"tiny.pg"
    pg.write_bytes(b"parity 0;\n0 0 0 0;\n")
    spec = plan.command(PATHS,"A.2.7",pg,tmp_path,"rq2")
    spec["pg_sha256"] = sha(pg)
    doc = dict(schema="strahler-decomp/1",algorithm="lifting",initial_won=[[],[]],
               game=dict(vertices=1,edges=1,priorities=[0]),complete=True,regions=[[0],[]],
               unresolved=[],trees=[dict(h=0,H=[0],T=[],S=[],children=[]),None],
               shaves=[],parameters=[dict(H=1,K=1,t=0)]*2)
    export = tmp_path/"result.json"
    export.write_bytes(encode(doc))
    assert check.audit(pg,export,spec,tmp_path)["host"]==[(1,0,1)]*2
    doc["parameters"][0]["K"]=2
    export.write_bytes(encode(doc))
    with pytest.raises(ValueError,match="clipping"):
        check.audit(pg,export,spec,tmp_path)
    export.write_bytes(encode(doc)[:-1])
    with pytest.raises(json.JSONDecodeError):
        check.audit(pg,export,spec,tmp_path)
