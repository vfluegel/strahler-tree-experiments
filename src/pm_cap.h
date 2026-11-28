/* Experimental fixed-host prefix probes. SPDX-License-Identifier: Apache-2.0 */
#ifndef PM_CAP_H
#define PM_CAP_H 1

/* Private to pm_lift.c; include after LiftWork and priority_index.
 * A prefix bucket is an optimistic parity game, with implicit P-winning and
 * counter-winning sinks. All edges in the active game are accounted for. */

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
  size_t bucket_scans, trap_scans;
  bool enabled, include_root, root_only;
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

static void cap_trap(CapWork *c) {
  PGGame const *g = c->work->game;
  size_t *safe = c->remaining;
  size_t tail = 0;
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
  for (unsigned round = 0; round < 8; ++round) {
    cap_trap(c);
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
    for (size_t i = 0; i < c->members; ++i) {
      size_t const v = c->vertices[i];
      c->candidate[v] = c->reached[v];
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
  return true;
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
    c->enabled = false;
    return 0;
  }
  assert(seed < c->n && pg_set_contains(work->active, seed));
  assert(!cap_top(work, seed));
  assert(cutoff >= -1 && cutoff < result->depth);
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
  if (jumps == 0) {
    return 0;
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
  for (size_t i = 0; i < c->members; ++i) {
    size_t const v = c->vertices[i];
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

static void cap_report(PMResult const *r, CapWork const *c) {
  if (r->algorithm == PM_STRAHLER &&
      getenv("STRAHLER_PM_CAP_METRICS") != nullptr) {
    fprintf(
        stderr,
        "PM cap player=%d k=%zu t=%zu probes=%zu productive=%zu jumps=%zu "
        "root_probes=%zu root_jumps=%zu probe_edges=%zu lifts=%zu attempts=%zu "
        "bucket_scans=%zu trap_scans=%zu finite_jumps=%zu top_jumps=%zu "
        "alloc_failures=%zu active=%zu depth=%d base_interval=%zu\n",
        (int)r->player, r->parameters.k, r->parameters.t, c->probes,
        c->productive, c->jumps, c->root_probes, c->root_jumps, c->edge_visits,
        r->lifts, r->attempts, c->bucket_scans, c->trap_scans, c->finite_jumps,
        c->top_jumps, c->alloc_failures, r->active_count, r->depth, c->base);
  }
}

static void cap_destroy(CapWork *c) {
  if (c->storage == nullptr) {
    return;
  }
  free(c->flags);
  free(c->storage);
}
#endif
