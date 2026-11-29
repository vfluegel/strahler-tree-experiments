/* Exercise the private probe on the actual native label representations. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "strpm_simd.h"

typedef struct {
  char const *function, *site;
  unsigned call;
} Failure;

static Failure const *failure;
static unsigned calls;
static bool injected;
static size_t allocations, probes, jumps, alloc_failures;
static bool enabled, packed_pass, base_scratch_failed, hot_failed,
    cutoffs_failed;
static size_t fallbacks;
static size_t trap_updates, hits, first_bypass, first_admission, first_replay;

static bool fail_cap_allocation(char const *file, char const *function) {
  if (strstr(file, "pm_cap.h") == nullptr) {
    return false;
  }
  ++allocations;
  if (failure && strcmp(function, failure->function) == 0 &&
      ++calls == failure->call) {
    injected = true;
    return true;
  }
  return false;
}

typedef struct {
  size_t probe, seed, vertex, lifts, outcome;
  int cutoff;
} Event;

static Event trace[4096], reference[4096];
static size_t length;
static PMResult const *truth;

/* A SIZE_MAX vertex marks the end of a probe, including an empty one. */
static void record(size_t probe, size_t seed, int cutoff, size_t vertex,
                   size_t lifts, size_t outcome) {
  assert(length < sizeof(trace) / sizeof(*trace));
  trace[length++] = (Event){probe, seed, vertex, lifts, outcome, cutoff};
}

static void record_jump(size_t probe, size_t seed, int cutoff, size_t v,
                        PMResult const *r, STRPMVector const *packed) {
  assert(truth != nullptr);
  if (packed == nullptr) {
    assert(pm_compare(r->measure + v, truth->measure + v, r->depth) <= 0);
  } else {
    STRPMVector bound;
    assert(strpm_simd_pack(truth->measure + v, &bound));
    assert(strpm_simd_compare(packed + v, &bound, r->depth) <= 0);
  }
  record(probe, seed, cutoff, v, r->lifts, 0);
}

#define malloc(n)                                                              \
  (fail_cap_allocation(__FILE__, __func__) ? nullptr : malloc(n))
#define calloc(n, k)                                                           \
  (fail_cap_allocation(__FILE__, __func__) ? nullptr : calloc(n, k))
#define realloc(p, n)                                                          \
  (fail_cap_allocation(__FILE__, __func__) ? nullptr : realloc(p, n))
#define PM_CAP_TEST_JUMP(c, seed, cutoff, v)                                   \
  record_jump((c)->probes, seed, cutoff, v, (c)->work->result,                 \
              (c)->work->packed)
static void record_probe(size_t probe, size_t seed, int cutoff, size_t lifts,
                         size_t count, size_t bypasses, size_t admissions,
                         size_t replayed) {
  record(probe, seed, cutoff, SIZE_MAX, lifts, count);
  if (bypasses && !first_bypass)
    first_bypass = probe;
  if (admissions && !first_admission)
    first_admission = probe;
  if (replayed && !first_replay)
    first_replay = probe;
}

#define PM_CAP_TEST_PROBE(c, seed, cutoff, count)                              \
  record_probe((c)->probes, seed, cutoff, (c)->work->result->lifts, count,     \
               (c)->bypasses, (c)->admissions, (c)->refresh_vertices)
#define PM_CAP_TEST_REPORT(c)                                                  \
  do {                                                                         \
    probes = (c)->probes;                                                      \
    jumps = (c)->jumps;                                                        \
    alloc_failures = (c)->alloc_failures;                                      \
    base_scratch_failed = (c)->base_scratch_failed;                            \
    hot_failed = (c)->hot_failed;                                              \
    cutoffs_failed = (c)->cutoffs_failed;                                      \
    fallbacks = (c)->fallbacks;                                                \
    hits = (c)->hits;                                                          \
    trap_updates = (c)->trap_updates;                                          \
    enabled = (c)->enabled;                                                    \
    packed_pass = (c)->work && (c)->work->packed;                              \
  } while (0)
// NOLINTNEXTLINE(bugprone-suspicious-include)
#include "../src/pm_lift.c"
#undef calloc
#undef malloc
#undef realloc

static void compare_trace(size_t events, PMResult const *r, size_t lifts,
                          size_t attempts) {
  assert(length == events && lifts == r->lifts && attempts == r->attempts);
  for (size_t i = 0; i < length; ++i) {
    Event x = trace[i], y = reference[i];
    assert(x.probe == y.probe && x.seed == y.seed && x.cutoff == y.cutoff &&
           x.vertex == y.vertex && x.lifts == y.lifts &&
           x.outcome == y.outcome);
  }
}

