#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ad_tree.h"
#include "pg_attractor.h"
#include "utils.h"

void ad_verify_error(ADVerifyError *error, ADVerifyCondition const condition,
                     size_t const vertex, char const *message) {
  if (error != nullptr && error->condition == AD_VERIFY_OK) {
    error->condition = condition;
    error->vertex = vertex;
    (void)snprintf(error->message, sizeof(error->message), "%s", message);
  }
}

size_t ad_verify_dead_end(PGGame const *game, PGSet const *domain) {
  for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(domain, vertex + 1)) {
    bool found = false;
    for (size_t edge = game->succ_offsets[vertex];
         edge < game->succ_offsets[vertex + 1]; edge++) {
      found |= pg_set_contains(domain, game->successors[edge]);
    }
    if (!found) {
      return vertex;
    }
  }
  return SIZE_MAX;
}

size_t *ad_verify_resize_path(ADVerifyError *error, size_t length) {
  bool const was_inline = error->long_path == nullptr;
  if (length == 0 ||
      (was_inline && length <= sizeof(error->path) / sizeof(error->path[0]))) {
    free(error->long_path);
    error->long_path = nullptr;
    error->path_length = length;
    return error->path;
  }
  size_t *indices = length <= SIZE_MAX / sizeof(*indices)
                        ? realloc(error->long_path, length * sizeof(*indices))
                        : nullptr;
  if (!indices) {
    /* A suffix on its own cannot identify a node from the root. */
    error->path_length = 0;
    error->condition = AD_VERIFY_MEMORY;
    (void)snprintf(error->message, sizeof(error->message),
                   "failed to allocate verifier path");
    return nullptr;
  }
  if (was_inline) {
    memcpy(indices, error->path, error->path_length * sizeof(*indices));
  }
  error->long_path = indices;
  error->path_length = length;
  return indices;
}

void ad_verify_prepend(ADVerifyError *error, size_t index) {
  if (error) {
    size_t length = error->path_length;
    size_t *path = ad_verify_resize_path(error, length + 1);
    if (path) {
      memmove(path + 1, path, length * sizeof(*path));
      path[0] = index;
    }
  }
}

bool ad_verify_push(ADVerifyErrors *errors, size_t index) {
  PUSH_OR(errors->path, errors->path_length, errors->path_capacity, index,
          return false);
  return true;
}

void ad_verify_free_items(ADVerifyError *items, size_t count) {
  for (size_t i = 0; i < count; i++) {
    free(items[i].long_path);
  }
  free(items);
}

static size_t difference(PGSet const *left, PGSet const *right) {
  if (left->bit_count != right->bit_count) {
    return SIZE_MAX;
  }
  for (size_t vertex = 0; vertex < left->bit_count; vertex++) {
    if (pg_set_contains(left, vertex) != pg_set_contains(right, vertex)) {
      return vertex;
    }
  }
  return SIZE_MAX;
}

ADNode *ad_node_create(PGPlayer const player, uint64_t const priority_bound,
                       size_t const vertex_count) {
  if (player > PG_ODD) {
    return nullptr;
  }
  ADNode *node = calloc(1, sizeof(*node));
  if (node == nullptr || !pg_set_init(&node->top_attractor, vertex_count)) {
    free(node);
    return nullptr;
  }
  node->strahler = 1;
  node->player = player;
  node->priority_bound = priority_bound;
  return node;
}

void ad_walk_next(ADWalk *walk, ADNode const *root) {
  ADNode const *node = walk->node;
  if (!walk->exiting) {
    if (node->child_count) {
      walk->node = node->children[0].subtree;
      walk->depth++;
    } else {
      walk->exiting = true;
    }
  } else if (node == root) {
    walk->node = nullptr;
  } else if (node->sibling_index + 1 < node->parent->child_count) {
    walk->node = node->parent->children[node->sibling_index + 1].subtree;
    walk->exiting = false;
  } else {
    walk->node = node->parent;
    walk->depth--;
  }
}

void ad_node_destroy(ADNode *root) {
  ADNode *node = root;
  while (node != nullptr) {
    if (node->child_count != 0) {
      ADChild *child = &node->children[--node->child_count];
      pg_set_destroy(&child->trap);
      pg_set_destroy(&child->attractor);
      if (child->subtree != nullptr) {
        child->subtree->parent = node;
        node = child->subtree;
      }
    } else {
      ADNode *parent = node == root ? nullptr : node->parent;
      pg_set_destroy(&node->top_attractor);
      free(node->children);
      free(node);
      node = parent;
    }
  }
}

bool ad_node_append_child(ADNode *parent, ADChild *child) {
  if (parent == nullptr || child == nullptr || child->subtree == nullptr) {
    return false;
  }
  if (parent->child_count == parent->child_capacity) {
    ArrayGrowth const growth = grow_array(
        parent->children, parent->child_capacity, sizeof(parent->children[0]));
    if (!growth.succeeded) {
      return false;
    }
    parent->children = growth.data;
    parent->child_capacity = growth.capacity;
  }
  child->subtree->parent = parent;
  child->subtree->sibling_index = parent->child_count;
  parent->children[parent->child_count++] = *child;
  /* Only a growing child can change an ancestor's Strahler number. */
  for (ADNode *node = child->subtree; node->parent; node = node->parent) {
    ADNode *ancestor = node->parent;
    size_t old = ancestor->strahler;
    if (node->strahler > ancestor->max_child_strahler) {
      ancestor->max_child_strahler = ancestor->strahler = node->strahler;
    } else if (node->strahler == ancestor->max_child_strahler) {
      ancestor->strahler = node->strahler + 1;
    }
    if (ancestor->strahler == old) {
      break;
    }
  }
  *child = (ADChild){0};
  return true;
}

