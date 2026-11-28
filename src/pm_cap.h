/* Experimental fixed-host prefix probes. SPDX-License-Identifier: Apache-2.0 */
#ifndef PM_CAP_H
#define PM_CAP_H 1

/* Private to pm_lift.c; include after LiftWork and priority_index.
 * A prefix bucket is an optimistic parity game, with implicit P-winning and
 * counter-winning sinks. All edges in the active game are accounted for. */

typedef struct {
  size_t *storage, *vertices, *pos, *bad;
  int *signature;
  PMMeasure anchor;
  STRPMVector packed_anchor;
  size_t members, epoch;
  int cutoff;
  bool valid, watched, no_jump, ordered;
} CapCache;

typedef struct {
  LiftWork *work;
  size_t *storage;
  unsigned char *flags;
  size_t n, members;
  size_t *vertices, *queue, *degree, *bad, *remaining;
  unsigned char *bucket, *candidate, *reached, *won;
  int cutoff;
  size_t interval, base, last;
  size_t probes, productive, jumps, root_probes, root_jumps;
  size_t finite_jumps, top_jumps, alloc_failures;
  size_t edge_visits;
  size_t *safe;
  CapCache *cache;
  size_t slots, epoch, head;
  size_t *recency, *stamp, *older, *newer;
  size_t hits, rebuilds, skipped, bucket_scans, refresh_vertices;
  size_t maintenance_edges, index_updates, signature_tests, trap_scans;
  size_t admissions, bypasses, trap_updates, trap_rebuilds;
  bool cache_enabled, reuse_traps, adaptive, journal_active;
  bool enabled, include_root, root_only, budget_refused, base_scratch_failed;
} CapWork;

static bool cap_top(LiftWork const *work, size_t const v) {
  if (work->packed != nullptr) {
    STRPMVector const *m = work->packed + v;
    return m->count != 0 && m->levels[0] == UINT16_MAX;
  }
  return work->result->measure[v].top;
}

static int cap_compare(LiftWork const *work, size_t const v, size_t const w,
                       int const cutoff) {
  if (work->packed != nullptr) {
    return strpm_simd_compare(work->packed + v, work->packed + w, cutoff);
  }
  return pm_compare(work->result->measure + v, work->result->measure + w,
                    cutoff);
}

static bool cap_counter(CapWork const *c, size_t const v) {
  return c->work->game->vertices[v].owner != c->work->result->player;
}

static bool cap_internal_source(CapWork const *c, size_t const v) {
  return priority_index(c->work->result, c->work->game->vertices[v].priority) >
         c->cutoff;
}

/* Counter-attractor to premarked goals and the counter-winning sink, in a
 * restricted candidate. Edges leaving scope (other than bad sink edges)
 * count as escapes. Parallel edges count separately. */
static size_t cap_attract(CapWork *c, unsigned char const *scope) {
  PGGame const *g = c->work->game;
  size_t head = 0, tail = 0;
  for (size_t i = 0; i < c->members; ++i) {
    size_t const v = c->vertices[i];
    if (!scope[v]) {
      c->reached[v] = 0;
      continue;
    }
    c->remaining[v] = c->degree[v] - c->bad[v];
    if (c->reached[v] ||
        (cap_counter(c, v) ? c->bad[v] != 0 : c->remaining[v] == 0)) {
      c->reached[v] = 1;
      c->queue[tail++] = v;
    }
  }
  while (head < tail) {
    size_t const w = c->queue[head++];
    for (size_t e = g->pred_offsets[w]; e < g->pred_offsets[w + 1]; ++e) {
      ++c->edge_visits;
      size_t const v = g->predecessors[e];
      if (!scope[v] || c->reached[v] || !cap_internal_source(c, v)) {
        continue;
      }
      /* Both endpoints are in the same prefix bucket. With an internal
       * source, this edge is retained, never redirected to a sink. */
      assert(c->remaining[v] > 0);
      if (cap_counter(c, v) || --c->remaining[v] == 0) {
        c->reached[v] = 1;
        c->queue[tail++] = v;
      }
    }
  }
  return tail;
}

/* Largest subset of candidate from which Counter can stay in candidate or
 * reach the counter-winning sink, against all moves of the measured player. */
