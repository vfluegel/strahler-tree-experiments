#include <stdio.h>
#include <stdlib.h>

#include "pg_attractor.h"
#include "zielonka.h"

#include "utils.h"

static void solver_error(ZielonkaError *error, char const *message) {
  if (error != nullptr && error->message[0] == '\0') {
    (void)snprintf(error->message, sizeof(error->message), "%s", message);
  }
}

[[nodiscard]] static bool initialize_result(ADResult *result,
                                            size_t const vertex_count) {
  *result = (ADResult){0};
  return pg_set_init(&result->region[PG_EVEN], vertex_count) &&
         pg_set_init(&result->region[PG_ODD], vertex_count);
}

[[nodiscard]] static bool domain_within_bound(PGGame const *game,
                                              PGSet const *domain,
                                              uint64_t const bound) {
  for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(domain, vertex + 1)) {
    if (game->vertices[vertex].priority > bound) {
      return false;
    }
  }
  return true;
}

typedef struct {
  ADTrace *observer;
  size_t *indices[2];
  size_t capacity[2];
  ADTracePath paths[2];
} TracePaths;

static void trace_return(TracePaths *paths, PGGame const *game,
                         PGSet const *domain, ADResult const *result,
                         PGPlayer const lower) {
  for (size_t player = 0; player < 2; player++) {
    if (result->decomposition[player] == nullptr) {
      AD_TRACE(paths->observer, .kind = AD_TRACE_PHASE,
               .player = (PGPlayer)player, .path = paths->paths[player],
               .name = "discard");
    }
    ad_trace_tree(paths->observer, game, &result->region[player],
                  &result->region[player], result->decomposition[player],
                  paths->paths[player]);
  }
  AD_TRACE(paths->observer, .kind = AD_TRACE_RETURN, .player = lower,
           .path = paths->paths[lower], .vertices = &result->region[lower],
           .subgame = domain);
}

typedef enum {
  FRAME_ENTER,
  FRAME_ITERATE,
  FRAME_DESCEND,
  FRAME_RETURN,
  FRAME_DONE,
  FRAME_ERROR
} FrameState;

typedef struct Frame {
  struct Frame *parent;
  PGSet const *domain;
  uint64_t bound;
  ADResult *result;
  PGSet residual, alpha_attractor, lower;
  ADNode *beta_accumulator;
  ADResult recursive;
} Frame;

static FrameState enter_frame(PGGame const *game, Frame *frame,
                              ZielonkaError *error, ZielonkaStats *stats,
                              TracePaths *paths) {
  PGPlayer const alpha = (PGPlayer)(frame->bound % 2);
  PGPlayer const beta = (PGPlayer)(1 - alpha);
  if (!initialize_result(frame->result, game->vertex_count)) {
    solver_error(error, "failed to allocate winning-region sets");
    return FRAME_ERROR;
  }
  if (pg_set_empty(frame->domain)) {
    return FRAME_DONE;
  }
  stats->calls++;
  if (paths != nullptr) {
    AD_TRACE(paths->observer, .kind = AD_TRACE_CALL, .player = alpha,
             .h = frame->bound, .path = paths->paths[alpha],
             .paths = {paths->paths[0], paths->paths[1]},
             .subgame = frame->domain);
    if (paths->observer->failed) {
      solver_error(error, "trace observer stopped the run");
      return FRAME_ERROR;
    }
  }
  if (!domain_within_bound(game, frame->domain, frame->bound) ||
      !pg_subgame_is_total(game, frame->domain)) {
    solver_error(error, "solver domain violates its bound or totality");
    return FRAME_ERROR;
  }

  if (frame->bound == 0) {
    ADNode *node = ad_node_create(PG_EVEN, 0, game->vertex_count);
    if (node == nullptr || !pg_set_clone(&node->top_attractor, frame->domain) ||
        !pg_set_clone(&frame->result->region[PG_EVEN], frame->domain)) {
      ad_node_destroy(node);
      solver_error(error, "failed to construct the bound-zero witness");
      return FRAME_ERROR;
    }
    frame->result->decomposition[PG_EVEN] = node;
    if (paths != nullptr) {
      trace_return(paths, game, frame->domain, frame->result, PG_EVEN);
      if (paths->observer->failed) {
        return FRAME_ERROR;
      }
    }
    return FRAME_DONE;
  }

  if (!pg_set_clone(&frame->residual, frame->domain)) {
    solver_error(error, "failed to allocate the subgame Gᵢ");
    return FRAME_ERROR;
  }
  frame->beta_accumulator =
      ad_node_create(beta, frame->bound + 1, game->vertex_count);
  if (frame->beta_accumulator == nullptr) {
    solver_error(error, "failed to allocate the decomposition accumulator");
    return FRAME_ERROR;
  }

  if (paths != nullptr) {
    ad_trace_tree(paths->observer, game, frame->domain, frame->domain,
                  frame->beta_accumulator, paths->paths[beta]);
    if (paths->observer->failed) {
      return FRAME_ERROR;
    }
  }
  return FRAME_ITERATE;
}

