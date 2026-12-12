#include <stdio.h>
#include <stdlib.h>

#include "ad_lift_tree.h"

static void tree_error(ADLiftError *error, char const *message) {
  if (error != nullptr) {
    (void)snprintf(error->message, sizeof(error->message), "%s", message);
  }
}

/* A base tree is either an ordered tree or a full tree in which every node
 * above the bottom level has arity children. */
typedef struct {
  OrderedTreeNode const *node;
  size_t arity;
  /* Full trees only: the number of levels below this node. */
  size_t below;
} BaseShape;

[[nodiscard]] static size_t shape_child_count(BaseShape const shape) {
  if (shape.node != nullptr) {
    return shape.node->child_count;
  }
  return shape.below == 0 ? 0 : shape.arity;
}

[[nodiscard]] static BaseShape shape_child(BaseShape const shape,
                                           size_t const index) {
  if (shape.node != nullptr) {
    return (BaseShape){.node = shape.node->children[index].child};
  }
  return (BaseShape){.arity = shape.arity, .below = shape.below - 1};
}

typedef struct {
  ADLiftTree *tree;
  size_t next_node;
  size_t next_position;
} TreeBuilder;

static size_t add_position(TreeBuilder *builder, ADPosition const position) {
  size_t const index = builder->next_position++;
  builder->tree->positions[index] = position;
  return index;
}

/* Build in preorder, then close each child's interval on the way back up. */
typedef struct {
  BaseShape base;
  size_t index, next_child;
} BuildFrame;

static void build_nodes(TreeBuilder *builder, BaseShape base, uint64_t level,
                        BuildFrame *stack) {
  ADLiftNode *nodes = builder->tree->nodes;
  size_t depth = 0;
  for (;;) {
    size_t index = builder->next_node++;
    ADLiftNode *node = &nodes[index];
    *node = (ADLiftNode){.level = level,
                         .parent = depth ? stack[depth - 1].index : SIZE_MAX,
                         .first_child = SIZE_MAX,
                         .next_sibling = SIZE_MAX,
                         .child_count = shape_child_count(base)};
    node->regular =
        add_position(builder, (ADPosition){AD_POS_REGULAR, true, level, index});
    node->minus_inf =
        add_position(builder, (ADPosition){AD_POS_MINUS_INF, level != 0,
                                           level ? level - 1 : 0, index});
    if (node->child_count) {
      node->first_child = builder->next_node;
      stack[depth++] = (BuildFrame){base, index, 1};
      base = shape_child(base, 0);
      level -= 2;
      continue;
    }
    while (depth) {
      BuildFrame *parent = &stack[depth - 1];
      nodes[index].after = add_position(
          builder, (ADPosition){AD_POS_PLUS, true, level + 1, index});
      if (parent->next_child < nodes[parent->index].child_count) {
        nodes[index].next_sibling = builder->next_node;
        base = shape_child(parent->base, parent->next_child++);
        break;
      }
      index = parent->index;
      level += 2;
      depth--;
    }
    if (depth == 0) {
      return;
    }
  }
}

[[nodiscard]] static bool build_shape(BaseShape const base, size_t const height,
                                      size_t const node_count,
                                      PGPlayer const player,
                                      uint64_t const root_level,
                                      ADLiftTree *tree, ADLiftError *error) {
  if (player > PG_ODD) {
    tree_error(error, "invalid host tree input");
    return false;
  }
  if (root_level % 2 != (uint64_t)player) {
    tree_error(error, "the host root level must have the player's parity");
    return false;
  }
  if (height > root_level / 2) {
    tree_error(error, "the host tree is too deep for its root level");
    return false;
  }
  if (node_count > SIZE_MAX / 3 || node_count > SIZE_MAX / sizeof(ADLiftNode) ||
      3 * node_count > SIZE_MAX / sizeof(ADPosition)) {
    tree_error(error, "the host tree is too large");
    return false;
  }
  /* One REGULAR and one MINUS_INF per node, one PLUS per non-root node, and
   * TOP: 3 * node_count positions in total. */
  size_t const position_count = 3 * node_count;
  tree->nodes = malloc(node_count * sizeof(tree->nodes[0]));
  tree->positions = malloc(position_count * sizeof(tree->positions[0]));
  BuildFrame *stack = height ? calloc(height, sizeof(*stack)) : nullptr;
  if ((height && stack == nullptr) || tree->nodes == nullptr ||
      tree->positions == nullptr) {
    free(stack);
    ad_lift_tree_destroy(tree);
    tree_error(error, "failed to allocate the host tree");
    return false;
  }

  TreeBuilder builder = {.tree = tree};
  build_nodes(&builder, base, root_level, stack);
  free(stack);
  tree->top = add_position(
      &builder,
      (ADPosition){.kind = AD_POS_TOP, .has_level = false, .node = SIZE_MAX});
  tree->nodes[0].after = tree->top;
  tree->player = player;
  tree->node_count = node_count;
  tree->position_count = position_count;
  tree->height = height;
  for (size_t index = 0; index < node_count; index++) {
    if (tree->nodes[index].child_count == 0) {
      tree->leaf_count++;
    }
  }
  if (builder.next_node != node_count ||
      builder.next_position != position_count) {
    ad_lift_tree_destroy(tree);
    tree_error(error, "inconsistent host tree size");
    return false;
  }
  return true;
}