void ad_result_destroy(ADResult *result) {
  if (result == nullptr) {
    return;
  }
  for (size_t player = 0; player < 2; player++) {
    pg_set_destroy(&result->region[player]);
    ad_node_destroy(result->decomposition[player]);
  }
  pg_set_destroy(&result->unresolved);
  for (size_t round = 0; round < result->shave_count; round++) {
    ADShaveRound *shave = result->shaves + round;
    ad_result_destroy(&shave->certified);
    pg_set_destroy(&shave->attracted[0]);
    pg_set_destroy(&shave->attracted[1]);
  }
  free(result->shaves);
  *result = (ADResult){0};
}

ADTreeMetrics ad_tree_metrics(ADNode const *root) {
  ADTreeMetrics result = {.strahler = root ? root->strahler : 0};
  for (ADWalk walk = {.node = root}; walk.node; ad_walk_next(&walk, root)) {
    if (!walk.exiting) {
      result.nodes++;
      if (walk.depth + 1 > result.height) {
        result.height = walk.depth + 1;
      }
      result.leaves += walk.node->child_count == 0;
    }
  }
  return result;
}

[[nodiscard]] static size_t priority_violation(PGGame const *game,
                                               PGSet const *domain,
                                               uint64_t const bound) {
  for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(domain, vertex + 1)) {
    if (game->vertices[vertex].priority > bound) {
      return vertex;
    }
  }
  return SIZE_MAX;
}

[[nodiscard]] static bool priorities_at_most(PGGame const *game,
                                             PGSet const *domain,
                                             uint64_t const bound) {
  return priority_violation(game, domain, bound) == SIZE_MAX;
}

