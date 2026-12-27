/*
 * Copyright 2017-2018 Tom van Dijk, Johannes Kepler University Linz
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
/*
 * Derived from Oink (https://github.com/trolando/oink) and Vanessa Flügel's
 * fork (https://github.com/vfluegel/oink). This file is licensed under
 * Apache-2.0 rather than the repository's MIT license. Apache-2.0 → MIT
 * relicensing requires the copyright holders' consent; until that consent
 * is obtained this file remains Apache-2.0.
 * Changes: ported to C23 and modified for tree output.
 */

#define _POSIX_C_SOURCE 200809L

#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "pm_internal.h"
#include "strpm_simd.h"

void pm_error(PMError *error, char const *message) {
  if (error != nullptr) {
    (void)snprintf(error->message, sizeof(error->message), "%s", message);
  }
}

int pm_compare(PMMeasure const *left, PMMeasure const *right,
               int const pindex) {
  if (left->top || right->top) {
    return (int)left->top - (int)right->top;
  }
  int i = 0;
  int j = 0;
  while (true) {
    bool const have_left = i < left->length && left->levels[i] <= pindex;
    bool const have_right = j < right->length && right->levels[j] <= pindex;
    if (!have_left && !have_right) {
      return 0;
    }
    if (!have_right || (have_left && left->levels[i] < right->levels[j])) {
      return left->bits[i] == 0 ? -1 : 1;
    }
    if (!have_left || left->levels[i] > right->levels[j]) {
      return right->bits[j] == 0 ? 1 : -1;
    }
    if (left->bits[i] != right->bits[j]) {
      return left->bits[i] < right->bits[j] ? -1 : 1;
    }
    i++;
    j++;
  }
}

static void copy_measure(PMMeasure *to, PMMeasure const *from) {
  to->top = from->top;
  to->length = from->length;
  if (from->length != 0) {
    memcpy(to->bits, from->bits, (size_t)from->length);
    memcpy(to->levels, from->levels,
           (size_t)from->length * sizeof(from->levels[0]));
  }
}

void pm_result_destroy(PMResult *result) {
  if (result == nullptr) {
    return;
  }
  if (result->measure != nullptr) {
    free(result->measure[0].bits);
    free(result->measure[0].levels);
  }
  free(result->measure);
  if (!result->borrows_order) {
    free(result->order);
  }
  pg_set_destroy(&result->region);
  pg_set_destroy(&result->attracted);
  *result = (PMResult){0};
}

static void prefix_offsets(size_t *counts, size_t const length) {
  size_t offset = 0;
  for (size_t i = 0; i < length; i++) {
    size_t const count = counts[i];
    counts[i] = offset;
    offset += count;
  }
}

static void order_vertices(PGGame const *game, size_t *order, size_t *scratch) {
  size_t const count = game->vertex_count;
  if (count <= 8) {
    for (size_t v = 0; v < count; v++) {
      size_t i = v;
      while (i != 0 && game->vertices[order[i - 1]].priority >
                           game->vertices[v].priority) {
        order[i] = order[i - 1];
        i--;
      }
      order[i] = v;
    }
    return;
  }

  if (game->max_priority < count) {
    size_t const buckets = (size_t)game->max_priority + 1;
    memset(scratch, 0, buckets * sizeof(scratch[0]));
    for (size_t v = 0; v < count; v++) {
      scratch[game->vertices[v].priority]++;
    }
    prefix_offsets(scratch, buckets);
    for (size_t v = 0; v < count; v++) {
      order[scratch[game->vertices[v].priority]++] = v;
    }
    return;
  }

  /* Sparse priorities still take linear time and need only one scratch
   * vertex array. Each digit pass preserves the order of equal keys. */
  for (size_t v = 0; v < count; v++) {
    scratch[v] = v;
  }
  size_t *from = scratch, *to = order;
  for (uint64_t left = game->max_priority, shift = 0; left != 0;
       left >>= 8, shift += 8) {
    size_t buckets[256] = {0};
    for (size_t v = 0; v < count; v++) {
      buckets[(game->vertices[v].priority >> shift) & 255]++;
    }
    prefix_offsets(buckets, 256);
    for (size_t i = 0; i < count; i++) {
      size_t const v = from[i];
      to[buckets[(game->vertices[v].priority >> shift) & 255]++] = v;
    }
    size_t *swap = from;
    from = to;
    to = swap;
  }
  if (from != order) {
    memcpy(order, from, count * sizeof(order[0]));
  }
}