static FrameState begin_iteration(PGGame const *game, Frame *frame,
                                  ZielonkaError *error, ZielonkaStats *stats,
                                  TracePaths *paths) {
  PGPlayer const alpha = (PGPlayer)(frame->bound % 2);
  PGPlayer const beta = (PGPlayer)(1 - alpha);
  PGSet target = {0};
  if (!pg_set_init(&target, game->vertex_count) ||
      !pg_set_clone(&frame->lower, &frame->residual)) {
    solver_error(error, "failed to allocate an iteration set");
    goto iteration_failure;
  }
  for (size_t vertex = pg_set_next(&frame->residual, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(&frame->residual, vertex + 1)) {
    if (game->vertices[vertex].priority == frame->bound) {
      pg_set_add(&target, vertex);
    }
  }
  stats->attractors++;
  if (!pg_attractor(game, &frame->residual, &target, alpha,
                    &frame->alpha_attractor)) {
    solver_error(error, "failed to compute the top attractor");
    goto iteration_failure;
  }
  if (paths != nullptr) {
    AD_TRACE(paths->observer, .kind = AD_TRACE_ATTRACTOR, .player = alpha,
             .path = paths->paths[alpha], .name = "top", .target = &target,
             .vertices = &frame->alpha_attractor, .subgame = &frame->residual);
    if (paths->observer->failed) {
      goto iteration_failure;
    }
  }
  pg_set_subtract_into(&frame->lower, &frame->alpha_attractor);
  if (paths != nullptr && !pg_set_empty(&frame->lower)) {
    size_t length = paths->paths[beta].length;
    PUSH_OR(paths->indices[beta], length, paths->capacity[beta],
            frame->beta_accumulator->child_count, goto path_failure);
    paths->paths[beta] = (ADTracePath){paths->indices[beta], length};
  }
  pg_set_destroy(&target);
  return pg_set_empty(&frame->lower) ? FRAME_RETURN : FRAME_DESCEND;
path_failure:
  solver_error(error, "failed to allocate trace path");
iteration_failure:
  pg_set_destroy(&target);
  return FRAME_ERROR;
}

static FrameState finish_iteration(PGGame const *game, Frame *frame,
                                   ZielonkaError *error, ZielonkaStats *stats,
                                   TracePaths *paths) {
  PGPlayer const alpha = (PGPlayer)(frame->bound % 2);
  PGPlayer const beta = (PGPlayer)(1 - alpha);
  if (pg_set_empty(&frame->recursive.region[beta])) {
    ADNode *alpha_witness = frame->recursive.decomposition[alpha];
    frame->recursive.decomposition[alpha] = nullptr;
    if (alpha_witness == nullptr) {
      alpha_witness = ad_node_create(alpha, frame->bound, game->vertex_count);
    }
    if (alpha_witness == nullptr ||
        !pg_set_empty(&alpha_witness->top_attractor)) {
      ad_node_destroy(alpha_witness);
      solver_error(error, "invalid terminating alpha witness");
      return FRAME_ERROR;
    }
    pg_set_move(&alpha_witness->top_attractor, &frame->alpha_attractor);

    PGSet beta_region = {0};
    if (!pg_set_clone(&beta_region, frame->domain)) {
      ad_node_destroy(alpha_witness);
      solver_error(error, "failed to assemble the final winning regions");
      return FRAME_ERROR;
    }
    pg_set_subtract_into(&beta_region, &frame->residual);
    pg_set_move(&frame->result->region[alpha], &frame->residual);
    pg_set_move(&frame->result->region[beta], &beta_region);
    frame->result->decomposition[alpha] = alpha_witness;
    if (frame->beta_accumulator->child_count == 0) {
      ad_node_destroy(frame->beta_accumulator);
    } else {
      frame->result->decomposition[beta] = frame->beta_accumulator;
    }
    frame->beta_accumulator = nullptr;
    if (paths != nullptr) {
      trace_return(paths, game, frame->domain, frame->result, alpha);
      if (paths->observer->failed) {
        return FRAME_ERROR;
      }
    }
    return FRAME_DONE;
  }

  PGSet beta_attractor = {0};
  stats->attractors++;
  if (frame->recursive.decomposition[beta] == nullptr ||
      !pg_attractor(game, &frame->residual, &frame->recursive.region[beta],
                    beta, &beta_attractor) ||
      pg_set_empty(&beta_attractor) ||
      !pg_set_subset(&frame->recursive.region[beta], &beta_attractor) ||
      !pg_set_subset(&beta_attractor, &frame->residual)) {
    solver_error(error, "invalid nonterminal opponent dominion");
    pg_set_destroy(&beta_attractor);
    return FRAME_ERROR;
  }
  if (paths != nullptr) {
    ADTracePath side_path = paths->paths[beta];
    paths->indices[beta][side_path.length++] =
        frame->beta_accumulator->child_count;
    AD_TRACE(paths->observer, .kind = AD_TRACE_ATTRACTOR, .player = beta,
             .path = side_path, .name = "side",
             .target = &frame->recursive.region[beta],
             .vertices = &beta_attractor, .subgame = &frame->residual);
    if (paths->observer->failed) {
      pg_set_destroy(&beta_attractor);
      return FRAME_ERROR;
    }
  }
  ADChild child = {.subtree = frame->recursive.decomposition[beta]};
  frame->recursive.decomposition[beta] = nullptr;
  pg_set_move(&child.trap, &frame->recursive.region[beta]);
  pg_set_move(&child.attractor, &beta_attractor);
  if (child.subtree->player != beta ||
      child.subtree->priority_bound != frame->bound - 1 ||
      !ad_node_append_child(frame->beta_accumulator, &child)) {
    pg_set_destroy(&child.trap);
    pg_set_destroy(&child.attractor);
    ad_node_destroy(child.subtree);
    solver_error(error, "failed to append an opponent dominion");
    return FRAME_ERROR;
  }
  if (paths != nullptr) {
    AD_TRACE(paths->observer, .kind = AD_TRACE_PHASE, .player = alpha,
             .path = paths->paths[alpha], .name = "discard");
    ad_trace_tree(paths->observer, game, frame->domain, frame->domain,
                  frame->beta_accumulator, paths->paths[beta]);
    if (paths->observer->failed) {
      return FRAME_ERROR;
    }
  }
  size_t const previous_size = pg_set_count(&frame->residual);
  pg_set_subtract_into(&frame->residual,
                       &frame->beta_accumulator
                            ->children[frame->beta_accumulator->child_count - 1]
                            .attractor);
  if (pg_set_count(&frame->residual) >= previous_size) {
    solver_error(error, "opponent attractor did not shrink the subgame Gᵢ");
    return FRAME_ERROR;
  }

  if (!pg_set_empty(&frame->residual)) {
    return FRAME_ITERATE;
  }
  if (!pg_set_clone(&frame->result->region[beta], frame->domain)) {
    solver_error(error, "failed to store the final opponent winning region");
    return FRAME_ERROR;
  }
  frame->result->decomposition[beta] = frame->beta_accumulator;
  frame->beta_accumulator = nullptr;
  if (paths != nullptr) {
    trace_return(paths, game, frame->domain, frame->result, alpha);
    if (paths->observer->failed) {
      return FRAME_ERROR;
    }
  }
  return FRAME_DONE;
}

static void clear_iteration(Frame *frame) {
  pg_set_destroy(&frame->alpha_attractor);
  pg_set_destroy(&frame->lower);
  ad_result_destroy(&frame->recursive);
}

static void clear_frame(Frame *frame) {
  clear_iteration(frame);
  ad_node_destroy(frame->beta_accumulator);
  pg_set_destroy(&frame->residual);
}

/* Child domains and result slots live in their suspended parent frame. */
static bool solve(PGGame const *game, PGSet const *domain, uint64_t bound,
                  ADResult *result, ZielonkaError *error, ZielonkaStats *stats,
                  TracePaths *paths) {
  Frame root = {.domain = domain, .bound = bound, .result = result};
  Frame *frame = &root;
  FrameState state = FRAME_ENTER;
  for (;;) {
    switch (state) {
    case FRAME_ENTER:
      state = enter_frame(game, frame, error, stats, paths);
      break;
    case FRAME_ITERATE:
      state = begin_iteration(game, frame, error, stats, paths);
      break;
    case FRAME_DESCEND: {
      Frame *child = calloc(1, sizeof(*child));
      if (child == nullptr) {
        solver_error(error, "failed to allocate Zielonka call frame");
        state = FRAME_ERROR;
        break;
      }
      *child = (Frame){.parent = frame,
                       .domain = &frame->lower,
                       .bound = frame->bound - 1,
                       .result = &frame->recursive};
      frame = child;
      state = FRAME_ENTER;
      break;
    }
    case FRAME_RETURN:
      state = finish_iteration(game, frame, error, stats, paths);
      clear_iteration(frame);
      break;
    case FRAME_DONE:
    case FRAME_ERROR: {
      Frame *parent = frame->parent;
      clear_frame(frame);
      if (parent == nullptr) {
        if (state == FRAME_ERROR) {
          ad_result_destroy(result);
        }
        return state == FRAME_DONE;
      }
      free(frame);
      frame = parent;
      if (state == FRAME_DONE) {
        if (paths != nullptr) {
          paths->paths[1 - frame->bound % 2].length--;
        }
        state = FRAME_RETURN;
      }
      break;
    }
    }
  }
}

[[nodiscard]] static bool
decompose_trace(PGGame const *game, PGSet const *domain, uint64_t const bound,
                ADResult *result, ZielonkaStats *stats, ZielonkaError *error,
                ADTrace *trace) {
  ZielonkaStats local = {0};
  if (stats == nullptr) {
    stats = &local;
  }
  *stats = (ZielonkaStats){0};
  if (error != nullptr) {
    *error = (ZielonkaError){0};
  }
  if (game == nullptr || domain == nullptr || result == nullptr ||
      domain->bit_count != game->vertex_count || bound == UINT64_MAX) {
    solver_error(error, "invalid solver input or maximum priority bound");
    return false;
  }
  *result = (ADResult){0};
  TracePaths paths = {.observer = trace};
  bool const solved = solve(game, domain, bound, result, error, stats,
                            trace == nullptr ? nullptr : &paths);
  free(paths.indices[0]);
  free(paths.indices[1]);
  if (!solved) {
    return false;
  }
  if (!pg_set_init(&result->unresolved, game->vertex_count)) {
    solver_error(error, "failed to allocate the unresolved set");
    ad_result_destroy(result);
    return false;
  }
  return true;
}

bool zielonka_decompose(PGGame const *game, PGSet const *domain,
                        uint64_t const bound, ADResult *result,
                        ZielonkaError *error) {
  return zielonka_decompose_stats(game, domain, bound, result, nullptr, error);
}

bool zielonka_decompose_stats(PGGame const *game, PGSet const *domain,
                              uint64_t const bound, ADResult *result,
                              ZielonkaStats *stats, ZielonkaError *error) {
  return zielonka_decompose_trace(game, domain, bound, result, stats, error,
                                  nullptr);
}

bool zielonka_decompose_trace(PGGame const *game, PGSet const *domain,
                              uint64_t const bound, ADResult *result,
                              ZielonkaStats *stats, ZielonkaError *error,
                              ADTrace *trace) {
  if (trace != nullptr) {
    trace->nesting++;
  }
  bool success =
      decompose_trace(game, domain, bound, result, stats, error, trace);
  if (trace != nullptr) {
    if (--trace->nesting == 0 && success) {
      AD_TRACE(trace, .kind = AD_TRACE_RESULT, .result = result);
    }
    if (success && trace->failed) {
      ad_result_destroy(result);
      solver_error(error, "trace observer stopped the run");
      success = false;
    }
  }
  return success;
}
