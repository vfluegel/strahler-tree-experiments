#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ad_reach.h"
#include "ad_sym.h"
#include "pg_attractor.h"
#include "utils.h"

/* A position is a node and H/T/S (regular/minus/plus), even in the implicit
 * n-ary hosts. Node indices stay stable when a new child is needed. */
typedef struct {
  size_t node;
  ADPositionKind kind;
} Label;

typedef struct {
  size_t regular, minus, after;
} Ordinal;

typedef struct {
  PGGame const *game;
  ADLiftTree tree[2];
  size_t capacity[2];
  Label *labels[2];
  Ordinal *ordinals[2];
  size_t generation[2];
  bool memory;
  size_t arity;
  PGSet safe;
  PGSet lower;
  PGSet checked;
  ADSymStats *stats;
  bool count_ranks;
  ADTrace *trace;
} Sym;

/* Both rank checks and final labelling use the same depth-first order. */
static size_t number_positions(ADLiftTree *tree, Ordinal *ordinals) {
  size_t position = 0, index = 0;
  for (;;) {
    ADLiftNode *node = &tree->nodes[index];
    if (ordinals) {
      ordinals[index].regular = position++;
      ordinals[index].minus = position++;
    } else {
      node->regular = position++;
      node->minus_inf = position++;
      tree->positions[node->regular] =
          (ADPosition){AD_POS_REGULAR, true, node->level, index};
      tree->positions[node->minus_inf] =
          (ADPosition){AD_POS_MINUS_INF, node->level != 0,
                       node->level ? node->level - 1 : 0, index};
    }
    if (node->first_child != SIZE_MAX) {
      index = node->first_child;
      continue;
    }
    for (;;) {
      if (ordinals) {
        ordinals[index].after = position;
      } else {
        node->after = position;
      }
      if (index == 0) {
        return position;
      }
      if (!ordinals) {
        tree->positions[position] =
            (ADPosition){AD_POS_PLUS, true, node->level + 1, index};
      }
      position++;
      if (node->next_sibling != SIZE_MAX) {
        index = node->next_sibling;
        break;
      }
      index = node->parent;
      node = &tree->nodes[index];
    }
  }
}

/* Rebuild on every host growth. In particular, appending a sibling changes
 * ordinals in other subtrees even though structured node IDs stay stable. */
static ADReach *rank_view(Sym *state, PGSet const *domain,
                          PGPlayer const player) {
  if (state->trace != nullptr || ad_reach_scalar_requested() ||
      pg_set_count(domain) < 64 || !pg_subgame_is_total(state->game, domain)) {
    return nullptr;
  }
  ADLiftTree *tree = state->tree + player;
  if (tree->node_count > SIZE_MAX / sizeof(Ordinal)) {
    return nullptr;
  }
  if (state->generation[player] != tree->node_count) {
    Ordinal *ordinals = malloc(tree->node_count * sizeof(*ordinals));
    if (ordinals == nullptr) {
      return nullptr;
    }
    (void)number_positions(tree, ordinals);
    free(state->ordinals[player]);
    state->ordinals[player] = ordinals;
    state->generation[player] = tree->node_count;
  }
  char const *choice = getenv("STRAHLER_AD_BACKEND");
  /* A recursive domain is checked once: its packed adjacency cannot be
   * amortized across lifting snapshots. Keep SIMD selectable for comparison. */
  if (choice == nullptr || strcmp(choice, "auto") == 0) {
    choice = "fused";
  }
  ADReach *work = ad_reach_create_backend(state->game, domain, player, choice);
  if (work == nullptr) {
    return nullptr;
  }
  ADReachLabel *labels = ad_reach_labels(work);
  for (size_t v = pg_set_next(domain, 0); v != SIZE_MAX;
       v = pg_set_next(domain, v + 1)) {
    Label const label = state->labels[player][v];
    Ordinal const ordinal = state->ordinals[player][label.node];
    labels[v] = (ADReachLabel){
        .rank = label.kind == AD_POS_REGULAR     ? ordinal.regular
                : label.kind == AD_POS_MINUS_INF ? ordinal.minus
                                                 : ordinal.after,
        .after = ordinal.after,
        .kind = label.kind == AD_POS_REGULAR ? AD_REACH_REGULAR
                : label.node == 0 && label.kind == AD_POS_PLUS ? AD_REACH_TOP
                                                               : AD_REACH_LAZY};
  }
  if (state->count_ranks) {
    PGSet lazy = {0};
    if (!pg_set_init(&lazy, 3 * tree->node_count)) {
      ad_reach_destroy(work);
      return nullptr;
    }
    for (size_t v = pg_set_next(domain, 0); v != SIZE_MAX;
         v = pg_set_next(domain, v + 1)) {
      if (labels[v].kind == AD_REACH_LAZY) {
        pg_set_add(&lazy, labels[v].rank);
      }
    }
    state->stats->attractors += pg_set_count(&lazy);
    pg_set_destroy(&lazy);
  }
  ad_reach_compute(work);
  return work;
}