[[nodiscard]] static size_t trap_violation(PGGame const *game,
                                           PGSet const *residual,
                                           PGSet const *trap,
                                           PGPlayer const player) {
  for (size_t vertex = pg_set_next(trap, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(trap, vertex + 1)) {
    bool has_active = false;
    bool has_trap = false;
    bool all_in_trap = true;
    for (size_t edge = game->succ_offsets[vertex];
         edge < game->succ_offsets[vertex + 1]; edge++) {
      size_t const successor = game->successors[edge];
      if (!pg_set_contains(residual, successor)) {
        continue;
      }
      has_active = true;
      if (pg_set_contains(trap, successor)) {
        has_trap = true;
      } else {
        all_in_trap = false;
      }
    }
    if (!has_active ||
        (game->vertices[vertex].owner == player ? !has_trap : !all_in_trap)) {
      return vertex;
    }
  }
  return SIZE_MAX;
}

[[nodiscard]] static size_t trap_witness(PGGame const *game,
                                         PGSet const *residual,
                                         PGSet const *trap,
                                         PGPlayer const player) {
  if (trap->bit_count != game->vertex_count) {
    return SIZE_MAX;
  }
  for (size_t vertex = pg_set_next(trap, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(trap, vertex + 1)) {
    if (!pg_set_contains(residual, vertex)) {
      return vertex;
    }
  }
  return trap_violation(game, residual, trap, player);
}

[[nodiscard]] static bool trap_conditions(PGGame const *game,
                                          PGSet const *residual,
                                          PGSet const *trap,
                                          PGPlayer const player) {
  return trap_violation(game, residual, trap, player) == SIZE_MAX;
}

bool ad_verify_collect(ADVerifyErrors *errors, ADVerifyError *error,
                       size_t from, size_t to) {
  if (errors == nullptr || error->condition == AD_VERIFY_MEMORY) {
    return false;
  }
  size_t count = errors->count;
  if (count >= SIZE_MAX / sizeof(*errors->items) - 1) {
    return false;
  }
  ADVerifyError *items = realloc(errors->items, (count + 1) * sizeof(*items));
  if (items == nullptr) {
    return false;
  }
  errors->items = items;
  size_t(*edges)[2] = realloc(errors->edges, (count + 1) * sizeof(*edges));
  if (edges == nullptr) {
    return false;
  }
  errors->edges = edges;
  size_t *path = ad_verify_resize_path(error, errors->path_length);
  if (!path) {
    return false;
  }
  if (errors->path_length) {
    memcpy(path, errors->path, errors->path_length * sizeof(*path));
  }
  items[count] = *error;
  edges[count][0] = from;
  edges[count][1] = to;
  errors->count++;
  *error = (ADVerifyError){.vertex = SIZE_MAX};
  return true;
}

static size_t witness_edge(PGGame const *game, PGSet const *domain,
                           PGSet const *set, size_t vertex, bool inside) {
  if (vertex != SIZE_MAX && pg_set_contains(domain, vertex)) {
    for (size_t e = game->succ_offsets[vertex];
         e < game->succ_offsets[vertex + 1]; e++) {
      size_t v = game->successors[e];
      if (pg_set_contains(domain, v) && pg_set_contains(set, v) == inside) {
        return v;
      }
    }
  }
  return SIZE_MAX;
}

static size_t attractor_witness(PGGame const *game, PGSet const *domain,
                                PGSet const *target, PGSet const *expected,
                                PGSet const *stored, size_t vertex,
                                PGPlayer player) {
  if (vertex == SIZE_MAX || pg_set_contains(target, vertex)) {
    return SIZE_MAX;
  }
  if (pg_set_contains(expected, vertex) && !pg_set_contains(stored, vertex) &&
      game->vertices[vertex].owner == player) {
    return witness_edge(game, domain, target, vertex, true);
  }
  if (pg_set_contains(stored, vertex) && !pg_set_contains(expected, vertex) &&
      game->vertices[vertex].owner != player) {
    return witness_edge(game, domain, expected, vertex, false);
  }
  return SIZE_MAX;
}

[[nodiscard]] static bool verify_top(PGGame const *game, PGSet const *domain,
                                     ADNode const *root, ADVerifyError *error,
                                     ADVerifyErrors *errors, PGSet *residual,
                                     bool *skip) {
  /* A valid alpha/d node stores Attr_alpha^W(priority d) as its top
   * attractor. In the remaining domain, every child is a nonempty opponent
   * trap with priorities at most d-2 and a verified alpha/(d-2) subtree. Its
   * stored alpha-attractor is removed, in order, and the child attractors must
   * exhaust the residual domain exactly. */
  if (root == nullptr || root->player > PG_ODD ||
      root->priority_bound % 2 != (uint64_t)root->player ||
      root->top_attractor.bit_count != game->vertex_count) {
    ad_verify_error(error, AD_VERIFY_NODE, SIZE_MAX,
                    "invalid decomposition node metadata");
    *skip = true;
    return ad_verify_collect(errors, error, SIZE_MAX, SIZE_MAX);
  }
  if (!priorities_at_most(game, domain, root->priority_bound)) {
    ad_verify_error(error, AD_VERIFY_PRIORITY,
                    priority_violation(game, domain, root->priority_bound),
                    "a domain priority exceeds the node bound");
    if (!ad_verify_collect(errors, error, SIZE_MAX, SIZE_MAX)) {
      return false;
    }
  }

  PGSet target = {0};
  PGSet expected = {0};
  if (!pg_set_init(&target, game->vertex_count) ||
      !pg_set_clone(residual, domain)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate verifier sets");
    goto failure;
  }
  for (size_t vertex = pg_set_next(domain, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(domain, vertex + 1)) {
    if (game->vertices[vertex].priority == root->priority_bound) {
      pg_set_add(&target, vertex);
    }
  }
  if (!pg_attractor(game, domain, &target, root->player, &expected)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate the top attractor");
    goto failure;
  }
  if (!pg_set_equal(&expected, &root->top_attractor)) {
    ad_verify_error(error, AD_VERIFY_TOP,
                    difference(&expected, &root->top_attractor),
                    "the stored top attractor is incorrect");
    size_t vertex = error == nullptr ? SIZE_MAX : error->vertex;
    size_t to = attractor_witness(game, domain, &target, &expected,
                                  &root->top_attractor, vertex, root->player);
    if (!ad_verify_collect(errors, error, to == SIZE_MAX ? SIZE_MAX : vertex,
                           to))
      goto failure;
  }
  pg_set_subtract_into(residual, &root->top_attractor);

  if (root->priority_bound < 2 && root->child_count != 0) {
    ad_verify_error(error, AD_VERIFY_CHILD_BOUND, SIZE_MAX,
                    "a bound below two cannot have child traps");
    if (!ad_verify_collect(errors, error, SIZE_MAX, SIZE_MAX)) {
      goto failure;
    }
    *skip = true;
  }
  pg_set_destroy(&target);
  pg_set_destroy(&expected);
  return true;
failure:
  pg_set_destroy(&target);
  pg_set_destroy(&expected);
  return false;
}

static bool verify_child(PGGame const *game, PGSet *residual,
                         ADNode const *root, size_t index, ADVerifyError *error,
                         ADVerifyErrors *errors, bool *descend) {
  if (errors && !ad_verify_push(errors, index)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate verifier path");
    return false;
  }
  ADChild const *child = root->children + index;
  if (pg_set_empty(&child->trap) || !pg_set_subset(&child->trap, residual) ||
      !trap_conditions(game, residual, &child->trap, root->player)) {
    ad_verify_error(error, AD_VERIFY_TRAP,
                    trap_witness(game, residual, &child->trap, root->player),
                    "a child is not a nonempty opponent trap");
    if (errors == nullptr) {
      ad_verify_prepend(error, index);
    }
    size_t vertex = error == nullptr ? SIZE_MAX : error->vertex;
    size_t to = witness_edge(game, residual, &child->trap, vertex, false);
    if (!ad_verify_collect(errors, error, to == SIZE_MAX ? SIZE_MAX : vertex,
                           to))
      return false;
  }
  uint64_t const child_bound = root->priority_bound - 2;
  if (!priorities_at_most(game, &child->trap, child_bound)) {
    ad_verify_error(error, AD_VERIFY_PRIORITY,
                    priority_violation(game, &child->trap, child_bound),
                    "a child priority exceeds its bound");
    if (errors == nullptr) {
      ad_verify_prepend(error, index);
    }
    if (!ad_verify_collect(errors, error, SIZE_MAX, SIZE_MAX)) {
      return false;
    }
  }
  if (child->subtree == nullptr || child->subtree->player != root->player ||
      child->subtree->priority_bound != child_bound) {
    ad_verify_error(error, AD_VERIFY_CHILD, SIZE_MAX,
                    "invalid recursive child decomposition");
    if (errors == nullptr) {
      ad_verify_prepend(error, index);
    }
    if (!ad_verify_collect(errors, error, SIZE_MAX, SIZE_MAX)) {
      return false;
    }
  } else {
    *descend = errors == nullptr || pg_subgame_is_total(game, &child->trap);
  }
  return true;
}

static bool verify_child_attractor(PGGame const *game, PGSet *residual,
                                   ADNode const *root, size_t index,
                                   ADVerifyError *error,
                                   ADVerifyErrors *errors) {
  ADChild const *child = root->children + index;
  if (errors != nullptr && (!pg_subgame_is_total(game, residual) ||
                            !pg_set_subset(&child->trap, residual))) {
    errors->path_length--;
    return true;
  }
  PGSet child_attractor = {0};
  if (!pg_attractor(game, residual, &child->trap, root->player,
                    &child_attractor)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate the child attractor");
    ad_verify_prepend(error, index);
    return false;
  }
  if (!pg_set_equal(&child_attractor, &child->attractor)) {
    ad_verify_error(error, AD_VERIFY_ATTRACTOR,
                    difference(&child_attractor, &child->attractor),
                    "a stored child attractor is incorrect");
    size_t vertex = error == nullptr ? SIZE_MAX : error->vertex;
    size_t to =
        attractor_witness(game, residual, &child->trap, &child_attractor,
                          &child->attractor, vertex, root->player);
    if (errors == nullptr) {
      ad_verify_prepend(error, index);
    }
    if (!ad_verify_collect(errors, error, to == SIZE_MAX ? SIZE_MAX : vertex,
                           to)) {
      pg_set_destroy(&child_attractor);
      return false;
    }
  }
  pg_set_subtract_into(residual, &child_attractor);
  pg_set_destroy(&child_attractor);
  if (errors != nullptr) {
    errors->path_length--;
  }
  return true;
}

static bool verify_node(PGGame const *game, PGSet const *domain,
                        ADNode const *root, ADVerifyError *error,
                        ADVerifyErrors *errors) {
  typedef struct {
    ADNode const *node;
    size_t index;
    PGSet residual;
  } Frame;
  Frame frame = {.node = root};
  Frame *stack = nullptr;
  size_t depth = 0, capacity = 0;
  bool entering = true, returning = false;
  for (;;) {
    bool skip = false;
    if (entering && !verify_top(game, domain, frame.node, error, errors,
                                &frame.residual, &skip)) {
      goto failure;
    }
    entering = false;
    if (skip || frame.index == frame.node->child_count) {
      if (!skip && !pg_set_empty(&frame.residual)) {
        ad_verify_error(error, AD_VERIFY_PARTITION,
                        pg_set_next(&frame.residual, 0),
                        "child attractors do not cover the subgame Gᵢ");
        if (!ad_verify_collect(errors, error, SIZE_MAX, SIZE_MAX)) {
          goto failure;
        }
      }
      pg_set_destroy(&frame.residual);
      if (depth == 0) {
        free(stack);
        return true;
      }
      frame = stack[--depth];
      returning = true;
    }
    if (!returning) {
      bool descend = false;
      if (!verify_child(game, &frame.residual, frame.node, frame.index, error,
                        errors, &descend)) {
        goto failure;
      }
      if (descend) {
        ADChild const *child = &frame.node->children[frame.index];
        PUSH_OR(stack, depth, capacity, frame, goto memory_failure);
        domain = &child->trap;
        frame = (Frame){.node = child->subtree};
        entering = true;
        continue;
      }
    }
    returning = false;
    if (!verify_child_attractor(game, &frame.residual, frame.node,
                                frame.index++, error, errors)) {
      goto failure;
    }
  }
memory_failure:
  ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                  "failed to allocate verifier stack");
failure:
  pg_set_destroy(&frame.residual);
  while (depth) {
    frame = stack[--depth];
    if (errors == nullptr) {
      ad_verify_prepend(error, frame.index);
    }
    pg_set_destroy(&frame.residual);
  }
  free(stack);
  return false;
}

bool ad_tree_verify(PGGame const *game, PGSet const *domain, ADNode const *root,
                    ADVerifyError *error) {
  if (error != nullptr) {
    *error = (ADVerifyError){.vertex = SIZE_MAX};
  }
  if (game == nullptr || domain == nullptr || root == nullptr ||
      domain->bit_count != game->vertex_count || pg_set_empty(domain)) {
    ad_verify_error(error, AD_VERIFY_INPUT, SIZE_MAX,
                    "invalid verifier input domain");
    return false;
  }
  if (!pg_subgame_is_total(game, domain)) {
    ad_verify_error(error, AD_VERIFY_TOTALITY, ad_verify_dead_end(game, domain),
                    "verifier domain is not total");
    return false;
  }
  return verify_node(game, domain, root, error, nullptr);
}

void ad_tree_relative_parts_destroy(ADTreeRelativeParts *parts) {
  if (parts == nullptr) {
    return;
  }
  pg_set_destroy(&parts->highest);
  pg_set_destroy(&parts->top);
  pg_set_destroy(&parts->side);
  *parts = (ADTreeRelativeParts){0};
}

bool ad_tree_relative_parts(PGGame const *game, PGSet const *outer,
                            PGSet const *core, ADNode const *node,
                            ADTreeRelativeParts *parts) {
  if (parts != nullptr) {
    *parts = (ADTreeRelativeParts){0};
  }
  if (game == nullptr || outer == nullptr || core == nullptr ||
      node == nullptr || parts == nullptr ||
      outer->bit_count != game->vertex_count ||
      core->bit_count != game->vertex_count ||
      node->top_attractor.bit_count != game->vertex_count ||
      !pg_set_subset(core, outer) ||
      !pg_set_init(&parts->highest, game->vertex_count) ||
      !pg_set_clone(&parts->top, &node->top_attractor) ||
      !pg_set_clone(&parts->side, outer)) {
    ad_tree_relative_parts_destroy(parts);
    return false;
  }

  for (size_t vertex = pg_set_next(core, 0); vertex != SIZE_MAX;
       vertex = pg_set_next(core, vertex + 1)) {
    if (game->vertices[vertex].priority == node->priority_bound) {
      pg_set_add(&parts->highest, vertex);
    }
  }
  pg_set_subtract_into(&parts->top, &parts->highest);
  pg_set_subtract_into(&parts->side, core);
  return true;
}

[[nodiscard]] static bool
verify_relative_top(PGGame const *game, PGSet const *outer, PGSet const *core,
                    ADNode const *root, ADVerifyError *error, PGSet *residual,
                    PGSet *side) {
  if (root == nullptr || root->player > PG_ODD ||
      root->priority_bound % 2 != (uint64_t)root->player ||
      root->top_attractor.bit_count != game->vertex_count ||
      outer->bit_count != game->vertex_count ||
      core->bit_count != game->vertex_count || pg_set_empty(core)) {
    ad_verify_error(error, AD_VERIFY_NODE, SIZE_MAX,
                    "invalid tree-relative node domain");
    return false;
  }
  if (!pg_set_subset(core, outer)) {
    ad_verify_error(error, AD_VERIFY_TRAP,
                    trap_witness(game, outer, core, root->player),
                    "a tree-relative core leaves its outer domain");
    return false;
  }
  if (!pg_subgame_is_total(game, outer)) {
    ad_verify_error(error, AD_VERIFY_TOTALITY, ad_verify_dead_end(game, outer),
                    "a tree-relative outer domain is not total");
    return false;
  }
  if (!trap_conditions(game, outer, core, root->player)) {
    ad_verify_error(error, AD_VERIFY_TRAP,
                    trap_witness(game, outer, core, root->player),
                    "a tree-relative core is not an opponent trap");
    return false;
  }
  if (!priorities_at_most(game, core, root->priority_bound)) {
    ad_verify_error(error, AD_VERIFY_PRIORITY,
                    priority_violation(game, core, root->priority_bound),
                    "a tree-relative core priority exceeds the node bound");
    return false;
  }

  ADTreeRelativeParts parts = {0};
  PGSet expected = {0};
  if (!ad_tree_relative_parts(game, outer, core, root, &parts) ||
      !pg_attractor(game, core, &parts.highest, root->player, &expected)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate tree-relative top sets");
    goto failure;
  }
  if (!pg_set_equal(&expected, &root->top_attractor)) {
    ad_verify_error(error, AD_VERIFY_TOP,
                    difference(&expected, &root->top_attractor),
                    "the tree-relative top attractor is incorrect");
    goto failure;
  }
  pg_set_destroy(&expected);

  if (!pg_attractor(game, outer, core, root->player, &expected)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate the core attractor");
    goto failure;
  }
  if (!pg_set_equal(&expected, outer)) {
    ad_verify_error(error, AD_VERIFY_CORE, difference(&expected, outer),
                    "the tree-relative core does not attract its outer domain");
    goto failure;
  }
  pg_set_destroy(&expected);

  if (!pg_set_clone(residual, outer)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate tree-relative verifier sets");
    goto failure;
  }
  pg_set_subtract_into(residual, &parts.highest);
  pg_set_subtract_into(residual, &parts.top);

  if (root->priority_bound < 2 && root->child_count != 0) {
    ad_verify_error(error, AD_VERIFY_CHILD_BOUND, SIZE_MAX,
                    "a tree-relative bound below two cannot have children");
    goto failure;
  }
  pg_set_move(side, &parts.side);
  ad_tree_relative_parts_destroy(&parts);
  pg_set_destroy(&expected);
  return true;
failure:
  ad_tree_relative_parts_destroy(&parts);
  pg_set_destroy(&expected);
  return false;
}

static bool verify_relative_child(PGGame const *game, PGSet const *residual,
                                  ADNode const *root, size_t index,
                                  ADVerifyError *error) {
  ADChild const *child = root->children + index;
  uint64_t const child_bound = root->priority_bound - 2;
  if (pg_set_empty(&child->attractor) ||
      !pg_set_subset(&child->attractor, residual) ||
      !trap_conditions(game, residual, &child->attractor, root->player)) {
    ad_verify_error(
        error, AD_VERIFY_TRAP,
        trap_witness(game, residual, &child->attractor, root->player),
        "a tree-relative child region is not an opponent trap");
    ad_verify_prepend(error, index);
    return false;
  }
  if (pg_set_empty(&child->trap) ||
      !pg_set_subset(&child->trap, &child->attractor)) {
    ad_verify_error(
        error, AD_VERIFY_TRAP,
        trap_witness(game, &child->attractor, &child->trap, root->player),
        "a tree-relative child core leaves its region or is empty");
    ad_verify_prepend(error, index);
    return false;
  }
  if (child->subtree == nullptr || child->subtree->player != root->player ||
      child->subtree->priority_bound != child_bound) {
    if (error == nullptr || error->message[0] == '\0') {
      ad_verify_error(error, AD_VERIFY_CHILD, SIZE_MAX,
                      "invalid recursive tree-relative child");
    }
    ad_verify_prepend(error, index);
    return false;
  }
  return true;
}

static bool verify_tree_relative_node(PGGame const *game, PGSet const *outer,
                                      PGSet const *core, ADNode const *root,
                                      ADVerifyError *error) {
  typedef struct {
    ADNode const *node;
    size_t index;
    PGSet residual, side;
  } Frame;
  Frame *stack = nullptr;
  Frame frame = {.node = root};
  size_t depth = 0, capacity = 0;
  for (;;) {
    if (frame.index == 0 &&
        !verify_relative_top(game, outer, core, frame.node, error,
                             &frame.residual, &frame.side)) {
      goto failure;
    }
    if (frame.index < frame.node->child_count) {
      size_t index = frame.index++;
      if (!verify_relative_child(game, &frame.residual, frame.node, index,
                                 error)) {
        goto failure;
      }
      ADChild const *child = &frame.node->children[index];
      pg_set_subtract_into(&frame.residual, &child->attractor);
      PUSH_OR(stack, depth, capacity, frame, goto memory_failure);
      frame = (Frame){.node = child->subtree};
      outer = &child->attractor;
      core = &child->trap;
      continue;
    }
    if (!pg_set_equal(&frame.residual, &frame.side)) {
      ad_verify_error(
          error, AD_VERIFY_PARTITION, difference(&frame.residual, &frame.side),
          "tree-relative regions do not partition the outer domain");
      goto failure;
    }
    pg_set_destroy(&frame.residual);
    pg_set_destroy(&frame.side);
    if (depth == 0) {
      free(stack);
      return true;
    }
    frame = stack[--depth];
  }
memory_failure:
  ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                  "failed to allocate tree-relative verifier stack");
failure:
  for (;;) {
    pg_set_destroy(&frame.residual);
    pg_set_destroy(&frame.side);
    if (!depth) {
      break;
    }
    frame = stack[--depth];
    ad_verify_prepend(error, frame.index - 1);
  }
  free(stack);
  return false;
}

bool ad_tree_relative_verify(PGGame const *game, PGSet const *domain,
                             ADNode const *root, ADVerifyError *error) {
  if (error != nullptr) {
    *error = (ADVerifyError){.vertex = SIZE_MAX};
  }
  if (game == nullptr || domain == nullptr || root == nullptr ||
      domain->bit_count != game->vertex_count || pg_set_empty(domain)) {
    ad_verify_error(error, AD_VERIFY_INPUT, SIZE_MAX,
                    "invalid tree-relative verifier input domain");
    return false;
  }
  if (!pg_subgame_is_total(game, domain)) {
    ad_verify_error(error, AD_VERIFY_TOTALITY, ad_verify_dead_end(game, domain),
                    "tree-relative verifier domain is not total");
    return false;
  }
  return verify_tree_relative_node(game, domain, domain, root, error);
}

bool ad_result_verify_partial(PGGame const *game, PGSet const *domain,
                              ADResult const *result, ADVerifyError *error) {
  if (error != nullptr) {
    *error = (ADVerifyError){.vertex = SIZE_MAX};
  }
  if (game == nullptr || domain == nullptr || result == nullptr ||
      result->kind > AD_RESULT_PARTIAL ||
      (result->shave_count != 0 && result->shaves == nullptr) ||
      domain->bit_count != game->vertex_count ||
      result->region[0].bit_count != game->vertex_count ||
      result->region[1].bit_count != game->vertex_count ||
      result->unresolved.bit_count != game->vertex_count) {
    ad_verify_error(error, AD_VERIFY_INPUT, SIZE_MAX,
                    "invalid result verifier input");
    return false;
  }
  PGSet intersection = {0};
  PGSet rest = {0};
  PGSet residual = {0};
  if (!pg_set_clone(&intersection, &result->region[0]) ||
      !pg_set_clone(&rest, domain)) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate result verifier sets");
    goto failure;
  }
  for (size_t round = 0; round < result->shave_count; round++) {
    ADShaveRound const *shave = result->shaves + round;
    if (!ad_result_verify_partial(game, &rest, &shave->certified, error)) {
      goto failure;
    }
    for (size_t player = 0; player < 2; player++) {
      ADNode const *tree = shave->certified.decomposition[player];
      PGSet const *region = &shave->certified.region[player];
      if (tree != nullptr &&
          !ad_tree_relative_verify(game, region, tree, error)) {
        goto failure;
      }
      if (!pg_attractor(game, &rest, region, (PGPlayer)player, &intersection)) {
        ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                        "failed to allocate shaving attractor");
        goto failure;
      }
      if (!pg_set_equal(&intersection, &shave->attracted[player])) {
        ad_verify_error(error, AD_VERIFY_SHAVE,
                        difference(&intersection, &shave->attracted[player]),
                        "invalid iterative shaving certificate or attractor");
        goto failure;
      }
    }
    pg_set_subtract_into(&rest, &shave->attracted[0]);
    pg_set_subtract_into(&rest, &shave->attracted[1]);
    if (!pg_subgame_is_total(game, &rest)) {
      ad_verify_error(error, AD_VERIFY_TOTALITY,
                      ad_verify_dead_end(game, &rest),
                      "iterative shaving left a non-total subgame");
      goto failure;
    }
  }
  if (result->shave_count != 0) {
    pg_set_move(&residual, &rest);
    domain = &residual;
    if (!pg_set_clone(&rest, domain)) {
      ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                      "failed to allocate result verifier sets");
      goto failure;
    }
    pg_set_clear(&intersection);
    pg_set_union_into(&intersection, &result->region[0]);
  }
  pg_set_intersect_into(&intersection, &result->region[1]);
  pg_set_subtract_into(&rest, &result->region[0]);
  pg_set_subtract_into(&rest, &result->region[1]);
  if (!pg_set_empty(&intersection) ||
      !pg_set_subset(&result->region[0], domain) ||
      !pg_set_subset(&result->region[1], domain) ||
      !pg_set_equal(&rest, &result->unresolved)) {
    size_t vertex = pg_set_next(&intersection, 0);
    for (size_t player = 0; vertex == SIZE_MAX && player < 2; player++) {
      if (!pg_set_subset(&result->region[player], domain)) {
        vertex = trap_witness(game, domain, &result->region[player],
                              (PGPlayer)player);
      }
    }
    if (vertex == SIZE_MAX) {
      vertex = difference(&rest, &result->unresolved);
    }
    ad_verify_error(error, AD_VERIFY_PARTITION, vertex,
                    "regions and unresolved vertices do not partition the "
                    "input domain");
    goto failure;
  }
  for (size_t player = 0; player < 2; player++) {
    PGSet const *region = &result->region[player];
    bool const empty = pg_set_empty(region);
    if ((result->decomposition[player] == nullptr) != empty) {
      ad_verify_error(error, AD_VERIFY_REGION, pg_set_next(region, 0),
                      "region/decomposition mismatch");
      goto failure;
    }
    if (empty) {
      continue;
    }
    if (result->decomposition[player]->player != player) {
      ad_verify_error(error, AD_VERIFY_NODE, SIZE_MAX,
                      "a region has the other player's decomposition");
      goto failure;
    }
    /* A decomposition of the induced subgame certifies a dominion only if the
     * opponent cannot leave the region. */
    if (!trap_conditions(game, domain, region, (PGPlayer)player)) {
      ad_verify_error(error, AD_VERIFY_TRAP,
                      trap_violation(game, domain, region, (PGPlayer)player),
                      "a region is not an opponent trap");
      goto failure;
    }
    if (!ad_tree_verify(game, region, result->decomposition[player], error)) {
      goto failure;
    }
  }
  pg_set_destroy(&intersection);
  pg_set_destroy(&rest);
  pg_set_destroy(&residual);
  return true;