static void cap_trap_propagate(CapWork *c, size_t *safe, size_t tail) {
  PGGame const *g = c->work->game;
  for (size_t head = 0; head < tail; ++head) {
    size_t const w = c->queue[head];
    for (size_t e = g->pred_offsets[w]; e < g->pred_offsets[w + 1]; ++e) {
      ++c->edge_visits;
      size_t const v = g->predecessors[e];
      if (!c->candidate[v] || !cap_internal_source(c, v)) {
        continue;
      }
      assert(safe[v] > 0);
      if (--safe[v] == 0 || !cap_counter(c, v)) {
        c->candidate[v] = 0;
        c->queue[tail++] = v;
      }
    }
  }
}

static void cap_trap(CapWork *c, bool first) {
  PGGame const *g = c->work->game;
  size_t *safe = c->safe != nullptr ? c->safe : c->remaining;
  size_t tail = 0;
  if (first || c->safe == nullptr) {
    for (size_t i = 0; i < c->members; ++i) {
      size_t const v = c->vertices[i];
      if (!c->candidate[v]) {
        continue;
      }
      size_t count = c->bad[v];
      if (cap_internal_source(c, v)) {
        for (size_t e = g->succ_offsets[v]; e < g->succ_offsets[v + 1]; ++e) {
          ++c->edge_visits;
          ++c->trap_scans;
          count += c->candidate[g->successors[e]] != 0;
        }
      }
      safe[v] = count;
    }
    for (size_t i = 0; i < c->members; ++i) {
      size_t const v = c->vertices[i];
      if (c->candidate[v] &&
          (cap_counter(c, v) ? safe[v] == 0 : safe[v] != c->degree[v])) {
        c->candidate[v] = 0;
        c->queue[tail++] = v;
      }
    }
  } else {
    /* The previous trap is exact; only the vertices removed by the last
     * attractor need to be propagated. Their outgoing edges need not be
     * rescanned. The attractor uses separate counters. */
    for (size_t i = 0; i < c->members; ++i) {
      size_t const v = c->vertices[i];
      if (c->candidate[v] && !c->reached[v]) {
        c->candidate[v] = 0;
        c->queue[tail++] = v;
      }
    }
  }
  cap_trap_propagate(c, safe, tail);
}

/* A trap with priorities <= r, all of which can force a visit to r or the
 * counter-winning sink, is a Counter dominion (r has Counter's parity).
 * Limit refinement to 8 rounds; never use an unfinished candidate. */
static void cap_buchi(CapWork *c, uint64_t const r) {
  PGGame const *g = c->work->game;
  for (size_t i = 0; i < c->members; ++i) {
    size_t const v = c->vertices[i];
    c->candidate[v] = g->vertices[v].priority <= r;
  }
  bool rebuild = true;
  for (unsigned round = 0; round < 8; ++round) {
    cap_trap(c, rebuild);
    if (rebuild || c->safe == nullptr) {
      ++c->trap_rebuilds;
    } else {
      ++c->trap_updates;
    }
    size_t size = 0;
    for (size_t i = 0; i < c->members; ++i) {
      size_t const v = c->vertices[i];
      size += c->candidate[v];
      c->reached[v] = c->candidate[v] && g->vertices[v].priority == r;
    }
    if (size == 0) {
      return;
    }
    cap_attract(c, c->candidate);
    size_t reached = 0;
    for (size_t i = 0; i < c->members; ++i) {
      reached += c->reached[c->vertices[i]];
    }
    if (reached == size) {
      for (size_t i = 0; i < c->members; ++i) {
        size_t const v = c->vertices[i];
        c->won[v] |= c->candidate[v];
      }
      return;
    }
    rebuild = c->safe == nullptr;
    if (c->safe != nullptr && c->adaptive) {
      /* Updating by the removed vertices is not always cheaper. Compare
       * the incoming edges of the removed set with the outgoing edges of
       * the survivors (the exact initial scan costs of the two choices).
       * The subsequent closure may do additional work in either case. */
      size_t removal_cost = 0, rebuild_cost = 0;
      for (size_t i = 0; i < c->members; ++i) {
        size_t const v = c->vertices[i];
        if (c->candidate[v] && !c->reached[v]) {
          removal_cost += g->pred_offsets[v + 1] - g->pred_offsets[v];
        } else if (c->reached[v] && cap_internal_source(c, v)) {
          rebuild_cost += g->succ_offsets[v + 1] - g->succ_offsets[v];
        }
      }
      rebuild = removal_cost >= rebuild_cost;
    }
    if (rebuild) {
      for (size_t i = 0; i < c->members; ++i) {
        size_t const v = c->vertices[i];
        c->candidate[v] = c->reached[v];
      }
    }
  }
}