static void sym_error(ADLiftError *error, char const *message) {
  if (error != nullptr && error->message[0] == '\0') {
    (void)snprintf(error->message, sizeof(error->message), "%s", message);
  }
}

/* S at the root is TOP. For different nodes, compare their paths at the first
 * different sibling; sibling indices increase in creation order. */
[[nodiscard]] static int compare(ADLiftTree const *tree, Label const left,
                                 Label const right) {
  if (left.node == right.node) {
    return left.kind < right.kind ? -1 : left.kind > right.kind ? 1 : 0;
  }
  size_t first = left.node;
  size_t second = right.node;
  while (tree->nodes[first].level < tree->nodes[second].level) {
    first = tree->nodes[first].parent;
  }
  while (tree->nodes[second].level < tree->nodes[first].level) {
    second = tree->nodes[second].parent;
  }
  if (first == second) {
    if (first == left.node) {
      return left.kind == AD_POS_PLUS ? 1 : -1;
    }
    return right.kind == AD_POS_PLUS ? -1 : 1;
  }
  while (tree->nodes[first].parent != tree->nodes[second].parent) {
    first = tree->nodes[first].parent;
    second = tree->nodes[second].parent;
  }
  return first < second ? -1 : 1;
}

[[nodiscard]] static bool in_core(Sym const *state, PGPlayer const player,
                                  size_t const node, size_t const vertex) {
  Label const label = state->labels[player][vertex];
  return compare(state->tree + player, label, (Label){node, AD_POS_REGULAR}) >=
             0 &&
         compare(state->tree + player, label, (Label){node, AD_POS_PLUS}) < 0;
}

[[nodiscard]] static bool attract(Sym *state, PGSet const *domain,
                                  PGSet const *target, PGPlayer const player,
                                  PGSet *result, size_t const node,
                                  char const *kind) {
  state->stats->attractors++;
  bool const success =
      pg_attractor(state->game, domain, target, player, result);
  if (success && state->trace != nullptr) {
    ad_trace_host_event(state->trace, state->tree + player, node,
                        (ADTraceEvent){.kind = AD_TRACE_ATTRACTOR,
                                       .player = player,
                                       .name = kind,
                                       .target = target,
                                       .vertices = result,
                                       .subgame = domain},
                        nullptr, 0);
  }
  return success && (state->trace == nullptr || !state->trace->failed);
}

/* Proposition 7.2.1, restricted to this call's subgame. Failure to satisfy a
 * condition is distinct from failure to allocate an attractor. */
[[nodiscard]] static bool is_ad_scalar(Sym *state, PGSet const *domain,
                                       PGPlayer const player, size_t const node,
                                       bool *valid) {
  *valid = false;
  pg_set_clear(&state->checked);
  for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(domain, vertex + 1)) {
    if (!in_core(state, player, node, vertex)) {
      return true;
    }
    if (pg_set_contains(&state->checked, vertex)) {
      continue;
    }
    Label const label = state->labels[player][vertex];
    if (label.kind == AD_POS_REGULAR) {
      bool const owned = state->game->vertices[vertex].owner == player;
      bool allowed = !owned;
      for (size_t edge = state->game->succ_offsets[vertex];
           edge < state->game->succ_offsets[vertex + 1]; edge++) {
        size_t const successor = state->game->successors[edge];
        if (!pg_set_contains(domain, successor)) {
          continue;
        }
        bool const inside =
            compare(state->tree + player, state->labels[player][successor],
                    (Label){label.node, AD_POS_PLUS}) < 0;
        if (inside == owned) {
          allowed = owned;
          break;
        }
      }
      if (!allowed) {
        return true;
      }
      continue;
    }
    pg_set_clear(&state->safe);
    pg_set_clear(&state->lower);
    for (size_t other = pg_set_next(domain, 0); other != SIZE_MAX;
         other = pg_set_next(domain, other + 1)) {
      int const order =
          compare(state->tree + player, state->labels[player][other], label);
      if (order <= 0) {
        pg_set_add(&state->safe, other);
      }
      if (order < 0) {
        pg_set_add(&state->lower, other);
      }
    }
    PGSet attracted = {0};
    state->stats->attractors++;
    if (!pg_attractor_through(state->game, domain, &state->safe, &state->lower,
                              player, &attracted)) {
      return false;
    }
    if (state->trace != nullptr) {
      ad_trace_host_event(state->trace, state->tree + player, label.node,
                          (ADTraceEvent){.kind = AD_TRACE_ATTRACTOR,
                                         .player = player,
                                         .name = "side",
                                         .target = &state->lower,
                                         .vertices = &attracted,
                                         .subgame = domain,
                                         .safe = &state->safe},
                          nullptr, 0);
      if (state->trace->failed) {
        pg_set_destroy(&attracted);
        return false;
      }
    }
    bool reached = true;
    for (size_t other = vertex; other != SIZE_MAX;
         other = pg_set_next(domain, other + 1)) {
      Label const current = state->labels[player][other];
      if (current.node == label.node && current.kind == label.kind) {
        pg_set_add(&state->checked, other);
        if (!pg_set_contains(&attracted, other)) {
          reached = false;
        }
      }
    }
    pg_set_destroy(&attracted);
    if (!reached) {
      return true;
    }
  }
  *valid = true;
  return true;
}