static PMResult lift(PGGame const *g, PGSet const *active, PGPlayer player) {
  PMResult r = {0};
  PMError error = {0};
  allocations = length = calls = 0;
  first_bypass = first_admission = first_replay = 0;
  injected = false;
  assert(pm_lift(g, active, PM_STRAHLER, (PMParameters){.k = 3, .t = 4}, player,
                 &r, &error));
  assert(pm_verify(g, active, &r, &error));
  if (truth != nullptr) {
    for (size_t v = 0; v < g->vertex_count; ++v) {
      assert(pm_compare(r.measure + v, truth->measure + v, r.depth) == 0);
    }
  }
  return r;
}

static void check_pass(PGGame const *g, PGSet const *active, PGPlayer player,
                       char const *mode, bool hot) {
  assert(setenv("STRAHLER_PM_CAP_SCHEDULE", hot ? "hot" : "round-robin", 1) ==
         0);
  assert(setenv("STRAHLER_PM_CAP_OVERFLOW", "off", 1) == 0);
  PMResult ordinary = lift(g, active, player);
  assert(allocations == 0 && length == 0);
  truth = &ordinary;
  assert(setenv("STRAHLER_PM_CAP_OVERFLOW", mode, 1) == 0);
  char const *arms[] = {"off", "traps", "buckets", "incremental", "adaptive"};
  size_t events = 0, lifts = 0, attempts = 0, expected_jumps = 0;
  for (size_t a = 0; a < 5; ++a) {
    assert(setenv("STRAHLER_PM_CAP_CACHE", arms[a], 1) == 0);
    PMResult r = lift(g, active, player);
    assert(length == probes + jumps);
    if (player == PG_EVEN && strcmp(mode, "all") == 0 && a == 1) {
      assert(trap_updates > 0);
    }
    if (player == PG_EVEN && strcmp(mode, "prefix") == 0) {
      if (a == 2 || a == 3) {
        assert(hits > 0);
      }
      if (a == 4) {
        assert(first_bypass > 0 && first_admission > first_bypass &&
               first_replay > first_admission && hits > 0);
      }
    }
    if (a == 0) {
      events = length;
      expected_jumps = jumps;
      lifts = r.lifts;
      attempts = r.attempts;
      memcpy(reference, trace, length * sizeof(*trace));
      if (!hot) {
        Failure const counters = {"cap_count_cutoff", "cutoff counters", 1};
        failure = &counters;
        assert(setenv("STRAHLER_PM_CAP_METRICS", "1", 1) == 0);
        PMResult partial = lift(g, active, player);
        assert(injected && cutoffs_failed && alloc_failures == 0);
        compare_trace(events, &partial, lifts, attempts);
        pm_result_destroy(&partial);
        failure = nullptr;
        assert(unsetenv("STRAHLER_PM_CAP_METRICS") == 0);
        assert(unsetenv("STRAHLER_PM_CAP_SCHEDULE") == 0);
        PMResult default_run = lift(g, active, player);
        compare_trace(events, &default_run, lifts, attempts);
        pm_result_destroy(&default_run);
        assert(setenv("STRAHLER_PM_CAP_SCHEDULE", "hot", 1) == 0);
        Failure const table = {"cap_hot_allocate", "scheduler table", 1};
        failure = &table;
        PMResult fallback = lift(g, active, player);
        size_t proper_probes = 0;
        for (size_t i = 0; i < events; ++i) {
          proper_probes +=
              reference[i].vertex == SIZE_MAX && reference[i].cutoff >= 0;
        }
        assert(injected && hot_failed && alloc_failures == 1 &&
               fallbacks == proper_probes);
        compare_trace(events, &fallback, lifts, attempts);
        pm_result_destroy(&fallback);
        failure = nullptr;
        assert(setenv("STRAHLER_PM_CAP_SCHEDULE", "round-robin", 1) == 0);
      } else if (player == PG_ODD && strcmp(mode, "prefix") == 0) {
        bool different_cutoff = false;
        for (size_t i = 0; i < length; ++i) {
          Event e = trace[i];
          different_cutoff |=
              e.cutoff != (int)((e.probe - 1) % (size_t)(r.depth - 1));
        }
        assert(different_cutoff);
      }
    } else {
      compare_trace(events, &r, lifts, attempts);
      assert(jumps == expected_jumps);
    }
    pm_result_destroy(&r);
    if (a == 3) {
      bool const packed = packed_pass;
      char const *backend = getenv("STRAHLER_PM_BACKEND");
      assert(backend != nullptr);
      assert(packed ==
             (strcmp(backend, "scalar") != 0 &&
              strpm_simd_eligible(ordinary.depth, ordinary.parameters.k,
                                  ordinary.parameters.t)));
      Failure const sites[] = {
          {"cap_allocate", "base storage", 1},
          {"cap_allocate", "base flags", 2},
          {"cap_allocate", "safe counters", 3},
          {"cap_cache_allocate",
           packed ? "directory with packed anchors" : "directory", 1},
          {"cap_slot_allocate", "slot storage", 1},
          {"cap_slot_allocate", "slot signatures", 2},
          {"cap_journal_allocate", "journal", 1},
          {"cap_slot_anchor", "scalar anchor bits", 1},
          {"cap_slot_anchor", "scalar anchor levels", 2}};
      size_t const n = sizeof(sites) / sizeof(*sites);
      for (size_t i = 0; i < (packed ? n - 2 : n); ++i) {
        failure = &sites[i];
        fprintf(stderr, "inject %s (%s)\n", failure->site,
                packed ? "packed" : "scalar");
        r = lift(g, active, player);
        assert(injected && alloc_failures == 1);
        assert(base_scratch_failed == (i < 2));
        if (i < 2) {
          assert(!enabled && probes == 1 && jumps == 0);
          assert(r.lifts == ordinary.lifts && r.attempts == ordinary.attempts);
        } else {
          compare_trace(events, &r, lifts, attempts);
          assert(jumps == expected_jumps);
        }
        pm_result_destroy(&r);
      }
      failure = nullptr;
    }
  }
  assert(expected_jumps != 0);
  truth = nullptr;
  pm_result_destroy(&ordinary);
}