static void order_predecessors(PGGame const *game, size_t const *order,
                               size_t *scratch, size_t *predecessors) {
  size_t const count = game->vertex_count;
  memcpy(scratch, game->pred_offsets + 1, count * sizeof(scratch[0]));
  /* Oink builds incoming edges backwards after sorting vertices by priority. */
  for (size_t i = 0; i < count; i++) {
    size_t const v = order[i];
    for (size_t edge = game->succ_offsets[v]; edge < game->succ_offsets[v + 1];
         edge++) {
      size_t const to = game->successors[edge];
      predecessors[--scratch[to]] = v;
    }
  }
}

size_t *pm_lift_order(PGGame const *game) {
  if (game == nullptr || game->max_priority >= INT_MAX) {
    return nullptr;
  }
  size_t const count = game->vertex_count;
  size_t const limit = SIZE_MAX / sizeof(size_t);
  if (count == 0 || count > limit || game->edge_count > limit - count) {
    return nullptr;
  }
  size_t *order = malloc((count + game->edge_count) * sizeof(order[0]));
  size_t *scratch = malloc(count * sizeof(scratch[0]));
  if (order != nullptr && scratch != nullptr) {
    order_vertices(game, order, scratch);
    order_predecessors(game, order, scratch, order + count);
  } else {
    free(order);
    order = nullptr;
  }
  free(scratch);
  return order;
}

typedef struct {
  PGGame const *game;
  PGSet const *active;
  PMResult *result;
  PMMeasure tmp;
  PMMeasure best;
  STRPMVector *packed;
} LiftWork;

static int priority_index(PMResult const *result, uint64_t const priority) {
  PGPlayer const counter = (PGPlayer)(1 - result->player);
  return result->depth -
         (int)(counter == PG_EVEN ? (priority + 1) / 2 : priority / 2) - 1;
}

/* On a branching host the first two leaves differ at the root. */
static bool inherits_floor(PGGame const *game, PGSet const *active, size_t v,
                           PGPlayer player) {
  bool const some = game->vertices[v].owner != player;
  for (size_t edge = game->succ_offsets[v]; edge < game->succ_offsets[v + 1];
       edge++) {
    size_t const to = game->successors[edge];
    if (pg_set_contains(active, to) &&
        (game->vertices[to].priority % 2 != player) == some) {
      return some;
    }
  }
  return !some;
}

static bool apply_prefix_floors(PGGame const *game, PGSet const *active,
                                PMResult *result) {
  struct timespec begin, end;
  if (clock_gettime(CLOCK_MONOTONIC, &begin) != 0) {
    return false;
  }
  size_t const k = result->parameters.k, t = result->parameters.t;
  bool const chain = k == 1 || t == 0;
  for (size_t v = pg_set_next(active, 0); v != SIZE_MAX;
       v = pg_set_next(active, v + 1)) {
    PMMeasure *m = &result->measure[v];
    if (m->top) {
      continue;
    }
    uint64_t const q = game->vertices[v].priority;
    if (q % 2 == result->player &&
        ((!chain && priority_index(result, q) < 0) ||
         !inherits_floor(game, active, v, result->player))) {
      continue;
    }
    /* Advance bottom to the second leaf in place (docs/pm-prefix-floors.md). */
    if (chain) {
      m->top = true;
    } else if (k == 2) {
      m->length--;
    } else {
      m->levels[t] = 1;
    }
    result->floored_vertices++;
  }
  if (clock_gettime(CLOCK_MONOTONIC, &end) != 0) {
    return false;
  }
  result->floor_seconds = (double)(end.tv_sec - begin.tv_sec) +
                          (double)(end.tv_nsec - begin.tv_nsec) / 1e9;
  return true;
}

static void progress(LiftWork *work, size_t const from, size_t const to,
                     int const pindex) {
  PMResult const *result = work->result;
  copy_measure(&work->tmp, &result->measure[to]);
  if (work->game->vertices[from].priority % 2 != result->player) {
    if (result->algorithm == PM_STRAHLER) {
      strpm_successor(&work->tmp, pindex, result->depth,
                      (int)result->parameters.k, (int)result->parameters.t);
    } else {
      sspm_successor(&work->tmp, pindex, result->depth);
    }
  } else if (result->algorithm == PM_SUCCINCT) {
    sspm_truncate(&work->tmp, pindex);
  }
}