[[nodiscard]] static bool is_ad_impl(Sym *state, PGSet const *domain,
                                     PGPlayer const player, size_t const node,
                                     bool *valid) {
  ADReach *work = rank_view(state, domain, player);
  if (work == nullptr) {
    return is_ad_scalar(state, domain, player, node, valid);
  }
  unsigned char const *good = ad_reach_good(work);
  *valid = false;
  pg_set_clear(&state->checked);
  /* Replay can stop early, but the rank view evaluated every lazy fibre. */
  for (size_t v = pg_set_next(domain, 0); v != SIZE_MAX;
       v = pg_set_next(domain, v + 1)) {
    if (!in_core(state, player, node, v)) {
      goto done;
    }
    if (pg_set_contains(&state->checked, v)) {
      continue;
    }
    Label const label = state->labels[player][v];
    if (label.kind == AD_POS_REGULAR) {
      if (!good[v]) {
        goto done;
      }
      continue;
    }
    bool reached = true;
    for (size_t other = v; other != SIZE_MAX;
         other = pg_set_next(domain, other + 1)) {
      Label const current = state->labels[player][other];
      if (current.node == label.node && current.kind == label.kind) {
        pg_set_add(&state->checked, other);
        reached &= good[other] != 0;
      }
    }
    if (!reached) {
      goto done;
    }
  }
  *valid = true;
done:
  if (getenv("STRAHLER_BACKEND_REPORT") != nullptr) {
    fprintf(stderr, "AD symmetric recursive rank check: %zu vertices\n",
            pg_set_count(domain));
  }
  ad_reach_destroy(work);
  return true;
}

[[nodiscard]] static bool is_ad(Sym *state, PGSet const *domain,
                                PGPlayer const player, size_t const node,
                                bool *valid) {
  if (!is_ad_impl(state, domain, player, node, valid)) {
    return false;
  }
  if (state->trace != nullptr) {
    ad_trace_host_event(
        state->trace, state->tree + player, node,
        (ADTraceEvent){.kind = AD_TRACE_CHECK,
                       .player = player,
                       .subgame = domain,
                       .valid = *valid,
                       .name = *valid ? "valid restricted labelling"
                                      : "restricted labelling condition fails"},
        nullptr, 0);
  }
  return state->trace == nullptr || !state->trace->failed;
}

[[nodiscard]] static size_t add_node(Sym *state, PGPlayer const player,
                                     uint64_t const level,
                                     size_t const parent) {
  ADLiftTree *tree = state->tree + player;
  if (tree->node_count == state->capacity[player]) {
    ArrayGrowth const growth = grow_array(tree->nodes, state->capacity[player],
                                          sizeof(tree->nodes[0]));
    if (!growth.succeeded) {
      return SIZE_MAX;
    }
    tree->nodes = growth.data;
    state->capacity[player] = growth.capacity;
  }
  size_t const index = tree->node_count++;
  tree->nodes[index] = (ADLiftNode){.level = level,
                                    .parent = parent,
                                    .first_child = SIZE_MAX,
                                    .next_sibling = SIZE_MAX};
  if (parent != SIZE_MAX) {
    tree->nodes[parent].child_count++;
  }
  return index;
}

[[nodiscard]] static bool first_child(Sym *state, PGPlayer const player,
                                      size_t const node, size_t *child) {
  ADLiftTree *tree = state->tree + player;
  *child = tree->nodes[node].first_child;
  if (*child == SIZE_MAX && state->memory && tree->nodes[node].level >= 2) {
    *child = add_node(state, player, tree->nodes[node].level - 2, node);
    if (*child == SIZE_MAX) {
      return false;
    }
    tree->nodes[node].first_child = *child;
  }
  return true;
}