failure:
  pg_set_destroy(&intersection);
  pg_set_destroy(&rest);
  pg_set_destroy(&residual);
  return false;
}

bool ad_result_verify_complete(PGGame const *game, PGSet const *domain,
                               ADResult const *result, ADVerifyError *error) {
  if (!ad_result_verify_partial(game, domain, result, error)) {
    return false;
  }
  if (result->kind != AD_RESULT_COMPLETE ||
      !pg_set_empty(&result->unresolved)) {
    ad_verify_error(error, AD_VERIFY_INCOMPLETE,
                    pg_set_next(&result->unresolved, 0),
                    "winning regions do not partition the input domain");
    return false;
  }
  return true;
}

[[nodiscard]] static bool intersects(PGSet const *left, PGSet const *right) {
  for (size_t word = 0; word < left->word_count; word++) {
    if ((left->words[word] & right->words[word]) != 0) {
      return true;
    }
  }
  return false;
}

[[nodiscard]] static bool child_in_subgame(ADChild const *child,
                                           PGSet const *subgame) {
  return intersects(&child->trap, subgame) ||
         intersects(&child->attractor, subgame);
}

/* The strict verifier compares stored sets exactly. Restrict once, then reuse
 * its conditions, keeping empty-core/nonempty-side children as actual errors.
 */