static bool lift_scalar(LiftWork *work, size_t const vertex,
                        size_t const target) {
  PMResult *result = work->result;
  result->attempts++;
  PMMeasure *current = &result->measure[vertex];
  if (current->top) {
    return false;
  }
  int const pindex =
      priority_index(result, work->game->vertices[vertex].priority);
  bool const maximum = work->game->vertices[vertex].owner != result->player;
  bool const truncate =
      result->algorithm == PM_STRAHLER &&
      work->game->vertices[vertex].priority % 2 == result->player;
  if (maximum && target != SIZE_MAX) {
    progress(work, vertex, target, pindex);
    if (pm_compare(&work->tmp, current, pindex) <= 0) {
      return false;
    }
    if (truncate) {
      strpm_truncate(&work->tmp, pindex, (int)result->parameters.k,
                     (int)result->parameters.t);
    }
    copy_measure(current, &work->tmp);
  } else {
    bool first = true;
    for (size_t edge = work->game->succ_offsets[vertex];
         edge < work->game->succ_offsets[vertex + 1]; edge++) {
      size_t const to = work->game->successors[edge];
      if (!pg_set_contains(work->active, to)) {
        continue;
      }
      progress(work, vertex, to, pindex);
      int const comparison =
          first ? 0 : pm_compare(&work->tmp, &work->best, pindex);
      if (first || (maximum ? comparison > 0 : comparison < 0)) {
        copy_measure(&work->best, &work->tmp);
      }
      first = false;
    }
    if (first || pm_compare(current, &work->best, pindex) >= 0) {
      return false;
    }
    if (truncate) {
      strpm_truncate(&work->best, pindex, (int)result->parameters.k,
                     (int)result->parameters.t);
    }
    copy_measure(current, &work->best);
  }
  result->lifts++;
  return true;
}

[[gnu::always_inline]]
static inline bool lift_vertex(LiftWork *work, STRPMLift *lift, size_t vertex,
                               size_t target) {
  if (lift == nullptr) {
    return lift_scalar(work, vertex, target);
  }
  return lift(work->game, work->active, work->result, work->packed, vertex,
              target);
}

/* Specialize the loop at each call site so both lift calls are direct. */
[[gnu::always_inline]]
static inline void run_worklist(LiftWork *work, size_t const *vertices,
                                size_t const *predecessors, size_t *queue,
                                PGSet *dirty, STRPMLift *lift) {
  PGGame const *game = work->game;
  PGSet const *active = work->active;
  size_t const count = game->vertex_count;
  size_t queued = 0;
  /* The first full sweep sees all TOP seeds, including at predecessors
   * visited before their seeded successor. Oink's uintqueue is a stack. */
  for (size_t step = 0; step < count || queued != 0;) {
    size_t vertex = 0;
    if (step < count) {
      vertex = vertices[count - 1 - step++];
      if (!pg_set_contains(active, vertex) ||
          !lift_vertex(work, lift, vertex, SIZE_MAX)) {
        continue;
      }
    } else {
      vertex = queue[--queued];
      pg_set_remove(dirty, vertex);
    }
    for (size_t edge = game->pred_offsets[vertex];
         edge < game->pred_offsets[vertex + 1]; edge++) {
      size_t const from = predecessors[edge];
      if (pg_set_contains(active, from) &&
          lift_vertex(work, lift, from, vertex) &&
          !pg_set_contains(dirty, from)) {
        /* dirty keeps at most one queue entry per vertex. */
        assert(queued < count);
        queue[queued++] = from;
        pg_set_add(dirty, from);
      }
    }
  }
}