[[nodiscard]] static bool next_sibling(Sym *state, PGPlayer const player,
                                       size_t const node, size_t *sibling) {
  ADLiftTree *tree = state->tree + player;
  *sibling = tree->nodes[node].next_sibling;
  size_t const parent = tree->nodes[node].parent;
  if (*sibling == SIZE_MAX && state->memory && parent != SIZE_MAX &&
      tree->nodes[parent].child_count < state->arity) {
    *sibling = add_node(state, player, tree->nodes[node].level, parent);
    if (*sibling == SIZE_MAX) {
      return false;
    }
    tree->nodes[node].next_sibling = *sibling;
  }
  return true;
}

/* Proposition 7.2.3's ⊕: choose H, T or S by priority. The printed unions
 * with H in the definitions of T/S are read as unions with T/S respectively. */
[[nodiscard]] static Label assign(Sym const *state, PGPlayer const player,
                                  size_t const node, size_t const vertex) {
  uint64_t const priority = state->game->vertices[vertex].priority;
  uint64_t const level = state->tree[player].nodes[node].level;
  return (Label){node, priority == level  ? AD_POS_REGULAR
                       : priority < level ? AD_POS_MINUS_INF
                                          : AD_POS_PLUS};
}

/* smallMove on one T or S fibre, limited to this recursive subgame. */
[[nodiscard]] static bool move(Sym *state, PGSet const *domain,
                               PGPlayer const player, size_t const node,
                               ADPositionKind const kind,
                               PGSet const *attracted) {
  state->stats->moves++;
  size_t destination = SIZE_MAX;
  bool located = false;
  for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(domain, vertex + 1)) {
    Label *label = state->labels[player] + vertex;
    if (label->node != node || label->kind != kind ||
        pg_set_contains(attracted, vertex)) {
      continue;
    }
    if (!located) {
      bool const found = kind == AD_POS_MINUS_INF
                             ? first_child(state, player, node, &destination)
                             : next_sibling(state, player, node, &destination);
      if (!found) {
        return false;
      }
      located = true;
    }
    if (destination != SIZE_MAX) {
      *label = assign(state, player, destination, vertex);
    } else {
      size_t const side = kind == AD_POS_MINUS_INF
                              ? node
                              : state->tree[player].nodes[node].parent;
      if (side == SIZE_MAX) {
        return false;
      }
      *label = (Label){side, AD_POS_PLUS};
    }
    if (state->trace != nullptr) {
      ad_trace_label(state->trace, state->tree + player, vertex, label->node,
                     label->kind, AD_TRACE_LABELS, 0, 0);
      if (state->trace->failed) {
        return false;
      }
    }
  }
  return true;
}