static size_t direct_probe(CapWork *c, size_t seed, int cutoff, PGSet *dirty) {
  size_t queue[8], queued = 0;
  pg_set_clear(dirty);
  size_t jumps = cap_probe(c, seed, cutoff, queue, &queued, dirty);
  assert(jumps == queued);
  for (size_t i = 1; i < queued; ++i) {
    assert(queue[i - 1] < queue[i]);
  }
  return jumps;
}

static void check_snapshot(PGGame const *g, PGSet const *active) {
  assert(setenv("STRAHLER_PM_CAP_OVERFLOW", "off", 1) == 0);
  PMResult expected = lift(g, active, PG_EVEN);
  PMResult r = lift(g, active, PG_EVEN);
  truth = &expected;
  unsigned char bits[6];
  int levels[6];
  LiftWork w = {.game = g,
                .active = active,
                .result = &r,
                .tmp = {.bits = bits, .levels = levels}};
  /* Vertex 2's even exit certifies the least leaf. Start the others there,
   * except 1, whose strict edge puts it in the next prefix. */
  for (size_t v = 0; v < g->vertex_count; ++v) {
    if (v != 1 && pg_set_contains(active, v)) {
      copy_measure(r.measure + v, expected.measure + 2);
    }
  }
  assert(pm_compare(r.measure, r.measure + 1, 0) < 0);
  CapWork c = {.work = &w,
               .n = g->vertex_count,
               .enabled = true,
               .cache_enabled = true,
               .adaptive = true};
  PGSet dirty = {0};
  assert(pg_set_init(&dirty, c.n));
  assert(direct_probe(&c, 0, 0, &dirty) > 0);
  /* 0's losing self-loop and blocked escape prove a finite jump. 3's
   * higher nonstrict priority permits the very same external escape. */
  assert(pg_set_contains(&dirty, 0) && !r.measure[0].top &&
         !expected.measure[0].top);
  assert(!pg_set_contains(&dirty, 3));
  cap_destroy(&c);

  /* One slot forces both semantic watch replacements and cutoff collisions. */
  c = (CapWork){.work = &w,
                .n = g->vertex_count,
                .enabled = true,
                .cache_enabled = true,
                .adaptive = true,
                .slots = 1,
                .cache = calloc(1, sizeof(*c.cache))};
  assert(c.cache && cap_allocate(&c));
  bool unchanged;
  assert(!cap_cached_bucket(&c, 2, 0, &unchanged));
  assert(!cap_cached_bucket(&c, 1, 0, &unchanged));
  assert(!cap_cached_bucket(&c, 2, 0, &unchanged));
  assert(cap_cached_bucket(&c, 2, -1, &unchanged));
  /* Select a proper prefix with room for many ordinary tail lifts. */
  copy_measure(r.measure + 4, expected.measure + 2);
  copy_measure(r.measure + 5, expected.measure + 2);
  for (;;) {
    copy_measure(r.measure + 7, r.measure + 4);
    for (size_t i = 0; i < 16; ++i) {
      strpm_successor(r.measure + 7, 1, r.depth, 3, 4);
    }
    if (pm_compare(r.measure + 4, r.measure + 7, 0) == 0)
      break;
    strpm_successor(r.measure + 4, 0, r.depth, 3, 4);
    assert(!r.measure[4].top);
  }
  copy_measure(r.measure + 7, r.measure + 4);
  assert(!cap_cached_bucket(&c, 4, 0, &unchanged));
  CapCache *s = cap_cached_bucket(&c, 4, 0, &unchanged);
  assert(s && s->signature[5] < 0 && s->signature[7] == 0);
  size_t members = s->members;
  strpm_successor(r.measure + 4, 0, r.depth, 3, 4);
  cap_record_change(&c, 4);
  assert(cap_cached_bucket(&c, 7, 0, &unchanged) == s);
  assert(s->members + 1 == members);
  copy_measure(r.measure + 5, r.measure + 7);
  cap_record_change(&c, 5);
  assert(cap_cached_bucket(&c, 7, 0, &unchanged) == s);
  assert(s->members == members && s->signature[4] > 0 && s->signature[5] == 0);
  size_t refresh = c.refresh_vertices, edges = c.maintenance_edges;
  /* 5 is a counter-owned strict self-loop. All changes share one journal entry.
   */
  for (size_t i = 0; i < 16; ++i) {
    assert(lift_vertex(&w, 5, 5));
    cap_record_change(&c, 5);
  }
  assert(cap_cached_bucket(&c, 7, 0, &unchanged) == s);
  assert(c.refresh_vertices == refresh + 1 && c.maintenance_edges == edges);
  r.measure[5].top = true;
  cap_record_change(&c, 5);
  assert(cap_cached_bucket(&c, 7, 0, &unchanged) == s);
  assert(s->signature[5] == 1 && s->members + 1 == members);
  direct_probe(&c, 7, 0, &dirty);
  direct_probe(&c, 2, -1, &dirty);
  cap_destroy(&c);
  pg_set_destroy(&dirty);
  truth = nullptr;
  pm_result_destroy(&r);
  pm_result_destroy(&expected);
}