static bool cap_allocate(CapWork *c) {
  if (c->storage != nullptr) {
    return true;
  }
  size_t const n = c->n;
  if (n == 0 || n > SIZE_MAX / (5 * sizeof(size_t)) || n > SIZE_MAX / 4) {
    return false;
  }
  c->storage = malloc(5 * n * sizeof(*c->storage));
  c->flags = calloc(4 * n, 1);
  if (c->storage == nullptr || c->flags == nullptr) {
    free(c->storage);
    free(c->flags);
    c->storage = nullptr;
    c->flags = nullptr;
    return false;
  }
  c->vertices = c->storage;
  c->queue = c->storage + n;
  c->degree = c->storage + 2 * n;
  c->bad = c->storage + 3 * n;
  c->remaining = c->storage + 4 * n;
  c->bucket = c->flags;
  c->candidate = c->flags + n;
  c->reached = c->flags + 2 * n;
  c->won = c->flags + 3 * n;
  if (c->reuse_traps) {
    c->safe = malloc(n * sizeof(*c->safe));
    c->alloc_failures += c->safe == nullptr;
  }
  return true;
}

/* Change journal: move each changed vertex to the head, timestamped.
 * Refreshing a snapshot visits each changed vertex exactly once, regardless
 * of how many lifts it underwent. O(n) space, no unbounded event log. */
static void cap_record_change(CapWork *c, size_t v) {
  if (c->cache == nullptr || !c->cache_enabled || !c->journal_active) {
    return;
  }
  if (c->epoch == SIZE_MAX) {
    c->cache_enabled = false;
    return;
  }
  ++c->index_updates;
  if (c->head != v) {
    if (c->stamp[v] != 0) {
      size_t const newer = c->newer[v], older = c->older[v];
      assert(newer != SIZE_MAX);
      c->older[newer] = older;
      if (older != SIZE_MAX) {
        c->newer[older] = newer;
      }
    }
    c->older[v] = c->head;
    c->newer[v] = SIZE_MAX;
    if (c->head != SIZE_MAX) {
      c->newer[c->head] = v;
    }
    c->head = v;
  }
  c->stamp[v] = ++c->epoch;
}

static bool cap_cache_allocate(CapWork *c) {
  if (c->cache != nullptr) {
    return true;
  }
  /* A direct-mapped cache by cutoff, bounded by 192 MiB (index arrays and
   * recency journal; small per-anchor objects are additional). No host
   * enumeration or O(n * height) unbounded allocation. */
  size_t const budget = (size_t)192 * 1024 * 1024;
  size_t const per_vertex = 3 * sizeof(size_t) + sizeof(int);
  if (c->n == 0 || c->n > budget / (3 * sizeof(size_t) + per_vertex)) {
    c->budget_refused = true;
    c->cache_enabled = false;
    return false;
  }
  size_t slots = (budget / c->n - 3 * sizeof(size_t)) / per_vertex;
  if (slots > (size_t)c->work->result->depth) {
    slots = (size_t)c->work->result->depth;
  }
  if (slots > 16) {
    slots = 16;
  }
  c->cache = calloc(slots, sizeof(*c->cache));
  if (c->cache == nullptr) {
    ++c->alloc_failures;
    c->cache_enabled = false;
    return false;
  }
  c->slots = slots;
  return true;
}

static bool cap_journal_allocate(CapWork *c) {
  if (c->journal_active) {
    return true;
  }
  c->recency = calloc(3 * c->n, sizeof(*c->recency));
  if (c->recency == nullptr) {
    ++c->alloc_failures;
    c->cache_enabled = false;
    return false;
  }
  c->stamp = c->recency;
  c->older = c->recency + c->n;
  c->newer = c->recency + 2 * c->n;
  c->head = SIZE_MAX;
  c->journal_active = true;
  return true;
}