bool pm_lift_pass(PGGame const *game, PGSet const *active,
                  PMAlgorithm const algorithm, PMParameters parameters,
                  PGPlayer const player, PGSet const *known_losing,
                  bool const known_empty, bool const prefix_floors,
                  PMLiftOrder *shared_order, PMResult *result, PMError *error) {
  if (game == nullptr || active == nullptr || result == nullptr ||
      (algorithm != PM_STRAHLER && algorithm != PM_SUCCINCT) ||
      (prefix_floors && algorithm != PM_STRAHLER) ||
      (player != PG_EVEN && player != PG_ODD) ||
      active->bit_count != game->vertex_count ||
      (known_losing != nullptr && !pg_set_subset(known_losing, active)) ||
      game->max_priority >= INT_MAX || !pg_subgame_is_total(game, active) ||
      (algorithm == PM_STRAHLER &&
       (parameters.k == 0 || parameters.k > INT_MAX ||
        parameters.t > (size_t)INT_MAX - parameters.k)) ||
      (algorithm == PM_SUCCINCT && parameters.bits > INT_MAX)) {
    pm_error(error, "invalid lifting parameters or non-total subgame");
    return false;
  }
  int const depth = (int)(player == PG_EVEN ? (game->max_priority + 1) / 2
                                            : game->max_priority / 2 + 1);
  PMParameters const scheduled = parameters;
  if (algorithm == PM_STRAHLER && parameters.k > (size_t)depth + 1) {
    parameters.k = (size_t)depth + 1;
  }
  size_t const capacity = algorithm == PM_STRAHLER
                              ? parameters.k - 1 + parameters.t
                              : parameters.bits;
  size_t const stride = capacity == 0 ? 1 : capacity;
  size_t const count = game->vertex_count;
  if (count > SIZE_MAX / sizeof(PMMeasure) ||
      count > SIZE_MAX / sizeof(size_t) ||
      game->edge_count > SIZE_MAX / sizeof(size_t) ||
      count > SIZE_MAX / stride - 2 ||
      (count + 2) * stride > SIZE_MAX / sizeof(int)) {
    pm_error(error, "progress-measure storage is too large");
    return false;
  }
  *result = (PMResult){.algorithm = algorithm,
                       .prefix_floors = prefix_floors,
                       .scheduled = scheduled,
                       .parameters = parameters,
                       .player = player,
                       .depth = depth,
                       .vertex_count = count,
                       .active_count = pg_set_count(active)};
  if (!pg_set_init(&result->region, count) ||
      !pg_set_init(&result->attracted, count)) {
    pm_error(error, "failed to allocate progress-measure regions");
    pm_result_destroy(result);
    return false;
  }
  if (count == 0 || result->active_count == 0) {
    return true;
  }
  PMLiftOrder local_order = {0};
  PMLiftOrder *order = shared_order == nullptr ? &local_order : shared_order;
  /* Two extra slots share the allocation with the working copies. */
  result->measure = calloc(count + 1, sizeof(result->measure[0]));
  bool const build_order = order->vertices == nullptr;
  if (build_order) {
    order->vertices = malloc(count * sizeof(order->vertices[0]));
  }
  unsigned char *bits = calloc((count + 2) * stride, sizeof(bits[0]));
  int *levels = calloc((count + 2) * stride, sizeof(levels[0]));
  bool const sort_vertices = build_order && game->priority_order == nullptr;
  size_t *queue = sort_vertices ? malloc(count * sizeof(queue[0])) : nullptr;
  PGSet dirty = {0};
  bool succeeded = false;
  STRPMVector *packed = nullptr;
  if (result->measure != nullptr) {
    result->measure[0].bits = bits;
    result->measure[0].levels = levels;
  } else {
    free(bits);
    free(levels);
  }
  if (result->measure == nullptr || order->vertices == nullptr ||
      bits == nullptr || levels == nullptr ||
      (sort_vertices && queue == nullptr)) {
    pm_error(error, "failed to allocate progress measures");
    goto cleanup;
  }
  for (size_t vertex = 0; vertex < count; vertex++) {
    result->measure[vertex] =
        (PMMeasure){.top = !pg_set_contains(active, vertex),
                    .length = (int)capacity,
                    .bits = bits + vertex * stride,
                    .levels = levels + vertex * stride};
    if (algorithm == PM_STRAHLER) {
      for (size_t i = parameters.t + 1; i < capacity; i++) {
        result->measure[vertex].levels[i] = (int)(i - parameters.t);
      }
    }
  }
  if (sort_vertices) {
    order_vertices(game, order->vertices, queue);
  } else if (build_order) {
    memcpy(order->vertices, game->priority_order,
           count * sizeof(order->vertices[0]));
  }
  LiftWork work = {
      .game = game,
      .active = active,
      .result = result,
      .tmp = {.bits = bits + count * stride, .levels = levels + count * stride},
      .best = {.bits = bits + (count + 1) * stride,
               .levels = levels + (count + 1) * stride}};
  if (known_empty || known_losing != nullptr) {
    PGSet const *top = known_empty ? active : known_losing;
    for (size_t v = pg_set_next(top, 0); v != SIZE_MAX;
         v = pg_set_next(top, v + 1)) {
      result->measure[v].top = true;
    }
    if (known_empty) {
      succeeded = true;
      goto cleanup;
    }
  }
  bool const all_seeded =
      known_losing != nullptr && pg_set_equal(known_losing, active);
  size_t const *predecessors = nullptr;
  if (!all_seeded) {
    if (queue == nullptr) {
      queue = malloc(count * sizeof(queue[0]));
    }
    if (queue == nullptr || !pg_set_init(&dirty, count)) {
      pm_error(error, "failed to allocate progress measures");
      goto cleanup;
    }
    if (game->priority_order != nullptr) {
      predecessors = game->priority_order + count;
    } else {
      if (order->predecessors == nullptr) {
        size_t const edges = game->edge_count == 0 ? 1 : game->edge_count;
        order->predecessors = malloc(edges * sizeof(order->predecessors[0]));
        if (order->predecessors == nullptr) {
          pm_error(error, "failed to allocate progress measures");
          goto cleanup;
        }
        order_predecessors(game, order->vertices, queue, order->predecessors);
      }
      predecessors = order->predecessors;
    }
  }
  if (prefix_floors && !all_seeded &&
      !apply_prefix_floors(game, active, result)) {
    pm_error(error, "failed to time prefix floors");
    goto cleanup;
  }
  char const *backend = getenv("STRAHLER_PM_BACKEND");
  if (algorithm == PM_STRAHLER &&
      (backend == nullptr || strcmp(backend, "scalar") != 0) &&
      strpm_simd_eligible(depth, parameters.k, parameters.t) && count != 0 &&
      count <= SIZE_MAX / sizeof(*packed)) {
    packed = malloc(count * sizeof(*packed));
    bool encodable = packed != nullptr;
    for (size_t v = 0; encodable && v < count; v++) {
      encodable = strpm_simd_pack(result->measure + v, packed + v);
    }
    if (encodable) {
      if (order->kernel == nullptr) {
        /* Dense scans also benefit from AVX2 comparisons with k == 2. */
        order->kernel = strpm_simd_kernel(
            game->edge_count / count < 3 ||
            (backend != nullptr && strcmp(backend, "sse2") == 0));
      }
      work.packed = packed;
    }
  }
  if (getenv("STRAHLER_BACKEND_REPORT") != nullptr) {
    fprintf(stderr, "PM %s backend %s\n",
            algorithm == PM_STRAHLER ? "strahler" : "succinct",
            work.packed == nullptr ? "scalar" : "simd");
  }
  if (all_seeded) {
    succeeded = true;
    goto cleanup;
  }
  if (work.packed == nullptr) {
    run_worklist(&work, order->vertices, predecessors, queue, &dirty, nullptr);
  }
#if STRPM_VECTOR
#if defined(__x86_64__)
  else if (order->kernel->lift == strpm_avx2_lift) {
    run_worklist(&work, order->vertices, predecessors, queue, &dirty,
                 strpm_avx2_lift);
  }
#endif
  else {
    run_worklist(&work, order->vertices, predecessors, queue, &dirty,
                 strpm_simd_lift);
  }
#endif
  for (size_t vertex = pg_set_next(active, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(active, vertex + 1)) {
    if (work.packed != nullptr) {
      strpm_simd_unpack(work.packed + vertex, result->measure + vertex);
    }
    if (!result->measure[vertex].top) {
      pg_set_add(&result->region, vertex);
    }
  }
  succeeded = true;
cleanup:
  free(packed);
  free(queue);
  free(local_order.predecessors);
  pg_set_destroy(&dirty);
  if (succeeded) {
    result->order = order->vertices;
    result->borrows_order = shared_order != nullptr;
  } else {
    if (build_order) {
      free(order->vertices);
      order->vertices = nullptr;
    }
    pm_result_destroy(result);
  }
  return succeeded;
}

bool pm_lift(PGGame const *game, PGSet const *active,
             PMAlgorithm const algorithm, PMParameters const parameters,
             PGPlayer const player, PMResult *result, PMError *error) {
  return pm_lift_pass(game, active, algorithm, parameters, player, nullptr,
                      false, false, nullptr, result, error);
}

bool pm_lift_seeded(PGGame const *game, PGSet const *active,
                    PMAlgorithm const algorithm, PMParameters const parameters,
                    PGPlayer const player, PGSet const *known_losing,
                    PMResult *result, PMError *error) {
  return pm_lift_pass(game, active, algorithm, parameters, player, known_losing,
                      false, false, nullptr, result, error);
}

bool pm_lift_known_empty(PGGame const *game, PGSet const *active,
                         PMAlgorithm const algorithm,
                         PMParameters const parameters, PGPlayer const player,
                         PMResult *result, PMError *error) {
  return pm_lift_pass(game, active, algorithm, parameters, player, nullptr,
                      true, false, nullptr, result, error);
}

bool pm_verify(PGGame const *game, PGSet const *active, PMResult const *result,
               PMError *error) {
  if (game == nullptr || active == nullptr || result == nullptr ||
      result->vertex_count != game->vertex_count ||
      result->region.bit_count != game->vertex_count ||
      (result->algorithm != PM_STRAHLER && result->algorithm != PM_SUCCINCT) ||
      (result->player != PG_EVEN && result->player != PG_ODD) ||
      result->depth < 0 || result->parameters.bits > INT_MAX ||
      result->parameters.k > INT_MAX || result->parameters.t > INT_MAX ||
      (result->algorithm == PM_STRAHLER && result->parameters.k == 0) ||
      !pg_set_subset(&result->region, active) ||
      !pg_subgame_is_total(game, active)) {
    pm_error(error, "invalid progress-measure domain");
    return false;
  }
  for (size_t vertex = pg_set_next(active, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(active, vertex + 1)) {
    PMMeasure const *measure = &result->measure[vertex];
    if (pg_set_contains(&result->region, vertex) == measure->top) {
      pm_error(error, "non-top set differs from the reported dominion");
      return false;
    }
    if (measure->top) {
      continue;
    }
    size_t const capacity =
        result->algorithm == PM_STRAHLER
            ? result->parameters.k - 1 + result->parameters.t
            : result->parameters.bits;
    if (measure->length < 0 || (size_t)measure->length > capacity ||
        (result->algorithm == PM_SUCCINCT &&
         (size_t)measure->length != capacity) ||
        (measure->length != 0 &&
         (measure->bits == nullptr || measure->levels == nullptr))) {
      pm_error(error, "invalid measure length");
      return false;
    }
    size_t strings = 0;
    for (int i = 0; i < measure->length; i++) {
      int const level = measure->levels[i];
      if (measure->bits[i] > 1 || level < 0 || level > result->depth ||
          (level == result->depth &&
           (measure->bits[i] != 0 ||
            (result->algorithm == PM_STRAHLER && result->depth != 0))) ||
          (i != 0 && level < measure->levels[i - 1])) {
        pm_error(error, "invalid measure bits or levels");
        return false;
      }
      strings += i == 0 || level != measure->levels[i - 1];
    }
    if (result->algorithm == PM_STRAHLER &&
        ((size_t)measure->length - strings > result->parameters.t ||
         strings >
             (result->parameters.k == 1 ? 1 : result->parameters.k - 1))) {
      pm_error(error, "measure exceeds the Strahler budget");
      return false;
    }
  }
  for (size_t vertex = pg_set_next(&result->region, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(&result->region, vertex + 1)) {
    PMMeasure const *measure = &result->measure[vertex];
    int const pindex = priority_index(result, game->vertices[vertex].priority);
    bool const strict = game->vertices[vertex].priority % 2 != result->player;
    bool const existential = game->vertices[vertex].owner == result->player;
    bool allowed = false;
    for (size_t edge = game->succ_offsets[vertex];
         edge < game->succ_offsets[vertex + 1]; edge++) {
      size_t const to = game->successors[edge];
      if (!pg_set_contains(active, to)) {
        continue;
      }
      int const comparison = pm_compare(measure, &result->measure[to], pindex);
      bool const progressive = comparison > 0 || (!strict && comparison == 0);
      if (!existential && !progressive) {
        pm_error(error, "an opponent edge violates the progress condition");
        return false;
      }
      allowed |= progressive;
    }
    if (!allowed) {
      pm_error(error, "a non-top vertex has no progressive successor");
      return false;
    }
  }
  /* A finite measure cannot progress to TOP. The edge checks above keep one
   * player move and every opponent move in the region, proving closure. */
  return true;
}
