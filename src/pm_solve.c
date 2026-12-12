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

#include <limits.h>
#include <stdlib.h>

#include "parameter_queue.h"
#include "pm_internal.h"

static size_t floor_log2(size_t value) {
  size_t logarithm = 0;
  while (value > 1) {
    value >>= 1;
    logarithm++;
  }
  return logarithm;
}

static void release_predecessors(PMLiftOrder *order) {
  free(order->predecessors);
  order->predecessors = nullptr;
}

bool pm_solve(PGGame const *game, PGSet const *active, PMOptions const *options,
              PMVisit const visit, void *context, PMError *error) {
  if (game == nullptr || active == nullptr || options == nullptr ||
      visit == nullptr || active->bit_count != game->vertex_count ||
      (options->prefix_floors && options->algorithm != PM_STRAHLER) ||
      (options->monotone_table && !options->table) ||
      (options->skip_chain &&
       ((!options->lexicographic && !options->monotone_table) ||
        !options->incremental || options->start_k != 0 ||
        options->start_t != 0)) ||
      ((options->lexicographic || options->ratio || options->table) &&
       (options->fixed || options->algorithm != PM_STRAHLER)) ||
      ((unsigned)options->lexicographic + (unsigned)options->ratio +
           (unsigned)options->table >
       1) ||
      ((options->start_k != 0 || options->start_t != 0) &&
       !options->lexicographic) ||
      (options->repeat_fixed && (!options->fixed || !options->incremental ||
                                 options->algorithm != PM_STRAHLER)) ||
      !pg_subgame_is_total(game, active)) {
    pm_error(error, "invalid solver arguments");
    return false;
  }
  if (game->max_priority >= INT_MAX) {
    pm_error(error, "compact maximum priority must fit below INT_MAX");
    return false;
  }
  size_t const vertices = pg_set_count(active);
  size_t const logarithm = floor_log2(vertices);
  size_t const max_bits = logarithm + (vertices > ((size_t)1 << logarithm));
  /* Full-game measures need the extra root level; Oink's smaller bound
   * relies on attraction and removal of previously found dominions. */
  size_t const height =
      (size_t)(game->max_priority / 2 + (options->incremental ? 1 : 2));
  ParameterQueue queue = {.width = logarithm + 2,
                          .k_max =
                              logarithm + 2 < height ? logarithm + 2 : height,
                          .t_max = logarithm};
  if (options->lexicographic || options->ratio || options->table) {
    /* A measure tree has at most n occupied leaves and depth+1 levels.
     * Proposition 3 gives Str <= min(depth+1, floor(log2 n)+1), including
     * the root, with the same safe bound whether or not dominions are removed.
     */
    size_t const measure_height = (size_t)(game->max_priority / 2 + 2);
    queue.k_max =
        logarithm + 1 < measure_height ? logarithm + 1 : measure_height;
  }
  size_t const slots = (queue.k_max + 1) * queue.width;
  PMResult result[2] = {0};
  PMLiftOrder order = {0};
  PGSet remaining = {0};
  PGSet known_won[2] = {0};
  PGSet previous_odd_region = {0};
  bool const seed_passes = !options->incremental && !options->cold_passes;
  bool succeeded = false;
  bool initialized = true;
  /* empty_at[p] holds the pair of p's last lifted pass if that pass found
   * nothing and only the opponent has shaved since. */
  PMParameters empty_at[2] = {0};
  bool empty_valid[2] = {false, false};
  if (options->table) {
    size_t const height = (size_t)(game->max_priority / 2 + 2);
    initialized =
        options->monotone_table
            ? parameter_monotone_init(&queue, queue.k_max, queue.t_max, height,
                                      options->skip_chain)
            : parameter_table_init(&queue, queue.k_max, queue.t_max, height);
  } else {
    queue.heap = calloc(slots, sizeof(queue.heap[0]));
    queue.seen = calloc(slots, sizeof(queue.seen[0]));
  }
  if (!initialized || queue.heap == nullptr || queue.seen == nullptr ||
      !pg_set_clone(&remaining, active)) {
    pm_error(error, "failed to allocate parameter search");
    goto cleanup;
  }
  PMParameters parameters =
      options->fixed
          ? options->parameters
          : (PMParameters){.k = 1, .t = 1, .bits = max_bits == 0 ? 0 : 1};
  if (options->lexicographic) {
    parameters.k = options->start_k == 0 ? 1 : options->start_k;
    parameters.t =
        options->start_t < queue.t_max ? options->start_t : queue.t_max;
    if (parameters.k > queue.k_max) {
      pm_error(error, "start k exceeds the search cap");
      goto cleanup;
    }
  }
  if (!options->fixed && !options->lexicographic && !options->table &&
      options->algorithm == PM_STRAHLER) {
    if (!options->ratio || queue.t_max >= 1) {
      parameter_queue_push(&queue, parameters);
    }
  }
  for (size_t round = 1;; round++) {
    if (options->table) {
      if (!queue.ordered_valid) {
        pm_error(error, "table search exhausted before covering the game");
        goto cleanup;
      }
      parameters = queue.ordered;
    } else if (vertices != 0 && !options->fixed && !options->lexicographic &&
               options->algorithm == PM_STRAHLER) {
      if (queue.count == 0) {
        if (options->incremental && !options->ratio) {
          succeeded = true;
          break;
        }
        pm_error(error, "parameter search exhausted before covering the game");
        goto cleanup;
      }
      parameters = options->ratio ? queue.heap[0] : parameter_queue_pop(&queue);
    }
    size_t const before = pg_set_count(&remaining);
    for (size_t player = 0; player < 2; player++) {
      PGSet const *domain = options->incremental ? &remaining : active;
      /* Removing an opponent attractor leaves an opponent trap: the
       * opponent keeps every move and this player only loses some. Lifting
       * is monotone in that, so at the same host an empty pass stays empty. */
      bool const known_empty = options->incremental && empty_valid[player] &&
                               empty_at[player].k == parameters.k &&
                               empty_at[player].t == parameters.t &&
                               empty_at[player].bits == parameters.bits;
      PGSet const *seed = nullptr;
      if (seed_passes) {
        PGPlayer const opponent = (PGPlayer)(1 - player);
        PGSet const *dominion =
            player == PG_EVEN ? &previous_odd_region : &result[PG_EVEN].region;
        PGSet *wins = &known_won[opponent];
        if (!pg_set_empty(dominion) && !pg_set_subset(dominion, wins)) {
          release_predecessors(&order);
          if (player == PG_EVEN) {
            /* Both previous round results have released the vertex order. */
            free(order.vertices);
            order.vertices = nullptr;
          }
          if (!pg_accumulate_wins(game, domain, dominion, opponent, wins)) {
            pm_error(error, "failed to attract the opponent's dominion");
            goto cleanup;
          }
        }
        seed = wins->bit_count == 0 ? nullptr : wins;
      }
      if (!pm_lift_pass(game, domain, options->algorithm, parameters,
                        (PGPlayer)player, seed, known_empty,
                        options->prefix_floors, &order, &result[player],
                        error)) {
        goto cleanup;
      }
      if (options->verify && !pm_verify(game, domain, &result[player], error)) {
        goto cleanup;
      }
      bool const found = !pg_set_empty(&result[player].region);
      empty_valid[player] = !found;
      empty_at[player] = parameters;
      if (options->incremental && found) {
        release_predecessors(&order);
        if (!pg_attractor(game, &remaining, &result[player].region,
                          (PGPlayer)player, &result[player].attracted)) {
          pm_error(error, "failed to remove a round's dominion");
          goto cleanup;
        }
        /* This removes every newly certified win before the opponent lifts. */
        pg_set_subtract_into(&remaining, &result[player].attracted);
        pg_set_subtract_into(&result[player].attracted, &result[player].region);
      }
    }
    if (!options->incremental) {
      pg_set_union_into(&remaining, active);
      pg_set_subtract_into(&remaining, &result[0].region);
      pg_set_subtract_into(&remaining, &result[1].region);
    }
    bool const complete = pg_set_empty(&remaining);
    bool const last_round =
        complete || (options->fixed && (!options->repeat_fixed ||
                                        before == pg_set_count(&remaining)));
    if (options->incremental || options->fixed || complete ||
        options->visit_all) {
      /* The formatter only needs the shared vertex order. */
      release_predecessors(&order);
      if (!visit(result, &remaining, round, context)) {
        pm_error(error, "failed to write progress-measure output");
        goto cleanup;
      }
    }
    if (last_round) {
      succeeded = true;
      break;
    }
    if (seed_passes) {
      pg_set_move(&previous_odd_region, &result[PG_ODD].region);
    }
    pm_result_destroy(&result[0]);
    pm_result_destroy(&result[1]);
    if (options->fixed) {
      continue;
    }
    if (options->table) {
      if (!options->incremental || before == pg_set_count(&remaining)) {
        parameter_table_advance(&queue);
      }
    } else if (options->lexicographic) {
      /* A smaller remaining game may fit the same host. Advance the grid
       * only after this pair stops exposing new dominions. */
      if (options->incremental && pg_set_count(&remaining) < before) {
        continue;
      }
      if (!parameter_lex_advance(&parameters, queue.k_max, queue.t_max,
                                 options->skip_chain)) {
        pm_error(error,
                 "lexicographic search exhausted before covering the game");
        goto cleanup;
      }
    } else if (options->ratio) {
      if (!options->incremental || before == pg_set_count(&remaining)) {
        parameter_queue_advance(&queue);
      }
    } else if (options->algorithm == PM_STRAHLER) {
      if (parameters.k < queue.k_max) {
        parameter_queue_push(
            &queue, (PMParameters){.k = parameters.k + 1, .t = parameters.t});
      }
      if (parameters.t < queue.t_max) {
        parameter_queue_push(
            &queue, (PMParameters){.k = parameters.k, .t = parameters.t + 1});
      }
    } else {
      /* Oink advances the succinct bit budget after every incomplete round. */
      if (parameters.bits >= max_bits) {
        pm_error(error, "bit budget exhausted before covering the game");
        goto cleanup;
      }
      parameters.bits++;
    }
  }
cleanup:
  pm_result_destroy(&result[0]);
  pm_result_destroy(&result[1]);
  free(order.predecessors);
  free(order.vertices);
  pg_set_destroy(&remaining);
  pg_set_destroy(&previous_odd_region);
  pg_set_destroy(&known_won[PG_EVEN]);
  pg_set_destroy(&known_won[PG_ODD]);
  free(queue.heap);
  free(queue.seen);
  return succeeded;
}