int main(void) {
  CapWork counters = {.track_cutoffs = true};
  for (int i = 0; i <= CAP_CUTOFF_BYTES / (int)sizeof(CapCutoff); ++i) {
    cap_count_cutoff(&counters, i, true);
  }
  assert(counters.cutoffs_failed && counters.alloc_failures == 0 &&
         counters.cutoff_capacity * sizeof(CapCutoff) <= CAP_CUTOFF_BYTES);
  free(counters.cutoffs);
  CapWork too_large = {.n = SIZE_MAX, .cache_enabled = true};
  assert(!cap_cache_allocate(&too_large) && too_large.budget_refused &&
         !too_large.cache_enabled && too_large.alloc_failures == 0);
  FILE *f = tmpfile();
  assert(f);
  assert(fputs("0 1 0 0,1;1 3 0 2;2 4 0 2;3 4 0 1,1;"
               "4 1 1 4,5,5,6;5 1 1 5;6 0 0 6;7 1 1 7,5,5;",
               f) >= 0);
  assert(fseek(f, 0, SEEK_SET) == 0);
  PGGame g = {0};
  PGParseError err = {0};
  assert(pg_game_read(f, &g, &err));
  assert(fclose(f) == 0);
  PGSet active = {0};
  assert(pg_set_init(&active, g.vertex_count));
  pg_set_fill(&active);
  pg_set_remove(&active, 6);
  assert(setenv("STRAHLER_PM_CAP_INTERVAL", "1", 1) == 0);
  assert(setenv("STRAHLER_PM_BACKEND", "scalar", 1) == 0);
  check_snapshot(&g, &active);
  for (unsigned b = 0; b < 2; ++b) {
    assert(setenv("STRAHLER_PM_BACKEND", b ? "simd" : "scalar", 1) == 0);
    for (PGPlayer p = PG_EVEN; p <= PG_ODD; ++p) {
      for (int hot = 0; hot <= 1; ++hot) {
        check_pass(&g, &active, p, "all", hot);
        check_pass(&g, &active, p, "prefix", hot);
      }
    }
  }
  pg_set_destroy(&active);
  pg_game_destroy(&g);
}