[[nodiscard]] static ADNode *restrict_top(PGSet const *subgame,
                                          ADNode const *root,
                                          ADVerifyError *error, bool collect) {
  if (root == nullptr || root->player > PG_ODD ||
      (!collect && root->priority_bound % 2 != (uint64_t)root->player) ||
      root->top_attractor.bit_count != subgame->bit_count ||
      (root->child_count != 0 && root->children == nullptr)) {
    ad_verify_error(error, AD_VERIFY_NODE, SIZE_MAX,
                    "invalid decomposition node metadata");
    return nullptr;
  }
  ADNode *copy =
      ad_node_create(root->player, root->priority_bound, subgame->bit_count);
  if (copy == nullptr) {
    ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                    "failed to allocate restricted node");
    return nullptr;
  }
  pg_set_union_into(&copy->top_attractor, &root->top_attractor);
  pg_set_intersect_into(&copy->top_attractor, subgame);
  return copy;
}

static ADNode *restrict_node(PGSet const *subgame, ADNode const *root,
                             ADVerifyError *error, bool collect) {
  ADNode *result = restrict_top(subgame, root, error, collect);
  if (!result) {
    return nullptr;
  }
  ADNode *copy = result;
  ADNode const *node = root;
  size_t index = 0;
  for (;;) {
    if (index == node->child_count) {
      if (node == root) {
        return result;
      }
      index = node->sibling_index + 1;
      node = node->parent;
      copy = copy->parent;
      continue;
    }
    ADChild const *source = node->children + index;
    if (source->trap.bit_count != subgame->bit_count ||
        source->attractor.bit_count != subgame->bit_count) {
      ad_verify_error(error, AD_VERIFY_NODE, SIZE_MAX,
                      "invalid child set dimensions");
      ad_verify_prepend(error, index);
      goto failure;
    }
    if (!child_in_subgame(source, subgame)) {
      index++;
      continue;
    }
    if (!collect && node->priority_bound < 2) {
      ad_verify_error(error, AD_VERIFY_CHILD_BOUND, SIZE_MAX,
                      "a bound below two cannot have child traps");
      goto failure;
    }
    if (!collect &&
        (source->subtree == nullptr ||
         source->subtree->player != node->player ||
         source->subtree->priority_bound != node->priority_bound - 2)) {
      ad_verify_error(error, AD_VERIFY_CHILD, SIZE_MAX,
                      "invalid recursive child decomposition");
      ad_verify_prepend(error, index);
      goto failure;
    }
    ADChild child = {0};
    if (!pg_set_clone(&child.trap, &source->trap) ||
        !pg_set_clone(&child.attractor, &source->attractor)) {
      ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                      "failed to allocate restricted child sets");
      goto child_failure;
    }
    pg_set_intersect_into(&child.trap, subgame);
    pg_set_intersect_into(&child.attractor, subgame);
    child.subtree = restrict_top(subgame, source->subtree, error, collect);
    if (child.subtree == nullptr) {
      goto child_failure;
    }
    if (!ad_node_append_child(copy, &child)) {
      ad_verify_error(error, AD_VERIFY_MEMORY, SIZE_MAX,
                      "failed to append restricted child");
      goto child_failure;
    }
    copy = copy->children[copy->child_count - 1].subtree;
    node = source->subtree;
    index = 0;
    continue;
  child_failure:
    pg_set_destroy(&child.trap);
    pg_set_destroy(&child.attractor);
    ad_node_destroy(child.subtree);
    ad_verify_prepend(error, index);
    goto failure;
  }