static bool cap_slot_anchor(CapWork *c, CapCache *s) {
  if (c->work->packed != nullptr || s->anchor.bits != nullptr) {
    return true;
  }
  size_t const capacity =
      c->work->result->parameters.k - 1 + c->work->result->parameters.t;
  s->anchor.bits = malloc(capacity == 0 ? 1 : capacity);
  s->anchor.levels = malloc((capacity == 0 ? 1 : capacity) * sizeof(int));
  if (s->anchor.bits == nullptr || s->anchor.levels == nullptr) {
    ++c->alloc_failures;
    free(s->anchor.bits);
    free(s->anchor.levels);
    s->anchor.bits = nullptr;
    s->anchor.levels = nullptr;
    c->cache_enabled = false;
    return false;
  }
  return true;
}

static bool cap_slot_allocate(CapWork *c, CapCache *s) {
  if (s->storage != nullptr) {
    return true;
  }
  size_t const n = c->n;
  s->storage = malloc(3 * n * sizeof(*s->storage));
  s->signature = malloc(n * sizeof(*s->signature));
  if (s->storage == nullptr || s->signature == nullptr) {
    ++c->alloc_failures;
    free(s->storage);
    free(s->signature);
    s->storage = nullptr;
    s->signature = nullptr;
    c->cache_enabled = false;
    return false;
  }
  s->vertices = s->storage;
  s->pos = s->storage + n;
  s->bad = s->storage + 2 * n;
  ++c->admissions;
  return true;
}

/* Sign of destination minus cap. Once two finite prefixes differ, their
 * sign persists at all deeper cutoffs. TOP differs even at cutoff -1. */
static int cap_anchor_compare(CapWork *c, CapCache const *s, size_t v,
                              int cutoff) {
  ++c->signature_tests;
  if (c->work->packed != nullptr) {
    return strpm_simd_compare(c->work->packed + v, &s->packed_anchor, cutoff);
  }
  return pm_compare(c->work->result->measure + v, &s->anchor, cutoff);
}

