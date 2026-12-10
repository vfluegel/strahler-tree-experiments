#include "scc_rank.h"

#include <stdlib.h>

typedef struct {
  size_t priority;
  size_t parent;
  size_t edge;
} Vertex;

typedef struct {
  size_t parent;
  int max_child;
  int rank;
} Component;

enum { INACTIVE, ACTIVE, FINISHED };

/* Radix-sort just the present priorities, including sparse 64-bit inputs.
 * The two index buffers become DFS scratch after compression. */
static void compress(PGGame const *game, PGSet const *domain, Vertex *vertices,
                     size_t *order, size_t *scratch) {
  size_t count = 0;
  uint64_t priority_bits = 0;
  for (size_t v = pg_set_next(domain, 0); v != SIZE_MAX;
       v = pg_set_next(domain, v + 1)) {
    order[count++] = v;
    priority_bits |= game->vertices[v].priority;
  }
  for (unsigned shift = 0; priority_bits != 0;
       priority_bits >>= 8, shift += 8) {
    size_t offsets[256] = {0};
    for (size_t i = 0; i < count; ++i) {
      offsets[(game->vertices[order[i]].priority >> shift) & 255]++;
    }
    size_t end = 0;
    for (size_t i = 0; i < 256; ++i) {
      size_t const start = end;
      end += offsets[i];
      offsets[i] = start;
    }
    for (size_t i = 0; i < count; ++i) {
      size_t const v = order[i];
      scratch[offsets[(game->vertices[v].priority >> shift) & 255]++] = v;
    }
    size_t *swap = order;
    order = scratch;
    scratch = swap;
  }
  size_t group = 0;
  for (size_t i = 0; i < count; ++i) {
    size_t const v = order[i];
    if (i && (game->vertices[v].priority % 2 !=
              game->vertices[order[i - 1]].priority % 2)) {
      group++;
    }
    vertices[v].priority = group;
    vertices[v].parent = SIZE_MAX;
  }
}

/* Kosaraju forward pass. Resume each vertex at its next outgoing edge. */
static size_t finish_order(PGGame const *game, unsigned char *state,
                           Vertex *vertices, size_t *stack, size_t *order) {
  size_t count = 0;
  for (size_t root = 0; root < game->vertex_count; root++) {
    if (state[root] != ACTIVE) {
      continue;
    }
    state[root] = FINISHED;
    vertices[root].edge = game->succ_offsets[root];
    stack[0] = root;
    size_t depth = 1;
    while (depth) {
      size_t const v = stack[depth - 1];
      if (vertices[v].edge == game->succ_offsets[v + 1]) {
        order[count++] = v;
        depth--;
        continue;
      }
      size_t const to = game->successors[vertices[v].edge++];
      if (state[to] == ACTIVE) {
        state[to] = FINISHED;
        vertices[to].edge = game->succ_offsets[to];
        stack[depth++] = to;
      }
    }
  }
  return count;
}

/* The reverse pass collects a whole SCC in members. After deleting its top
 * group, surviving vertices remember this component for the next cut. */
static void cut_component(PGGame const *game, size_t root, unsigned char *state,
                          Vertex *vertices, size_t *members,
                          Component *components, size_t *component_count,
                          bool frontier) {
  size_t count = 1;
  members[0] = root;
  state[root] = INACTIVE;
  size_t highest = 0;
  bool self_loop = false;
  for (size_t i = 0; i < count; ++i) {
    size_t const v = members[i];
    if (vertices[v].priority > highest) {
      highest = vertices[v].priority;
    }
    for (size_t edge = game->pred_offsets[v]; edge < game->pred_offsets[v + 1];
         ++edge) {
      size_t const from = game->predecessors[edge];
      self_loop |= from == v;
      if (state[from] == FINISHED) {
        state[from] = INACTIVE;
        members[count++] = from;
      }
    }
  }
  if (count == 1 && !self_loop) {
    return;
  }
  size_t const id = (*component_count)++;
  components[id] = (Component){.parent = vertices[root].parent, .rank = 1};
  if (frontier) {
    return;
  }
  for (size_t i = 0; i < count; ++i) {
    size_t const v = members[i];
    if (vertices[v].priority < highest) {
      state[v] = ACTIVE;
      vertices[v].parent = id;
    }
  }
}

int pg_scc_rank(PGGame const *game, PGSet const *domain) {
  size_t const n = game->vertex_count;
  if (pg_set_empty(domain)) {
    return 0;
  }
  Vertex *vertices = calloc(n, sizeof(*vertices));
  unsigned char *state = calloc(n, sizeof(*state));
  size_t *stack = calloc(n, sizeof(*stack));
  size_t *order = calloc(n, sizeof(*order));
  /* Each component accounts for a distinct vertex in its highest group. */
  Component *components = calloc(n, sizeof(*components));
  int rank = -1;
  if (!vertices || !state || !stack || !order || !components) {
    goto cleanup;
  }
  compress(game, domain, vertices, order, stack);
  for (size_t v = pg_set_next(domain, 0); v != SIZE_MAX;
       v = pg_set_next(domain, v + 1)) {
    state[v] = ACTIVE;
  }
  size_t count = 0;
  /* Deletions can split an SCC but never merge two parents. One SCC pass
   * finds the children of all parents at this depth. */
  for (unsigned cut = 0; cut <= SCC_CUT_BUDGET; ++cut) {
    size_t finished = finish_order(game, state, vertices, stack, order);
    if (!finished) {
      break;
    }
    while (finished) {
      size_t const root = order[--finished];
      if (state[root] == FINISHED) {
        cut_component(game, root, state, vertices, stack, components, &count,
                      cut == SCC_CUT_BUDGET);
      }
    }
  }
  rank = 0;
  while (count) {
    Component const child = components[--count];
    if (child.parent == SIZE_MAX) {
      if (child.rank > rank) {
        rank = child.rank;
      }
    } else {
      Component *parent = &components[child.parent];
      if (child.rank > parent->max_child) {
        parent->max_child = child.rank;
        parent->rank = child.rank;
      } else if (child.rank == parent->max_child) {
        parent->rank = child.rank + 1;
      }
    }
  }
cleanup:
  free(components);
  free(order);
  free(stack);
  free(state);
  free(vertices);
  return rank;
}