bool ad_lift_tree_build(OrderedTreeNode const *base, PGPlayer const player,
                        uint64_t const root_level, ADLiftTree *tree,
                        ADLiftError *error) {
  if (tree != nullptr) {
    *tree = (ADLiftTree){0};
  }
  if (base == nullptr || tree == nullptr) {
    tree_error(error, "invalid host tree input");
    return false;
  }
  size_t height = 0;
  size_t node_count = 0;
  if (!ordered_tree_dimensions(base, &height, &node_count)) {
    tree_error(error, "the host tree is too large");
    return false;
  }
  return build_shape((BaseShape){.node = base}, height, node_count, player,
                     root_level, tree, error);
}

bool ad_lift_full_tree_size(size_t const arity, size_t const levels,
                            size_t *nodes, size_t *leaves) {
  if (arity == 0 || levels == 0 || nodes == nullptr || leaves == nullptr) {
    return false;
  }
  if (arity == 1) {
    *nodes = levels;
    *leaves = 1;
    return true;
  }
  size_t level_size = 1;
  size_t total = 1;
  for (size_t level = 1; level < levels; level++) {
    if (level_size > SIZE_MAX / arity) {
      return false;
    }
    level_size *= arity;
    if (total > SIZE_MAX - level_size) {
      return false;
    }
    total += level_size;
  }
  *nodes = total;
  *leaves = level_size;
  return true;
}

bool ad_lift_tree_build_full(size_t const arity, size_t const levels,
                             PGPlayer const player, uint64_t const root_level,
                             ADLiftTree *tree, ADLiftError *error) {
  if (tree != nullptr) {
    *tree = (ADLiftTree){0};
  }
  size_t nodes = 0;
  size_t leaves = 0;
  if (tree == nullptr || arity == 0 || levels == 0) {
    tree_error(error, "invalid full host tree input");
    return false;
  }
  if (!ad_lift_full_tree_size(arity, levels, &nodes, &leaves)) {
    tree_error(error, "the host tree is too large");
    return false;
  }
  return build_shape((BaseShape){.arity = arity, .below = levels - 1},
                     levels - 1, nodes, player, root_level, tree, error);
}

void ad_lift_tree_destroy(ADLiftTree *tree) {
  if (tree == nullptr) {
    return;
  }
  free(tree->positions);
  free(tree->nodes);
  *tree = (ADLiftTree){0};
}

bool ad_position_accepts_priority(ADLiftTree const *tree, size_t const position,
                                  uint64_t const priority) {
  if (tree == nullptr || position >= tree->position_count) {
    return false;
  }
  ADPosition const *current = tree->positions + position;
  switch (current->kind) {
  case AD_POS_REGULAR:
    return priority == current->level;
  case AD_POS_MINUS_INF:
  case AD_POS_PLUS:
    return current->has_level && priority <= current->level;
  case AD_POS_TOP:
    return true;
  }
  return false;
}

size_t ad_lift_tree_first_compatible(ADLiftTree const *tree, size_t start,
                                     uint64_t const priority) {
  /* Every position inside the block of a node η has a level at most that of
   * η, and every MINUS_INF or PLUS position below η lies at most one level
   * below η. Hence a rejecting REGULAR(η) with a low level, a rejecting
   * MINUS_INF(η), and a rejecting PLUS(c) rule out, respectively, the rest of
   * η's block, the rest of η's block, and the rest of c's parent's block. */
  if (tree == nullptr || start > tree->top) {
    return SIZE_MAX;
  }
  while (!ad_position_accepts_priority(tree, start, priority)) {
    ADPosition const *current = tree->positions + start;
    ADLiftNode const *node = tree->nodes + current->node;
    switch (current->kind) {
    case AD_POS_REGULAR:
      start = current->level < priority ? node->after : start + 1;
      break;
    case AD_POS_MINUS_INF:
      start = node->after;
      break;
    case AD_POS_PLUS:
      start = tree->nodes[node->parent].after;
      break;
    case AD_POS_TOP:
      return start;
    }
  }
  return start;
}
