"""Independent max-parity certificate checks on the original PG and same-run output."""
from collections import defaultdict, deque
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

from . import digest, require

VERTEX = re.compile(rb'(\d+)\s+(\d+)\s+([01])\s+(\d+(?:\s*,\s*\d+)*)'
                    rb'(?:\s+"((?:[^"\\]|\\.)*)")?\s*;')
RECORD = struct.Struct("<QB")


class MissingEvidence(Exception):
    """A retained certificate lacks the host information needed for replay."""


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
            require(match, f"invalid declaration on line {i}")
            v, q, owner = map(int, match.groups()[:3])
            edges = tuple(map(int, match[4].split(b",")))
            require(v <= bound and v < size and q < 2**64, f"range at {v}")
            if v >= len(seen):
                seen.extend(bytes(v+1-len(seen)))
            require(not seen[v], f"duplicate vertex {v}")
            seen[v] = 1
            if match[5] == b"initial":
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
    compact, level = {}, -1
    for q in sorted(priorities):
        level += 1 if level % 2 != q % 2 else 2
        compact[q] = level
    depth = [(level+1)//2, level//2+1]
    meta = dict(pg_sha256=checksum.hexdigest(), n=n, m=m, priority_count=len(priorities), priority_max=max(priorities),
                start_id=start or 0, start_source=source, depth=depth, height=[depth[0]+1, depth[1]])
    return graph, compact, meta


def exported(path):
    return gzip.open(path, "rt") if path.suffix == ".gz" else path.open()


def solution(path, graph):
    winners, strategy = {}, {}
    with exported(path) as stream:
        header = re.fullmatch(r"paritysol\s+(\d+)\s*;", stream.readline().strip())
        require(header and int(header[1]) == len(graph), "bad solution header")
        for line in stream:
            match = re.fullmatch(r"(\d+)\s+([01])(?:\s+(\d+))?\s*;", line.strip())
            require(match, "bad strategy record")
            v, p = int(match[1]), int(match[2])
            require(v in graph and v not in winners, f"duplicate or unknown vertex {v}")
            winners[v] = p
            if match[3]:
                strategy[v] = int(match[3])
    require(len(winners) == len(graph), "incomplete solution")
    for p in (0, 1):
        chosen = {}
        for v, winner in winners.items():
            if winner != p:
                continue
            _, owner, edges = graph[v]
            if owner == p:
                require(strategy.get(v) in edges, f"illegal move at {v}")
                edges = [strategy[v]]
            else:
                require(v not in strategy, f"unexpected move at {v}")
            for to in edges:
                require(winners[to] == p, f"escape {v}->{to}")
            chosen[v] = edges
        for q in {graph[v][0] for v in chosen if graph[v][0] % 2 != p}:
            check_cycles(graph, chosen, q)
    return winners


def check_cycles(graph, chosen, q):
    # Kosaraju on the threshold subgraph, including singleton self loops.
    reverse, seen, order = defaultdict(list), set(), []
    for v in chosen:
        if graph[v][0] > q or v in seen:
            continue
        stack = [v]
        while stack:
            u = stack.pop()
            if u < 0:
                order.append(~u)
            elif u not in seen:
                seen.add(u)
                stack.append(~u)
                for w in chosen[u]:
                    if graph[w][0] <= q:
                        reverse[w].append(u)
                        stack.append(w)
    while order:
        v = order.pop()
        if v not in seen:
            continue
        stack, component = [v], []
        while stack:
            u = stack.pop()
            if u in seen:
                seen.remove(u)
                component.append(u)
                stack.extend(reverse[u])
        if len(component) > 1 or v in chosen[v]:
            for u in component:
                require(graph[u][0] != q, f"losing cycle through {u} at priority {q}")


def ids(values):
    require(isinstance(values, list) and all(type(v) is int and v >= 0 for v in values)
            and values == sorted(set(values)), "invalid, unordered or duplicate IDs")
    return set(values)


def attract(graph, domain, target, p):
    require(target <= domain, "attractor target outside domain")
    if not target:
        return set()
    todo, won = deque(target), set(target)
    incoming, count = defaultdict(list), {}
    for v in domain - target:
        _, owner, edges = graph[v]
        inside = [u for u in edges if u in domain]
        require(inside, f"dead end at {v}")
        count[v] = 1 if owner == p else len(inside)
        for u in inside:
            incoming[u].append(v)
    while todo:
        for v in incoming[todo.popleft()]:
            count[v] -= 1
            if not count[v]:
                todo.append(v)
                won.add(v)
    return won


def shape(node):
    stack = [(node, False)]
    results = []
    while stack:
        node, visited = stack.pop()
        if node is None:
            results.append(dict(nodes=0, height=0, leaves=0, strahler=0))
        elif not visited:
            stack.append((node, True))
            stack.extend((c.get("node", c), False) for c in reversed(node["children"]))
        else:
            children = [results.pop() for _ in node["children"]]
            indices = [c["strahler"] for c in children]
            largest = max(indices, default=1)
            results.append(dict(nodes=1+sum(c["nodes"] for c in children),
                                height=1+max((c["height"] for c in children), default=0),
                                leaves=sum(c["leaves"] for c in children) or 1,
                                strahler=largest+(indices.count(largest) > 1)))
    return results.pop()


def blocks(k, t, h, v):
    """A V block on each side of a U child, or just one V block when k == h."""
    if v:
        return (k, t-1, h, True), (k-1, t, h-1, False)
    return (k, t, h, True), (k, t, h-1, False) if h > k else None


def children(k, t, h, v=False):
    """Lazy ordered child hosts in U or V. The two outer V blocks are identical."""
    if h == 1:
        return
    stack = [(k, t, h, v)]
    while stack:
        host = stack.pop()
        if host[2] < h:
            yield host[:3]
        elif k == 1 or host[1] == 0:
            yield max(1, k-1), host[1], h-1
        else:
            side, middle = blocks(*host)
            stack.append(side)
            if middle:
                stack.extend((middle, side))


@lru_cache(maxsize=16384)
def leaves(k, t, h, v=False):
    stack = [(k, t, h, v)]
    counts = {}
    while stack:
        host = stack[-1]
        k, t, h, v = host
        if k == 1 or not t:
            counts[host] = 1
        else:
            side, middle = blocks(*host)
            if side not in counts:
                stack.append(side)
                continue
            if middle and middle not in counts:
                stack.append(middle)
                continue
            counts[host] = 2*counts[side] + counts[middle] if middle else counts[side]
        stack.pop()
    return counts[host]


def embeds(node, host):
    stack = []
    pending, slots = iter(node["children"]), children(*host)
    end = object()
    child = next(pending, end)
    while True:
        matched = child is end
        if not matched and (sub := next(slots, None)) is not None:
            stack.append((pending, slots, child))
            pending, slots = iter(child["children"]), children(*sub)
            child = next(pending, end)
        elif stack:
            # A failed match retries the same child in the next parent slot.
            pending, slots, child = stack.pop()
            if matched:
                child = next(pending, end)
        else:
            return matched


def valid_word(word, k, t):
    if k == 1:
        # The CLI stores the chain's dummy t zero bits in the first component.
        return not any(word) or (word[0] == "0"*t and not any(word[1:]))
    left = k-1
    for i, label in enumerate(word):
        if not t:
            return word[i:] == ("0",)*left + ("",)*(len(word)-i-left)
        if label:
            if len(word)-i == left and label[0] != "0":
                return False
            left -= 1
            t -= len(label)-1
            if left < 0 or t < 0:
                return False
    return left == 0


def pm_pass(graph, domain, p, tree, depth, fixed):
    params = tree["parameters"]
    k, t = params["k"], params["t"]
    # Strahler search can initialize the unused succinct bit budget to one.
    require(1 <= k <= depth+1 and t >= 0 and params["depth"] == depth and
            params["bits"] in (0, 1) and not ids(tree["shaved"]), "PM host or initial shaving")
    if fixed:
        require((k, t) == (min(depth+1, fixed[0]), fixed[1]), "PM clipping")
    ranks = {}

    word, keys = [], []

    def visit(node):
        level = depth-len(word)
        if not level:
            if not (node["priority"] is None and not node["children"] and node["vertices"]
                    and valid_word(tuple(word), k, t)):
                raise ValueError(f"invalid PM leaf {tuple(word)}")
            rank = tuple(keys)
            for v in ids(node["vertices"]):
                require(v in domain and v not in ranks, f"invalid PM vertex {v}")
                ranks[v] = rank
            return
        if not (node["priority"] == 2*(level-1)+1-p and node["vertices"] is None
                and node["children"]):
            raise ValueError(f"bad PM prefix {tuple(word)}")
        previous = None
        for edge in node["children"]:
            label = edge["label"]
            key = label.replace("1", "2")+"1"  # 0 < end < 1
            require(set(label) <= set("01") and (previous is None or previous < key), "PM label order")
            yield edge["node"], label, key
            previous = key

    if tree["tree"] is not None:
        stack = [visit(tree["tree"])]
        while stack:
            for child, label, key in stack[-1]:
                word.append(label)
                keys.append(key)
                stack.append(visit(child))
                break
            else:
                stack.pop()
                if stack:
                    word.pop()
                    keys.pop()
    for v, rank in ranks.items():
        q, owner, edges = graph[v]
        cut = depth-(q+p)//2
        moves = [u for u in edges if u in domain]
        # Missing ranks are TOP. A finite source cannot progress to TOP.
        def good(u):
            return u in ranks and (rank[:cut] > ranks[u][:cut] if q % 2 != p
                                   else rank[:cut] >= ranks[u][:cut])
        require(moves and (any if owner == p else all)(good(u) for u in moves),
                f"PM progress at {v} on {moves[:4]}")
    return set(ranks), (k, t, depth+1)


def ad_node(graph, ambient, node, p, bound, path):
    domains, indices = {}, []

    def location():
        return path + "".join(f"/{i}" for i in indices)

    def enter(node, ambient, bound):
        if not (node["h"] == bound and bound >= 0):
            raise ValueError(f"AD level at {location()}")
        high, tail, side = (ids(node[x]) for x in "HTS")
        core = high | tail
        for child in node["children"]:
            core |= subtree(child, domains)
        if not (core and core <= ambient and not core & side):
            raise ValueError(f"AD domain at {location()}")
        for v in core:
            q, owner, edges = graph[v]
            moves = [u for u in edges if u in ambient]
            if not (q <= bound and moves and (any if owner == p else all)(u in core for u in moves)):
                raise ValueError(f"AD trap at {location()}/{v}")
        if not (high == {v for v in core if graph[v][0] == bound} and
                tail == attract(graph, core, high, p)-high):
            raise ValueError(f"AD top at {location()}")
        return core, side, core-high-tail, enumerate(node["children"])

    stack = [enter(node, ambient, bound)]
    while stack:
        core, side, rest, pending = stack[-1]
        for i, child in pending:
            indices.append(i)
            stack.append(enter(child, rest, bound-2*len(indices)))
            break
        else:
            if rest:
                raise ValueError(f"AD incomplete at {location()}")
            stack.pop()
            if not stack:
                return core, side
            rest = stack[-1][2]
            if side != attract(graph, rest, core, p)-core:
                raise ValueError(f"AD side at {location()}")
            rest -= core | side
            indices.pop()


def subtree(node, domains=None):
    # Cache descendant unions so a chain needs only one bottom-up pass.
    if domains is None:
        domains = {}
    stack = [(node, False)]
    while stack:
        current, visited = stack.pop()
        if visited:
            for child in current["children"]:
                domains[id(current)].update(domains[id(child)])
        elif id(current) not in domains:
            result = set()
            for x in "HTS":
                result.update(current[x])
            domains[id(current)] = result
            stack.append((current, True))
            stack.extend((c, False) for c in reversed(current["children"]))
    return domains[id(node)]


def certificates(graph, meta, doc, spec):
    pm = spec["solver"] == "pm"
    require(doc["schema"] == ("strahler-pm/1" if pm else "strahler-decomp/1") and
            doc["algorithm"] == spec["algorithm"], "unexpected certificate")
    fixed = (spec["k"], spec["t"]) if spec["k"] else None
    shave = spec["iter_shave"]
    remaining, winners, passes = set(graph), {}, []
    if pm:
        rounds = doc["rounds"]
        require(rounds and (shave or len(rounds) == 1), "selective PM union")
    else:
        require(doc["initial_won"] == [[], []] and (shave or not doc["shaves"]), "unexpected AD shave")
        rounds = [s["certified"] for s in doc["shaves"]] + [doc]
    for i, row in enumerate(rounds):
        if pm:
            require(row["round"] > (rounds[i-1]["round"] if i else 0), "round order")
        elif row is not doc:
            require(not row["shaves"], "nested AD shave")
        require(len(row["trees"]) == 2, "expected two players")
        additions = {}
        for p, tree in enumerate(row["trees"]):
            domain = remaining - additions.keys() if pm and shave else remaining
            host = None
            if pm:
                finite, host = pm_pass(graph, domain, p, tree, meta["depth"][p], fixed)
                occupied = tree["tree"]
                won = attract(graph, domain, finite, p) if shave else finite
                require(ids(tree["attracted"]) == won-finite, f"PM attraction round {i}")
            else:
                occupied = tree
                finite = ids(row["regions"][p])
                h = meta["height"][p]
                if tree is not None:
                    core, side = ad_node(graph, domain, tree, p, 2*(h-1)+p, str((i, p)))
                    require(not side and core == finite, "AD root")
                else:
                    require(not finite, "missing AD")
                if spec["algorithm"] != "zielonka":
                    cap = meta["n"].bit_length()-1
                    pair = fixed
                    if not pair and row is not doc:
                        if i >= len(doc.get("round_pairs", [])):
                            raise MissingEvidence(f"missing AD shave host in round {i+1}")
                        pair = doc["round_pairs"][i]
                    params = doc["parameters"][p]
                    if pair:
                        host = min(h, cap+1, pair[0]), min(cap, pair[1]), h
                    if row is doc and params and params.get("K"):
                        actual = params["K"], params["t"], params["H"]
                        require(not host or actual == host, "AD clipping")
                        host = actual
                    if host:
                        require(1 <= host[0] <= min(h, cap+1) and 0 <= host[1] <= cap
                                and host[2] == h, "AD host bounds")
                    if tree:
                        require(host and embeds(tree, host), "AD embedding")
                won = finite
                if row is not doc:
                    won = attract(graph, domain, finite, p)
                    require(ids(doc["shaves"][i]["attracted"][p]) == won, "AD shave")
            require(not additions.keys() & won, "overlapping regions")
            additions.update(dict.fromkeys(won, p))
            passes.append(dict(run_id=spec.get("run_id"), phase=spec.get("phase"),
                               round=row.get("round", i+1), subpass=p, player=p, domain=len(domain),
                               original_n=meta["n"], original_m=meta["m"], requested=fixed,
                               clipped=host[:2] != fixed if fixed and host else None,
                               domain_sha256=digest(sorted(domain)), finite=len(finite),
                               finite_sha256=digest(sorted(finite)), won_sha256=digest(sorted(won)),
                               attracted=len(won-finite), top=len(domain)-len(finite),
                               host=host, leaves=leaves(*host) if host else None, occupied=shape(occupied)))
        if not pm and row is not doc:
            unresolved = remaining-ids(row["regions"][0])-ids(row["regions"][1])
        else:
            unresolved = remaining-additions.keys()
        require(ids(row["unresolved"]) == unresolved and row["complete"] is (not unresolved),
                f"partition mismatch in round {i+1}")
        winners.update(additions)
        remaining.difference_update(additions)
    return winners, passes


def unique(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate JSON key")
    return result


def audit(pg, output, spec, directory, knor=False):
    graph, mapping, meta = read_pg(pg, knor)
    require(meta["pg_sha256"] == spec["pg_sha256"], "PG digest mismatch")
    passes = []
    if spec["solver"] == "oink":
        winners = solution(output, graph)
    else:
        with exported(output) as stream:
            doc = json.load(stream, object_pairs_hook=unique)
        require(doc["game"] == dict(vertices=len(graph), edges=meta["m"], priorities=sorted(mapping)),
                "wrong graph metadata")
        for v, (q, p, edges) in graph.items():
            graph[v] = mapping[q], p, edges
        winners, passes = certificates(graph, meta, doc, spec)
        if start := spec.get("native_start"):
            v = start["id"]
            require(v in graph and ("even", "odd", "unresolved")[winners.get(v, 2)] == start["winner"],
                    "native start disagrees with certified partition")
    (directory/"passes.json").write_text(json.dumps(passes))
    checksum = hashlib.sha256()
    with (directory/"partition").open("wb") as stream:
        for v in range(len(graph)):
            record = RECORD.pack(v, winners.get(v, 2))
            checksum.update(record)
            stream.write(record)
    return dict(complete=len(winners)==len(graph), even=len(winners)-sum(winners.values()),
                odd=sum(winners.values()), unresolved=len(graph)-len(winners),
                winner_sha256=checksum.hexdigest(), start_winner=winners.get(meta["start_id"]),
                rounds=len(passes)//2 if passes else None, host=[v["host"] for v in passes[-2:]],
                occupied=[v["occupied"] for v in passes[-2:]])


if __name__ == "__main__":
    request = json.loads(Path(sys.argv[1]).read_text())
    try:
        print(json.dumps(audit(Path(request["pg"]), Path(request["output"]), request["exec"],
                               Path.cwd(), request["knor"])))
    except (MissingEvidence, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        print(f"certificate check failed: {error}", file=sys.stderr)
        sys.exit(3 if isinstance(error, MissingEvidence) else 2)