static int cap_signature(CapWork *c, CapCache const *s, size_t v) {
  if (cap_top(c->work, v)) {
    return 1;
  }
  int const cmp = cap_anchor_compare(c, s, v, s->cutoff);
  if (cmp == 0) {
    return 0;
  }
  int lo = 0, hi = s->cutoff;
  while (lo < hi) {
    int const mid = lo + (hi - lo) / 2;
    if (cap_anchor_compare(c, s, v, mid) == 0) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  return cmp < 0 ? -(lo + 2) : lo + 2;
}

static bool cap_sig_blocked(CapWork const *c, int sig, size_t v, int cutoff) {
  uint64_t const p = c->work->game->vertices[v].priority;
  int const pi = priority_index(c->work->result, p);
  int const limit = pi < cutoff ? pi : cutoff;
  int const first = (sig < 0 ? -sig : sig) - 2;
  if (sig != 0 && first <= limit) {
    return sig > 0;
  }
  return pi <= cutoff && p % 2 != c->work->result->player;
}

static void cap_cache_counts(CapWork *c, CapCache *s, size_t v) {
  PGGame const *g = c->work->game;
  size_t bad = 0, degree = 0;
  for (size_t e = g->succ_offsets[v]; e < g->succ_offsets[v + 1]; ++e) {
    ++c->edge_visits;
    ++c->maintenance_edges;
    size_t const w = g->successors[e];
    if (pg_set_contains(c->work->active, w)) {
      ++degree;
      bad += cap_sig_blocked(c, s->signature[w], v, s->cutoff);
    }
  }
  s->bad[v] = bad;
  c->degree[v] = degree;
}

static void cap_cache_add(CapWork *c, CapCache *s, size_t v) {
  if (s->members != 0 && s->vertices[s->members - 1] > v) {
    s->ordered = false;
  }
  s->pos[v] = s->members;
  s->vertices[s->members++] = v;
  cap_cache_counts(c, s, v);
}

static void cap_cache_remove(CapCache *s, size_t v) {
  size_t const pos = s->pos[v];
  size_t const last = s->vertices[--s->members];
  if (pos != s->members) {
    s->ordered = false;
  }
  s->vertices[pos] = last;
  s->pos[last] = pos;
}

/* Replay a changed destination against a fixed cap. Only predecessors of
 * a changed signature can acquire or lose a blocked edge. The current
 * bucket is kept as a dense list; swap-removal is O(1). */
static bool cap_cache_update(CapWork *c, CapCache *s, size_t w) {
  ++c->refresh_vertices;
  int const old = s->signature[w], now = cap_signature(c, s, w);
  if (old == now) {
    return false;
  }
  bool changed = old == 0 || now == 0;
  if (old == 0) {
    cap_cache_remove(s, w);
  }
  s->signature[w] = now;
  PGGame const *g = c->work->game;
  for (size_t e = g->pred_offsets[w]; e < g->pred_offsets[w + 1]; ++e) {
    ++c->edge_visits;
    ++c->maintenance_edges;
    size_t const v = g->predecessors[e];
    /* If w is entering, compute its own counts after the predecessor
     * updates. This also handles self-loops and parallel edges. */
    if (v == w || !pg_set_contains(c->work->active, v) ||
        s->signature[v] != 0) {
      continue;
    }
    bool const was = cap_sig_blocked(c, old, v, s->cutoff);
    bool const is = cap_sig_blocked(c, now, v, s->cutoff);
    if (was != is) {
      changed = true;
      if (is) {
        ++s->bad[v];
      } else {
        assert(s->bad[v] != 0);
        --s->bad[v];
      }
    }
  }
  if (now == 0) {
    cap_cache_add(c, s, w);
  }
  return changed;
}

#ifndef NDEBUG
/* Check refreshed counts using the original edge test, including on skips. */
static void cap_check_snapshot(CapWork const *c, CapCache const *s,
                               size_t seed) {
  LiftWork const *work = c->work;
  PGGame const *g = work->game;
  size_t members = 0;
  for (size_t v = pg_set_next(work->active, 0); v != SIZE_MAX;
       v = pg_set_next(work->active, v + 1)) {
    bool inside =
        !cap_top(work, v) && cap_compare(work, seed, v, s->cutoff) == 0;
    assert(inside == (s->signature[v] == 0));
    if (!inside) {
      continue;
    }
    ++members;
    assert(s->pos[v] < s->members && s->vertices[s->pos[v]] == v);
    uint64_t p = g->vertices[v].priority;
    int pi = priority_index(work->result, p);
    size_t bad = 0, degree = 0;
    for (size_t e = g->succ_offsets[v]; e < g->succ_offsets[v + 1]; ++e) {
      size_t w = g->successors[e];
      if (pg_set_contains(work->active, w)) {
        ++degree;
        int cmp = cap_compare(work, seed, w, pi < s->cutoff ? pi : s->cutoff);
        bad += cmp < 0 ||
               (cmp == 0 && pi <= s->cutoff && p % 2 != work->result->player);
      }
    }
    assert(bad == s->bad[v] && degree == c->degree[v]);
  }
  assert(members == s->members);
}
#endif

static CapCache *cap_cached_bucket(CapWork *c, size_t seed, int cutoff,
                                   bool *unchanged) {
  *unchanged = false;
  if (!c->cache_enabled || !cap_cache_allocate(c)) {
    return nullptr;
  }
  CapCache *s = &c->cache[(size_t)(cutoff + 1) % c->slots];
  if (!cap_slot_anchor(c, s)) {
    return nullptr;
  }
  bool const same = s->watched && s->cutoff == cutoff &&
                    cap_anchor_compare(c, s, seed, cutoff) == 0;
  if (s->valid && same) {
    ++c->hits;
    bool changed = false;
    for (size_t v = c->head; v != SIZE_MAX && c->stamp[v] > s->epoch;
         v = c->older[v]) {
      changed |= cap_cache_update(c, s, v);
    }
    *unchanged = !changed && s->no_jump;
  } else {
    s->cutoff = cutoff;
    s->members = 0;
    s->no_jump = false;
    s->valid = false;
    s->watched = true;
    if (c->work->packed != nullptr) {
      s->packed_anchor = c->work->packed[seed];
    } else {
      copy_measure(&s->anchor, c->work->result->measure + seed);
    }
    /* The root is hot by construction. For proper prefixes, wait until
     * the same prefix is requested twice before paying for the snapshot.
     * First-time probes use the ordinary scan with no cache construction. */
    if (c->adaptive && cutoff >= 0 && !same) {
      ++c->bypasses;
      return nullptr;
    }
    if (!cap_slot_allocate(c, s) || !cap_journal_allocate(c)) {
      return nullptr;
    }
    s->ordered = true;
    ++c->rebuilds;
    s->valid = true;
    for (size_t v = pg_set_next(c->work->active, 0); v != SIZE_MAX;
         v = pg_set_next(c->work->active, v + 1)) {
      ++c->bucket_scans;
      s->signature[v] = cap_signature(c, s, v);
      if (s->signature[v] == 0) {
        s->pos[v] = s->members;
        s->vertices[s->members++] = v;
      }
    }
    for (size_t i = 0; i < s->members; ++i) {
      cap_cache_counts(c, s, s->vertices[i]);
    }
  }
#ifndef NDEBUG
  cap_check_snapshot(c, s, seed);
#endif
  s->epoch = c->epoch;
  return s;
}

static int cap_order_vertices(void const *a, void const *b) {
  size_t const v = *(size_t const *)a, w = *(size_t const *)b;
  return (v > w) - (v < w);
}

/* The least leaf with a strictly larger prefix is already a native STRPM
 * primitive. There is no need to compute the last leaf of the subtree. */
static size_t cap_probe(CapWork *c, size_t const seed, int const cutoff,
                        size_t *dirty_queue, size_t *queued, PGSet *dirty) {
  LiftWork *work = c->work;
  PGGame const *g = work->game;
  PMResult *result = work->result;
  if (!cap_allocate(c)) {
    /* Optional optimization: ordinary lifting continues on allocation failure.
     */
    ++c->alloc_failures;
    c->base_scratch_failed = true;
    c->enabled = false;
    return 0;
  }
  assert(seed < c->n && pg_set_contains(work->active, seed));
  assert(!cap_top(work, seed));
  assert(cutoff >= -1 && cutoff < result->depth);
  bool unchanged = false;
  CapCache *snapshot = cap_cached_bucket(c, seed, cutoff, &unchanged);
  if (unchanged) {
    ++c->skipped;
    return 0;
  }
  if (snapshot != nullptr) {
    /* Clear only the scratch entries used by the last actual probe. */
    for (size_t i = 0; i < c->members; ++i) {
      size_t const v = c->vertices[i];
      c->bucket[v] = c->candidate[v] = c->reached[v] = c->won[v] = 0;
    }
    c->members = snapshot->members;
    memcpy(c->vertices, snapshot->vertices, c->members * sizeof(*c->vertices));
    for (size_t i = 0; i < c->members; ++i) {
      size_t const v = c->vertices[i];
      c->bucket[v] = 1;
      c->bad[v] = snapshot->bad[v];
    }
  } else {
    memset(c->flags, 0, 4 * c->n);
    c->members = 0;
    for (size_t v = pg_set_next(work->active, 0); v != SIZE_MAX;
         v = pg_set_next(work->active, v + 1)) {
      ++c->bucket_scans;
      if (!cap_top(work, v) && cap_compare(work, seed, v, cutoff) == 0) {
        c->bucket[v] = 1;
        c->vertices[c->members++] = v;
      }
    }
  }
  c->cutoff = cutoff;
  uint64_t thresholds[2] = {UINT64_MAX, UINT64_MAX};
  for (size_t i = 0; i < c->members; ++i) {
    size_t const v = c->vertices[i];
    uint64_t const p = g->vertices[v].priority;
    int const pi = priority_index(result, p);
    bool const strict = p % 2 != result->player;
    if (strict && pi > cutoff) {
      if (thresholds[0] == UINT64_MAX || p > thresholds[0]) {
        thresholds[1] = thresholds[0];
        thresholds[0] = p;
      } else if (p < thresholds[0] &&
                 (thresholds[1] == UINT64_MAX || p > thresholds[1])) {
        thresholds[1] = p;
      }
    }
    if (snapshot != nullptr) {
      continue;
    }
    c->degree[v] = c->bad[v] = 0;
    for (size_t e = g->succ_offsets[v]; e < g->succ_offsets[v + 1]; ++e) {
      ++c->edge_visits;
      size_t const w = g->successors[e];
      if (!pg_set_contains(work->active, w)) {
        continue;
      }
      ++c->degree[v];
      int const cmp = cap_compare(work, seed, w, pi < cutoff ? pi : cutoff);
      c->bad[v] += cmp < 0 || (pi <= cutoff && strict && cmp == 0);
    }
  }
  /* Try the two highest relevant counter priorities, not a full solve. */
  for (unsigned i = 0; i < 2; ++i) {
    if (thresholds[i] != UINT64_MAX) {
      cap_buchi(c, thresholds[i]);
    }
  }
  for (size_t i = 0; i < c->members; ++i) {
    size_t const v = c->vertices[i];
    c->reached[v] = c->won[v];
  }
  size_t const jumps = cap_attract(c, c->bucket);
  if (snapshot != nullptr) {
    snapshot->no_jump = jumps == 0;
  }
  if (jumps == 0) {
    return 0;
  }
  /* Keep the same vertex-ID jump order as the original full bucket scan;
   * otherwise swap-removal could change the solver's LIFO schedule. */
  bool const unordered = snapshot != nullptr && !snapshot->ordered;
  if (unordered) {
    if (jumps > c->n / 16) {
      size_t count = 0;
      for (size_t v = pg_set_next(work->active, 0); v != SIZE_MAX;
           v = pg_set_next(work->active, v + 1)) {
        if (c->reached[v]) {
          c->queue[count++] = v;
        }
      }
      assert(count == jumps);
    } else {
      qsort(c->queue, jumps, sizeof(*c->queue), cap_order_vertices);
    }
  }
  STRPMVector packed_jump = {0};
  if (work->packed != nullptr) {
    packed_jump = work->packed[seed];
    strpm_simd_successor(&packed_jump, cutoff, result->depth,
                         (int)result->parameters.k, (int)result->parameters.t);
  } else {
    copy_measure(&work->tmp, &result->measure[seed]);
    strpm_successor(&work->tmp, cutoff, result->depth,
                    (int)result->parameters.k, (int)result->parameters.t);
  }
  size_t const count = unordered ? jumps : c->members;
  for (size_t i = 0; i < count; ++i) {
    size_t const v = unordered ? c->queue[i] : c->vertices[i];
    if (!c->reached[v]) {
      continue;
    }
    if (work->packed != nullptr) {
      assert(strpm_simd_compare(&packed_jump, work->packed + v, cutoff) > 0);
      work->packed[v] = packed_jump;
    } else {
      assert(pm_compare(&work->tmp, &result->measure[v], cutoff) > 0);
      copy_measure(&result->measure[v], &work->tmp);
    }
#ifdef PM_CAP_TEST_JUMP
    PM_CAP_TEST_JUMP(c, seed, cutoff, v);
#endif
    cap_record_change(c, v);
    if (!pg_set_contains(dirty, v)) {
      assert(*queued < c->n);
      dirty_queue[(*queued)++] = v;
      pg_set_add(dirty, v);
    }
  }
  if (cap_top(work, c->queue[0])) {
    c->top_jumps += jumps;
  } else {
    c->finite_jumps += jumps;
  }
  return jumps;
}

typedef enum { CAP_OFF, CAP_ROOT, CAP_PREFIX, CAP_ALL } CapMode;

static CapMode cap_mode(PMResult const *r) {
  if (r->algorithm != PM_STRAHLER || r->parameters.k < 2 || r->depth == 0) {
    return CAP_OFF;
  }
  char const *mode = getenv("STRAHLER_PM_CAP_OVERFLOW");
  if (mode == nullptr) {
    return CAP_OFF;
  }
  if (strcmp(mode, "root") == 0) {
    return CAP_ROOT;
  }
  if (strcmp(mode, "all") == 0) {
    return CAP_ALL;
  }
  return r->depth > 1 && strcmp(mode, "prefix") == 0 ? CAP_PREFIX : CAP_OFF;
}

static CapWork cap_init(LiftWork *work, CapMode mode) {
  PMResult const *r = work->result;
  CapWork c = {.work = work,
               .n = work->game->vertex_count,
               .enabled = true,
               .root_only = mode == CAP_ROOT,
               .include_root = mode != CAP_PREFIX};
  c.base = r->active_count / 8;
  if (c.base < 64) {
    c.base = 64;
  }
  char const *env = getenv("STRAHLER_PM_CAP_INTERVAL");
  if (env != nullptr && env[0] >= '0' && env[0] <= '9') {
    char *end = nullptr;
    unsigned long long const value = strtoull(env, &end, 10);
    if (*end == '\0' && value > 0 && value <= SIZE_MAX / 8) {
      c.base = (size_t)value;
    }
  }
  c.interval = c.base;
  char const *cache = getenv("STRAHLER_PM_CAP_CACHE");
  if (cache != nullptr) {
    c.adaptive = strcmp(cache, "adaptive") == 0;
    c.cache_enabled = strcmp(cache, "buckets") == 0 ||
                      strcmp(cache, "incremental") == 0 || c.adaptive;
    c.reuse_traps = strcmp(cache, "traps") == 0 ||
                    strcmp(cache, "incremental") == 0 || c.adaptive;
  }
  return c;
}

static void cap_maybe_probe(CapWork *c, size_t const vertex, size_t *queue,
                            size_t *queued, PGSet *dirty) {
  LiftWork *work = c->work;
  PMResult const *r = work->result;
  if (!c->enabled || r->lifts - c->last < c->interval) {
    return;
  }
  size_t seed = *queued != 0 ? queue[*queued - 1] : vertex;
  if (cap_top(work, seed)) {
    for (seed = pg_set_next(work->active, 0); seed != SIZE_MAX;
         seed = pg_set_next(work->active, seed + 1)) {
      if (!cap_top(work, seed)) {
        break;
      }
    }
  }
  if (seed == SIZE_MAX) {
    c->enabled = false;
    return;
  }
  /* Proper caps are at cutoffs 0..depth-2. The root is deliberately a
   * separate experimental arm: it only excludes finite labels on this host. */
  int const proper = r->depth - 1;
  int const cutoff = c->root_only ? -1
                     : c->include_root
                         ? (int)(c->probes % (size_t)(proper + 1)) - 1
                         : (int)(c->probes % (size_t)proper);
  ++c->probes;
  c->root_probes += cutoff == -1;
  size_t const jumps = cap_probe(c, seed, cutoff, queue, queued, dirty);
#ifdef PM_CAP_TEST_PROBE
  PM_CAP_TEST_PROBE(c, seed, cutoff, jumps);
#endif
  c->productive += jumps != 0;
  c->jumps += jumps;
  if (cutoff == -1) {
    c->root_jumps += jumps;
  }
  if (jumps != 0) {
    c->interval = c->base;
  } else if (c->interval < 8 * c->base) {
    c->interval *= 2;
  }
  c->last = r->lifts;
}

static void cap_report(PMResult const *r, CapWork const *c, bool packed) {
#ifdef PM_CAP_TEST_REPORT
  PM_CAP_TEST_REPORT(c);
#endif
  if (r->algorithm == PM_STRAHLER &&
      getenv("STRAHLER_PM_CAP_METRICS") != nullptr) {
    fprintf(
        stderr,
        "PM cap player=%d k=%zu t=%zu probes=%zu productive=%zu jumps=%zu "
        "root_probes=%zu root_jumps=%zu probe_edges=%zu lifts=%zu attempts=%zu "
        "cache_hits=%zu cache_rebuilds=%zu skipped=%zu bucket_scans=%zu "
        "refresh_vertices=%zu maintenance_edges=%zu index_updates=%zu "
        "signature_tests=%zu trap_scans=%zu admissions=%zu bypasses=%zu "
        "trap_updates=%zu trap_rebuilds=%zu finite_jumps=%zu top_jumps=%zu "
        "alloc_failures=%zu budget_refused=%d active=%zu depth=%d "
        "base_interval=%zu base_scratch_failed=%d backend=%s\n",
        (int)r->player, r->parameters.k, r->parameters.t, c->probes,
        c->productive, c->jumps, c->root_probes, c->root_jumps, c->edge_visits,
        r->lifts, r->attempts, c->hits, c->rebuilds, c->skipped,
        c->bucket_scans, c->refresh_vertices, c->maintenance_edges,
        c->index_updates, c->signature_tests, c->trap_scans, c->admissions,
        c->bypasses, c->trap_updates, c->trap_rebuilds, c->finite_jumps,
        c->top_jumps, c->alloc_failures, c->budget_refused, r->active_count,
        r->depth, c->base, c->base_scratch_failed,
        r->active_count == 0 ? "none"
        : packed             ? "simd"
                             : "scalar");
  }
}

static void cap_destroy(CapWork *c) {
  if (c->storage == nullptr) {
    return;
  }
  for (size_t i = 0; i < c->slots; ++i) {
    free(c->cache[i].storage);
    free(c->cache[i].signature);
    free(c->cache[i].anchor.bits);
    free(c->cache[i].anchor.levels);
  }
  free(c->cache);
  free(c->recency);
  free(c->safe);
  free(c->flags);
  free(c->storage);
}
#endif