/* Remark 5: pointwise max with η^S is the minimal inflationary Set. */
static void set_side(Sym *state, PGSet const *vertices, PGPlayer const player,
                     size_t const node) {
  state->stats->sets++;
  Label const side = {node, AD_POS_PLUS};
  for (size_t vertex = pg_set_next(vertices, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(vertices, vertex + 1)) {
    Label *label = state->labels[player] + vertex;
    if (compare(state->tree + player, *label, side) < 0) {
      *label = side;
      if (state->trace != nullptr) {
        ad_trace_label(state->trace, state->tree + player, vertex, label->node,
                       label->kind, AD_TRACE_LABELS, 0, 0);
        if (state->trace->failed) {
          return;
        }
      }
    }
  }
}

typedef struct SymFrame {
  struct SymFrame *parent;
  PGSet *domain;
  PGPlayer player;
  size_t node, opponent_node, child;
  PGSet target, top, subgame, side;
} SymFrame;
typedef enum {
  SYM_ENTER,
  SYM_ITERATE,
  SYM_DESCEND,
  SYM_RETURN,
  SYM_DONE,
  SYM_ERROR
} SymStep;

static SymStep sym_enter(Sym *state, SymFrame *frame) {
  if (state->trace) {
    ad_trace_host_event(
        state->trace, state->tree + frame->player, frame->node,
        (ADTraceEvent){.kind = AD_TRACE_CALL,
                       .player = frame->player,
                       .h = state->tree[frame->player].nodes[frame->node].level,
                       .subgame = frame->domain},
        state->tree + (1 - frame->player), frame->opponent_node);
    if (state->trace->failed) {
      return SYM_ERROR;
    }
  }
  state->stats->calls++;
  PGPlayer const opponent = (PGPlayer)(1 - frame->player);
  assert(pg_subgame_is_total(state->game, frame->domain));
  bool higher_side = false;
  for (size_t vertex = pg_set_next(frame->domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(frame->domain, vertex + 1)) {
    assert(in_core(state, frame->player, frame->node, vertex));
    Label const label = state->labels[opponent][vertex];
    int const order = compare(state->tree + opponent, label,
                              (Label){frame->opponent_node, AD_POS_PLUS});
    assert(compare(state->tree + opponent, label,
                   (Label){frame->opponent_node, AD_POS_REGULAR}) >= 0 &&
           order <= 0);
    higher_side |= order == 0;
  }
  state->stats->higher_side_calls += higher_side;
  bool valid = false;
  if (!is_ad(state, frame->domain, frame->player, frame->node, &valid)) {
    return SYM_ERROR;
  }
  if (valid) {
    set_side(state, frame->domain, opponent, frame->opponent_node);
    return SYM_DONE;
  }
  if (!is_ad(state, frame->domain, opponent, frame->opponent_node, &valid)) {
    return SYM_ERROR;
  }
  if (valid) {
    set_side(state, frame->domain, frame->player, frame->node);
    pg_set_clear(frame->domain);
    return SYM_DONE;
  }
  if (!first_child(state, opponent, frame->opponent_node, &frame->child)) {
    return SYM_ERROR;
  }
  if (!pg_set_init(&frame->target, state->game->vertex_count) ||
      !pg_set_init(&frame->subgame, state->game->vertex_count)) {
    return SYM_ERROR;
  }
  return SYM_ITERATE;
}

static SymStep sym_iteration(Sym *state, SymFrame *frame) {
  PGPlayer opponent = (PGPlayer)(1 - frame->player);
  if (frame->child == SIZE_MAX || pg_set_empty(frame->domain)) {
    return SYM_DONE;
  }
  pg_set_clear(&frame->target);
  for (size_t vertex = pg_set_next(frame->domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(frame->domain, vertex + 1)) {
    if (state->game->vertices[vertex].priority ==
        state->tree[frame->player].nodes[frame->node].level) {
      pg_set_add(&frame->target, vertex);
    }
  }
  if (!attract(state, frame->domain, &frame->target, frame->player, &frame->top,
               frame->node, "top") ||
      !move(state, frame->domain, frame->player, frame->node, AD_POS_MINUS_INF,
            &frame->top)) {
    return SYM_ERROR;
  }
  pg_set_clear(&frame->target);
  for (size_t vertex = pg_set_next(&frame->top, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(&frame->top, vertex + 1)) {
    if (in_core(state, opponent, frame->child, vertex)) {
      pg_set_add(&frame->target, vertex);
    }
  }
  set_side(state, &frame->target, opponent, frame->child);
  pg_set_clear(&frame->subgame);
  for (size_t vertex = pg_set_next(frame->domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(frame->domain, vertex + 1)) {
    if (in_core(state, opponent, frame->child, vertex)) {
      pg_set_add(&frame->subgame, vertex);
    }
  }
  /* Close stale children to total traps; see docs/symmetric.md for the
   * corrected Lemma 8.2.1 entry invariant and the upper-bound argument. */
  pg_set_clear(&frame->target);
  pg_set_union_into(&frame->target, frame->domain);
  pg_set_subtract_into(&frame->target, &frame->subgame);
  PGSet escaping = {0};
  if (!attract(state, frame->domain, &frame->target, frame->player, &escaping,
               frame->node, "side")) {
    pg_set_destroy(&escaping);
    return SYM_ERROR;
  }
  pg_set_intersect_into(&escaping, &frame->subgame);
  set_side(state, &escaping, opponent, frame->child);
  pg_set_subtract_into(&frame->subgame, &escaping);
  pg_set_destroy(&escaping);
  return pg_set_empty(&frame->subgame) ? SYM_RETURN : SYM_DESCEND;
}

static SymStep sym_return(Sym *state, SymFrame *frame) {
  PGPlayer opponent = (PGPlayer)(1 - frame->player);
  bool valid = false;
  if (!attract(state, frame->domain, &frame->subgame, opponent, &frame->side,
               frame->child, "side") ||
      !move(state, frame->domain, opponent, frame->child, AD_POS_PLUS,
            &frame->side)) {
    return SYM_ERROR;
  }
  pg_set_clear(&frame->target);
  for (size_t vertex = pg_set_next(&frame->side, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(&frame->side, vertex + 1)) {
    if (in_core(state, frame->player, frame->node, vertex)) {
      pg_set_add(&frame->target, vertex);
    }
  }
  set_side(state, &frame->target, frame->player, frame->node);
  pg_set_subtract_into(frame->domain, &frame->side);
  /* Alg. 8 line 27 means G_{i+1}, as required by Lemma 8.2.1(c). */
  if (state->memory) {
    if (!is_ad(state, frame->domain, frame->player, frame->node, &valid)) {
      return SYM_ERROR;
    }
    if (valid) {
      set_side(state, frame->domain, opponent, frame->opponent_node);
      return SYM_DONE;
    }
  }
  if (!next_sibling(state, opponent, frame->child, &frame->child)) {
    return SYM_ERROR;
  }
  return SYM_ITERATE;
}

/* Algorithms 8/9 alternate players. The child modifies the suspended frame's
 * subgame in place, returning its separator to the next smallMove. */
static bool solve(Sym *state, PGSet *domain, PGPlayer player, size_t node,
                  size_t opponent_node) {
  SymFrame root = {.domain = domain,
                   .player = player,
                   .node = node,
                   .opponent_node = opponent_node};
  SymFrame *frame = &root;
  SymStep step = SYM_ENTER;
  for (;;) {
    switch (step) {
    case SYM_ENTER:
      step = sym_enter(state, frame);
      break;
    case SYM_ITERATE:
      step = sym_iteration(state, frame);
      break;
    case SYM_RETURN:
      step = sym_return(state, frame);
      break;
    case SYM_DESCEND: {
      SymFrame *child = calloc(1, sizeof(*child));
      if (child == nullptr) {
        step = SYM_ERROR;
        break;
      }
      *child = (SymFrame){.parent = frame,
                          .domain = &frame->subgame,
                          .player = (PGPlayer)(1 - frame->player),
                          .node = frame->child,
                          .opponent_node = frame->node};
      frame = child;
      step = SYM_ENTER;
      break;
    }
    case SYM_DONE:
    case SYM_ERROR: {
      if (step == SYM_DONE && state->trace) {
        ad_trace_host_event(state->trace, state->tree + frame->player,
                            frame->node,
                            (ADTraceEvent){.kind = AD_TRACE_RETURN,
                                           .player = frame->player,
                                           .vertices = frame->domain},
                            nullptr, 0);
        if (state->trace->failed) {
          step = SYM_ERROR;
        }
      }
      pg_set_destroy(&frame->target);
      pg_set_destroy(&frame->top);
      pg_set_destroy(&frame->subgame);
      pg_set_destroy(&frame->side);
      if (frame == &root) {
        return step == SYM_DONE;
      }
      SymFrame *parent = frame->parent;
      free(frame);
      frame = parent;
      if (step == SYM_DONE) {
        step = SYM_RETURN;
      }
      break;
    }
    }
  }
}

[[nodiscard]] static bool
sym_solve_trace(PGGame const *game, PGSet const *domain,
                ADLiftTree const *hosts, bool const verify, ADResult *result,
                ADSymStats *stats, ADLiftError *error, ADTrace *trace) {
  if (error != nullptr) {
    *error = (ADLiftError){0};
  }
  if (result != nullptr) {
    *result = (ADResult){0};
  }
  ADSymStats local = {0};
  if (stats == nullptr) {
    stats = &local;
  }
  *stats = (ADSymStats){0};
  if (game == nullptr || domain == nullptr || result == nullptr ||
      domain->bit_count != game->vertex_count ||
      game->vertex_count > SIZE_MAX / sizeof(Label) ||
      !pg_subgame_is_total(game, domain)) {
    sym_error(error, "invalid symmetric solver input");
    return false;
  }
  Sym state = {.game = game,
               .memory = hosts == nullptr,
               .arity = pg_set_count(domain),
               .stats = stats,
               .count_ranks = stats != &local,
               .trace = trace};
  PGSet separator = {0};
  uint64_t maximum = 0;
  for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(domain, vertex + 1)) {
    if (game->vertices[vertex].priority > maximum) {
      maximum = game->vertices[vertex].priority;
    }
  }
  if (maximum == UINT64_MAX) {
    sym_error(error, "opponent root level exceeds UINT64_MAX");
    return false;
  }
  if (!pg_set_clone(&separator, domain) ||
      !pg_set_init(&state.safe, game->vertex_count) ||
      !pg_set_init(&state.lower, game->vertex_count) ||
      !pg_set_init(&state.checked, game->vertex_count) ||
      !pg_set_clone(&result->unresolved, domain)) {
    goto failure;
  }
  for (size_t player = 0; player < 2; player++) {
    ADLiftTree *tree = state.tree + player;
    tree->player = (PGPlayer)player;
    if (hosts == nullptr) {
      uint64_t const level = maximum % 2 == player ? maximum : maximum + 1;
      if (add_node(&state, (PGPlayer)player, level, SIZE_MAX) == SIZE_MAX) {
        goto failure;
      }
    } else {
      ADLiftTree const *host = hosts + player;
      if (host->nodes == nullptr || host->node_count == 0 ||
          host->node_count > SIZE_MAX / (3 * sizeof(ADPosition)) ||
          host->player != player || host->nodes[0].level < maximum ||
          host->nodes[0].level % 2 != player) {
        sym_error(error, "invalid symmetric host");
        goto failure;
      }
      tree->node_count = host->node_count;
      tree->nodes = malloc(tree->node_count * sizeof(tree->nodes[0]));
      if (tree->nodes == nullptr) {
        goto failure;
      }
      memcpy(tree->nodes, host->nodes,
             tree->node_count * sizeof(tree->nodes[0]));
    }
  }
  /* Shaving can remove the highest priorities, but supplied hosts keep their
   * roots. The lower root still identifies the player who moves first. */
  uint64_t top = maximum;
  if (hosts != nullptr) {
    uint64_t const even = hosts[PG_EVEN].nodes[0].level;
    uint64_t const odd = hosts[PG_ODD].nodes[0].level;
    top = even < odd ? even : odd;
    uint64_t const higher = even < odd ? odd : even;
    if (higher - top != 1) {
      sym_error(error, "symmetric host root levels must be adjacent");
      goto failure;
    }
  }
  for (size_t player = 0; player < 2; player++) {
    ADLiftTree const *tree = state.tree + player;
    state.labels[player] =
        calloc(game->vertex_count == 0 ? 1 : game->vertex_count, sizeof(Label));
    if (state.labels[player] == nullptr ||
        !pg_set_init(result->region + player, game->vertex_count)) {
      goto failure;
    }
    AD_TRACE(trace, .kind = AD_TRACE_PHASE, .player = (PGPlayer)player,
             .name = "labels_reset");
    for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
         vertex = pg_set_next(domain, vertex + 1)) {
      state.labels[player][vertex] =
          assign(&state, (PGPlayer)player, 0, vertex);
      if (trace != nullptr) {
        Label const label = state.labels[player][vertex];
        ad_trace_label(trace, tree, vertex, label.node, label.kind,
                       AD_TRACE_LABELS, 0, 0);
        if (trace->failed) {
          goto failure;
        }
      }
    }
  }
  /* The upper root has no highest-priority vertices. Its empty top attractor
   * must be moved before visiting its children (Lemma 8.2.1's call invariant).
   */
  PGPlayer const first = top % 2 == 0 ? PG_EVEN : PG_ODD;
  PGPlayer const upper = (PGPlayer)(1 - first);
  if (!pg_set_empty(domain) &&
      !move(&state, domain, upper, 0, AD_POS_MINUS_INF, &state.lower)) {
    goto failure;
  }
  if (!pg_set_empty(domain) && !solve(&state, &separator, first, 0, 0)) {
    goto failure;
  }
  stats->separator = first == PG_EVEN
                         ? pg_set_count(&separator)
                         : pg_set_count(domain) - pg_set_count(&separator);
  for (size_t player = 0; player < 2; player++) {
    ADLiftTree *tree = state.tree + player;
    if (tree->node_count > SIZE_MAX / (3 * sizeof(ADPosition))) {
      goto failure;
    }
    tree->position_count = 3 * tree->node_count;
    tree->positions = calloc(tree->position_count, sizeof(tree->positions[0]));
    ADLiftLabelling labelling = {.vertex_count = game->vertex_count};
    labelling.labels =
        malloc((game->vertex_count == 0 ? 1 : game->vertex_count) *
               sizeof(labelling.labels[0]));
    if (tree->positions == nullptr || labelling.labels == nullptr ||
        !pg_set_init(&labelling.dominion, game->vertex_count)) {
      ad_lift_labelling_destroy(&labelling);
      goto failure;
    }
    size_t position = number_positions(tree, nullptr);
    tree->top = position;
    tree->positions[position] = (ADPosition){.kind = AD_POS_TOP};
    for (size_t vertex = 0; vertex < game->vertex_count; vertex++) {
      labelling.labels[vertex] = SIZE_MAX;
      if (!pg_set_contains(domain, vertex)) {
        continue;
      }
      Label const label = state.labels[player][vertex];
      ADLiftNode const *node = tree->nodes + label.node;
      labelling.labels[vertex] = label.kind == AD_POS_REGULAR ? node->regular
                                 : label.kind == AD_POS_MINUS_INF
                                     ? node->minus_inf
                                     : node->after;
      if (labelling.labels[vertex] < tree->top) {
        pg_set_add(&labelling.dominion, vertex);
      }
    }
#ifndef NDEBUG
    /* shortcut: bound the independent debug solve to small inputs; raise these
     * limits when checking larger raw labellings, not for production runs. */
    if (game->vertex_count <= 12 && tree->node_count <= 4096) {
      ADLiftLabelling least = {0};
      if (!ad_lift_run(game, domain, tree, AD_LIFT_SCHEDULE_ROUNDS, &least,
                       error)) {
        ad_lift_labelling_destroy(&labelling);
        goto failure;
      }
      for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
           vertex = pg_set_next(domain, vertex + 1)) {
        assert(labelling.labels[vertex] <= least.labels[vertex]);
      }
      ad_lift_labelling_destroy(&least);
    }
#endif
    /* Theorem F guarantees a separator, not certificates for arbitrary hosts.
     * Finish short lifts from D ⊑ A to obtain both least valid labellings. */
    if (!state.memory &&
        !ad_lift_continue_trace(game, domain, tree, &labelling, error, trace)) {
      ad_lift_labelling_destroy(&labelling);
      goto failure;
    }
    stats->certification_lifts += labelling.stats.lifts;
    stats->attractors += labelling.stats.attractors;
    ADVerifyError verify_error = {0};
    bool const success =
        (!verify ||
         ad_lift_verify(game, domain, tree, &labelling, &verify_error)) &&
        ad_lift_materialize(game, tree, &labelling,
                            result->decomposition + player, error);
    pg_set_move(result->region + player, &labelling.dominion);
    ad_lift_labelling_destroy(&labelling);
    if (!success) {
      sym_error(error, verify_error.message);
      free(verify_error.long_path);
      goto failure;
    }
    AD_TRACE(trace, .kind = AD_TRACE_PHASE, .player = (PGPlayer)player,
             .name = "dominion_certified", .vertices = result->region + player);
    pg_set_subtract_into(&result->unresolved, result->region + player);
  }
  pg_set_clear(&state.safe);
  pg_set_union_into(&state.safe, result->region + (1 - first));
  pg_set_intersect_into(&state.safe, &separator);
  if (!pg_set_subset(result->region + first, &separator) ||
      !pg_set_empty(&state.safe) ||
      (state.memory && !pg_set_empty(&result->unresolved))) {
    sym_error(error, "symmetric separator violates its certificate bounds");
    goto failure;
  }
  result->kind = pg_set_empty(&result->unresolved) ? AD_RESULT_COMPLETE
                                                   : AD_RESULT_PARTIAL;
  if (verify) {
    ADVerifyError verify_error = {0};
    if (!ad_result_verify_partial(game, domain, result, &verify_error)) {
      sym_error(error, verify_error.message);
      free(verify_error.long_path);
      goto failure;
    }
  }
  for (size_t player = 0; player < 2; player++) {
    ad_lift_tree_destroy(state.tree + player);
    free(state.labels[player]);
    free(state.ordinals[player]);
  }
  pg_set_destroy(&separator);
  pg_set_destroy(&state.safe);
  pg_set_destroy(&state.lower);
  pg_set_destroy(&state.checked);
  return true;

failure:
  sym_error(error, "failed to construct symmetric decompositions");
  for (size_t player = 0; player < 2; player++) {
    ad_lift_tree_destroy(state.tree + player);
    free(state.labels[player]);
    free(state.ordinals[player]);
  }
  pg_set_destroy(&separator);
  pg_set_destroy(&state.safe);
  pg_set_destroy(&state.lower);
  pg_set_destroy(&state.checked);
  ad_result_destroy(result);
  return false;
}

bool ad_sym_solve(PGGame const *game, PGSet const *domain,
                  ADLiftTree const *hosts, bool const verify, ADResult *result,
                  ADSymStats *stats, ADLiftError *error) {
  return ad_sym_solve_trace(game, domain, hosts, verify, result, stats, error,
                            nullptr);
}

bool ad_sym_solve_trace(PGGame const *game, PGSet const *domain,
                        ADLiftTree const *hosts, bool const verify,
                        ADResult *result, ADSymStats *stats, ADLiftError *error,
                        ADTrace *trace) {
  if (trace != nullptr) {
    trace->nesting++;
  }
  bool success =
      sym_solve_trace(game, domain, hosts, verify, result, stats, error, trace);
  if (trace != nullptr) {
    if (--trace->nesting == 0 && success) {
      AD_TRACE(trace, .kind = AD_TRACE_RESULT, .result = result);
    }
    if (success && trace->failed) {
      ad_result_destroy(result);
      sym_error(error, "trace observer stopped the run");
      success = false;
    }
  }
  return success;
}