failure:
  while (node != root) {
    ad_verify_prepend(error, node->sibling_index);
    node = node->parent;
  }
  ad_node_destroy(result);
  return nullptr;
}

static void restore_check_path(PGSet const *subgame, ADNode const *original,
                               ADVerifyError *error) {
  if (error == nullptr) {
    return;
  }
  size_t *path = error->long_path ? error->long_path : error->path;
  for (size_t level = 0; level < error->path_length; level++) {
    size_t const selected = path[level];
    size_t index = 0;
    size_t kept = 0;
    while (index < original->child_count) {
      if (child_in_subgame(original->children + index, subgame)) {
        if (kept == selected) {
          break;
        }
        kept++;
      }
      index++;
    }
    path[level] = index;
    original = original->children[index].subtree;
  }
}

bool ad_tree_check(PGGame const *game, PGSet const *subgame,
                   PGPlayer const player, ADNode const *root,
                   ADVerifyError *error) {
  if (error != nullptr) {
    *error = (ADVerifyError){.vertex = SIZE_MAX};
  }
  if (game == nullptr || subgame == nullptr || player > PG_ODD ||
      subgame->bit_count != game->vertex_count) {
    ad_verify_error(error, AD_VERIFY_INPUT, SIZE_MAX,
                    "invalid decomposition check input");
    return false;
  }
  if (pg_set_empty(subgame)) {
    return true;
  }
  if (root == nullptr) {
    ad_verify_error(error, AD_VERIFY_INPUT, SIZE_MAX,
                    "nonempty subgame has no decomposition");
    return false;
  }
  if (root->player != player) {
    ad_verify_error(error, AD_VERIFY_NODE, SIZE_MAX,
                    "decomposition has the wrong player");
    return false;
  }
  if (!pg_subgame_is_total(game, subgame)) {
    ad_verify_error(error, AD_VERIFY_TOTALITY,
                    ad_verify_dead_end(game, subgame),
                    "verifier domain is not total");
    return false;
  }
  ADNode *restricted = restrict_node(subgame, root, error, false);
  if (restricted == nullptr) {
    return false;
  }
  bool const valid = ad_tree_verify(game, subgame, restricted, error);
  if (!valid) {
    restore_check_path(subgame, root, error);
  }
  ad_node_destroy(restricted);
  return valid;
}

bool ad_tree_check_all(PGGame const *game, PGSet const *subgame,
                       PGPlayer player, ADNode const *root,
                       ADVerifyErrors *errors) {
  ADVerifyError error = {.vertex = SIZE_MAX};
  if (pg_set_empty(subgame)) {
    return true;
  }
  if (root == nullptr || root->player != player ||
      !pg_subgame_is_total(game, subgame)) {
    bool const valid = ad_tree_check(game, subgame, player, root, &error);
    bool ok = valid || ad_verify_collect(errors, &error, SIZE_MAX, SIZE_MAX);
    free(error.long_path);
    return ok;
  }
  ADNode *restricted = restrict_node(subgame, root, &error, true);
  if (restricted == nullptr) {
    bool ok = ad_verify_collect(errors, &error, SIZE_MAX, SIZE_MAX);
    free(error.long_path);
    return ok;
  }
  size_t start = errors->count;
  bool ok = verify_node(game, subgame, restricted, &error, errors);
  for (size_t i = start; i < errors->count; i++) {
    restore_check_path(subgame, root, errors->items + i);
  }
  free(error.long_path);
  ad_node_destroy(restricted);
  return ok;
}
