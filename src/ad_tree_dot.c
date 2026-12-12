#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ad_tree_dot.h"
#include "pg_dot.h"
#include "utils.h"

[[nodiscard]] static bool begin_html_table(FILE *out) {
  return fputs("<<TABLE BORDER=\"0\" CELLBORDER=\"0\" CELLSPACING=\"4\" "
               "CELLPADDING=\"1\">",
               out) >= 0;
}

[[nodiscard]] static bool end_html_table(FILE *out) {
  return fputs("</TABLE>>", out) >= 0;
}

typedef struct {
  bool below_zero;
  uint64_t level;
  char **identifiers;
  size_t identifier_count;
  size_t identifier_capacity;
} ADDotRank;

typedef struct {
  ADDotRank *ranks;
  size_t count;
  size_t capacity;
} ADDotRanks;

static void ranks_destroy(ADDotRanks *ranks) {
  if (ranks == nullptr) {
    return;
  }
  for (size_t rank = 0; rank < ranks->count; rank++) {
    for (size_t index = 0; index < ranks->ranks[rank].identifier_count;
         index++) {
      free(ranks->ranks[rank].identifiers[index]);
    }
    free((void *)ranks->ranks[rank].identifiers);
  }
  free(ranks->ranks);
  *ranks = (ADDotRanks){0};
}

[[nodiscard]] static bool ranks_add(ADDotRanks *ranks, bool const below_zero,
                                    uint64_t const level,
                                    char const *identifier) {
  size_t rank = 0;
  while (rank < ranks->count && (ranks->ranks[rank].below_zero != below_zero ||
                                 ranks->ranks[rank].level != level)) {
    rank++;
  }
  if (rank == ranks->count) {
    if (ranks->count == ranks->capacity) {
      ArrayGrowth const growth =
          grow_array(ranks->ranks, ranks->capacity, sizeof(ranks->ranks[0]));
      if (!growth.succeeded) {
        return false;
      }
      ranks->ranks = growth.data;
      ranks->capacity = growth.capacity;
    }
    ranks->ranks[rank] = (ADDotRank){.below_zero = below_zero, .level = level};
    ranks->count++;
  }

  ADDotRank *target = ranks->ranks + rank;
  if (target->identifier_count == target->identifier_capacity) {
    ArrayGrowth const growth =
        grow_array((void *)target->identifiers, target->identifier_capacity,
                   sizeof(target->identifiers[0]));
    if (!growth.succeeded) {
      return false;
    }
    target->identifiers = (char **)growth.data;
    target->identifier_capacity = growth.capacity;
  }
  size_t const length = strlen(identifier);
  char *copy = malloc(length + 1);
  if (copy == nullptr) {
    return false;
  }
  memcpy(copy, identifier, length + 1);
  target->identifiers[target->identifier_count++] = copy;
  return true;
}

[[nodiscard]] static int compare_ranks(void const *left, void const *right) {
  ADDotRank const *first = left;
  ADDotRank const *second = right;
  if (first->below_zero != second->below_zero) {
    return first->below_zero ? 1 : -1;
  }
  return first->level > second->level   ? -1
         : first->level < second->level ? 1
                                        : 0;
}

[[nodiscard]] static bool write_bound(FILE *out, uint64_t const compact,
                                      PGPriorityMap const *map,
                                      bool const annotate) {
  char const *prefix =
      annotate ? "<BR/><FONT POINT-SIZE=\"9\">source bound = " : "";
  char const *suffix = annotate ? "</FONT>" : "";
  uint64_t original = compact;
  if (map != nullptr &&
      !pg_priority_map_original_bound(map, compact, &original)) {
    /* Even's root can have source bound UINT64_MAX + 1. */
    if (compact == 0 ||
        !pg_priority_map_original_bound(map, compact - 1, &original) ||
        original != UINT64_MAX) {
      return false;
    }
    return fprintf(out, "%s18446744073709551616%s", prefix, suffix) >= 0;
  }
  return (annotate && original == compact) ||
         fprintf(out, "%s%" PRIu64 "%s", prefix, original, suffix) >= 0;
}

[[nodiscard]] static bool write_level(FILE *out, bool const below_zero,
                                      uint64_t const compact_level,
                                      PGPriorityMap const *priority_map) {
  if (below_zero) {
    return fputs("-1", out) >= 0;
  }
  return fprintf(out, "%" PRIu64, compact_level) >= 0 &&
         write_bound(out, compact_level, priority_map, true);
}

[[nodiscard]] static bool write_rank_identifier(FILE *out,
                                                ADDotRank const *rank) {
  return rank->below_zero
             ? fputs("jurdzinski_level_m1", out) >= 0
             : fprintf(out, "jurdzinski_level_%" PRIu64, rank->level) >= 0;
}

[[nodiscard]] static bool
write_jurdzinski_ranks(FILE *out, ADDotRanks *ranks,
                       PGPriorityMap const *priority_map) {
  if (ranks->count > 1) {
    qsort(ranks->ranks, ranks->count, sizeof(ranks->ranks[0]), compare_ranks);
  }
  for (size_t rank = 0; rank < ranks->count; rank++) {
    ADDotRank const *current = ranks->ranks + rank;
    if (fputs("  ", out) < 0 || !write_rank_identifier(out, current) ||
        fputs(" [shape=plaintext, label=<<I>level</I> = ", out) < 0 ||
        !write_level(out, current->below_zero, current->level, priority_map) ||
        fputs(">];\n  { rank=same; ", out) < 0 ||
        !write_rank_identifier(out, current)) {
      return false;
    }
    for (size_t index = 0; index < current->identifier_count; index++) {
      if (fprintf(out, "; %s", current->identifiers[index]) < 0) {
        return false;
      }
    }
    if (fputs("; }\n", out) < 0) {
      return false;
    }
  }
  for (size_t rank = 1; rank < ranks->count; rank++) {
    if (fputs("  ", out) < 0 ||
        !write_rank_identifier(out, ranks->ranks + rank - 1) ||
        fputs(" -> ", out) < 0 ||
        !write_rank_identifier(out, ranks->ranks + rank) ||
        fputs(" [style=invis, weight=100];\n", out) < 0) {
      return false;
    }
  }
  return true;
}

[[nodiscard]] static bool begin_node_label(FILE *out, ADNode const *node,
                                           PGPriorityMap const *priority_map) {
  char const *name = node->player == PG_EVEN ? "Even" : "Odd";
  return begin_html_table(out) &&
         fprintf(out, "<TR><TD COLSPAN=\"2\"><B>%s</B> <I>d</I> = ", name) >=
             0 &&
         write_bound(out, node->priority_bound, priority_map, false) &&
         fputs("</TD></TR>", out) >= 0;
}

[[nodiscard]] static bool
write_classic_node_label(FILE *out, PGGame const *game, PGSet const *domain,
                         ADNode const *node, ADDotLabels const labels,
                         size_t const max_items, bool const show_tree_metrics,
                         char const *region,
                         PGPriorityMap const *priority_map) {
  bool succeeded = begin_node_label(out, node, priority_map);
  if (succeeded && labels != AD_DOT_LABEL_NONE) {
    succeeded = fprintf(out,
                        "<TR><TD>|<I>%s</I>| = %zu</TD>"
                        "<TD>|<I>A</I>| = %zu</TD></TR>",
                        region, pg_set_count(domain),
                        pg_set_count(&node->top_attractor)) >= 0;
    if (succeeded && show_tree_metrics) {
      ADTreeMetrics const metrics = ad_tree_metrics(node);
      succeeded =
          fprintf(out,
                  "<TR><TD>nodes = %zu</TD><TD>leaves = %zu</TD></TR>"
                  "<TR><TD>height = %zu</TD><TD>Strahler = %zu</TD></TR>",
                  metrics.nodes, metrics.leaves, metrics.height,
                  metrics.strahler) >= 0;
    }
  }
  if (succeeded && labels == AD_DOT_LABEL_SETS) {
    succeeded =
        fprintf(out,
                "<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>%s</I> = ", region) >=
            0 &&
        pg_dot_write_set(out, game, domain, max_items) &&
        fputs("</TD></TR>"
              "<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>A</I> = ",
              out) >= 0 &&
        pg_dot_write_set(out, game, &node->top_attractor, max_items) &&
        fputs("</TD></TR>", out) >= 0;
  }
  return succeeded && end_html_table(out);
}

[[nodiscard]] static bool write_tree_relative_node_label(
    FILE *out, PGGame const *game, PGSet const *outer, PGSet const *core,
    ADNode const *node, ADDotLabels const labels, size_t const max_items,
    bool const show_tree_metrics, char const *region,
    PGPriorityMap const *priority_map) {
  bool succeeded = begin_node_label(out, node, priority_map);
  ADTreeRelativeParts parts = {0};
  if (succeeded && labels != AD_DOT_LABEL_NONE) {
    if (!ad_tree_relative_parts(game, outer, core, node, &parts)) {
      return false;
    }
    succeeded =
        fprintf(out,
                "<TR><TD>|<I>%s</I>| = %zu</TD>"
                "<TD>|<I>H</I>| = %zu</TD></TR>"
                "<TR><TD>|<I>T</I>| = %zu</TD>"
                "<TD>|<I>S</I>| = %zu</TD></TR>",
                region, pg_set_count(outer), pg_set_count(&parts.highest),
                pg_set_count(&parts.top), pg_set_count(&parts.side)) >= 0;
    if (succeeded && show_tree_metrics) {
      ADTreeMetrics const metrics = ad_tree_metrics(node);
      succeeded =
          fprintf(out,
                  "<TR><TD>nodes = %zu</TD><TD>leaves = %zu</TD></TR>"
                  "<TR><TD>height = %zu</TD><TD>Strahler = %zu</TD></TR>",
                  metrics.nodes, metrics.leaves, metrics.height,
                  metrics.strahler) >= 0;
    }
  }
  if (succeeded && labels == AD_DOT_LABEL_SETS) {
    succeeded =
        fprintf(out,
                "<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>%s</I> = ", region) >=
            0 &&
        pg_dot_write_set(out, game, outer, max_items) &&
        fputs("</TD></TR>"
              "<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>H</I> = ",
              out) >= 0 &&
        pg_dot_write_set(out, game, &parts.highest, max_items) &&
        fputs("</TD></TR>"
              "<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>T</I> = ",
              out) >= 0 &&
        pg_dot_write_set(out, game, &parts.top, max_items) &&
        fputs("</TD></TR>"
              "<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>S</I> = ",
              out) >= 0 &&
        pg_dot_write_set(out, game, &parts.side, max_items) &&
        fputs("</TD></TR>", out) >= 0;
  }
  ad_tree_relative_parts_destroy(&parts);
  return succeeded && end_html_table(out);
}

[[nodiscard]] static bool
write_classic_edge_label(FILE *out, PGGame const *game, ADChild const *child,
                         size_t const child_index, ADDotLabels const labels,
                         size_t const max_items) {
  bool succeeded = begin_html_table(out) &&
                   fprintf(out,
                           "<TR><TD COLSPAN=\"2\"><I>i</I> = %zu</TD></TR>"
                           "<TR><TD>|<I>S</I><SUB><I>i</I></SUB>| = %zu</TD>"
                           "<TD>|<I>A</I><SUB><I>i</I></SUB>| = %zu</TD></TR>",
                           child_index + 1, pg_set_count(&child->trap),
                           pg_set_count(&child->attractor)) >= 0;
  if (succeeded && labels == AD_DOT_LABEL_SETS) {
    succeeded =
        fputs("<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>S</I><SUB><I>i</I>"
              "</SUB> = ",
              out) >= 0 &&
        pg_dot_write_set(out, game, &child->trap, max_items) &&
        fputs("</TD></TR>"
              "<TR><TD COLSPAN=\"2\" ALIGN=\"LEFT\"><I>A</I><SUB><I>i</I>"
              "</SUB> = ",
              out) >= 0 &&
        pg_dot_write_set(out, game, &child->attractor, max_items) &&
        fputs("</TD></TR>", out) >= 0;
  }
  return succeeded && end_html_table(out);
}

[[nodiscard]] static bool
write_tree_relative_edge_label(FILE *out, PGGame const *game,
                               ADChild const *child, size_t const child_index,
                               ADDotLabels const labels,
                               size_t const max_items) {
  bool succeeded =
      begin_html_table(out) &&
      fprintf(out,
              "<TR><TD><I>i</I> = %zu</TD></TR>"
              "<TR><TD>|<I>R</I><SUB><I>i</I></SUB>| = %zu"
              "</TD></TR>",
              child_index + 1, pg_set_count(&child->attractor)) >= 0;
  if (succeeded && labels == AD_DOT_LABEL_SETS) {
    succeeded = fputs("<TR><TD ALIGN=\"LEFT\"><I>R</I><SUB><I>i</I></SUB> = ",
                      out) >= 0 &&
                pg_dot_write_set(out, game, &child->attractor, max_items) &&
                fputs("</TD></TR>", out) >= 0;
  }
  return succeeded && end_html_table(out);
}

[[nodiscard]] static char *child_identifier(char const *parent,
                                            size_t const index) {
  int const needed = snprintf(nullptr, 0, "%s_%zu", parent, index);
  if (needed < 0 || (size_t)needed == SIZE_MAX) {
    return nullptr;
  }
  char *identifier = malloc((size_t)needed + 1);
  if (identifier != nullptr) {
    (void)snprintf(identifier, (size_t)needed + 1, "%s_%zu", parent, index);
  }
  return identifier;
}

typedef enum {
  JURDZINSKI_PART_HIGHEST,
  JURDZINSKI_PART_TOP,
  JURDZINSKI_PART_SIDE,
} JurdzinskiPart;

[[nodiscard]] static bool write_jurdzinski_part_name(FILE *out,
                                                     JurdzinskiPart const part,
                                                     size_t const child_index) {
  if (part == JURDZINSKI_PART_HIGHEST) {
    return fputs("<I>H</I>", out) >= 0;
  }
  if (part == JURDZINSKI_PART_TOP) {
    return fputs("<I>T</I>", out) >= 0;
  }
  return fprintf(out, "<I>S</I><SUB>%zu</SUB>", child_index + 1) >= 0;
}

[[nodiscard]] static bool
write_jurdzinski_part_label(FILE *out, PGGame const *game, PGSet const *set,
                            JurdzinskiPart const part, size_t const child_index,
                            ADDotLabels const labels, size_t const max_items,
                            ADNode const *metrics_root, bool const partial) {
  if (fputc('<', out) == EOF) {
    return false;
  }
  if (metrics_root != nullptr &&
      fprintf(out, "<B>%s%s</B><BR/>",
              metrics_root->player == PG_EVEN ? "Even" : "Odd",
              partial ? " dominion" : "") < 0) {
    return false;
  }
  if (!write_jurdzinski_part_name(out, part, child_index)) {
    return false;
  }
  if (labels == AD_DOT_LABEL_COUNTS &&
      fprintf(out, ": %zu %s", pg_set_count(set),
              pg_set_count(set) == 1 ? "vertex" : "vertices") < 0) {
    return false;
  }
  if (labels == AD_DOT_LABEL_SETS &&
      (fputs(" = ", out) < 0 || !pg_dot_write_set(out, game, set, max_items))) {
    return false;
  }
  if (metrics_root != nullptr && labels != AD_DOT_LABEL_NONE) {
    ADTreeMetrics const metrics = ad_tree_metrics(metrics_root);
    if (fprintf(out,
                "<BR/><FONT POINT-SIZE=\"10\">base tree: %zu %s; "
                "%zu %s; height %zu; Strahler %zu</FONT>",
                metrics.nodes, metrics.nodes == 1 ? "node" : "nodes",
                metrics.leaves, metrics.leaves == 1 ? "leaf" : "leaves",
                metrics.height, metrics.strahler) < 0) {
      return false;
    }
  }
  return fputc('>', out) != EOF;
}

[[nodiscard]] static char *top_leaf_identifier(char const *parent) {
  int const needed = snprintf(nullptr, 0, "%s_mininf", parent);
  if (needed < 0 || (size_t)needed == SIZE_MAX) {
    return nullptr;
  }
  char *identifier = malloc((size_t)needed + 1);
  if (identifier != nullptr) {
    (void)snprintf(identifier, (size_t)needed + 1, "%s_mininf", parent);
  }
  return identifier;
}

[[nodiscard]] static char *side_leaf_identifier(char const *parent,
                                                size_t const index) {
  int const needed = snprintf(nullptr, 0, "%s_%zu_plus", parent, index);
  if (needed < 0 || (size_t)needed == SIZE_MAX) {
    return nullptr;
  }
  char *identifier = malloc((size_t)needed + 1);
  if (identifier != nullptr) {
    (void)snprintf(identifier, (size_t)needed + 1, "%s_%zu_plus", parent,
                   index);
  }
  return identifier;
}

[[nodiscard]] static bool
write_jurdzinski_node(FILE *out, PGGame const *game, PGSet const *outer,
                      PGSet const *core, ADNode const *node,
                      char const *identifier, ADDotLabels const labels,
                      size_t const max_items, bool const show_tree_metrics,
                      bool const partial, ADDotRanks *ranks) {
  ADTreeRelativeParts parts = {0};
  if (!ad_tree_relative_parts(game, outer, core, node, &parts) ||
      fprintf(out, "  %s [label=", identifier) < 0 ||
      !write_jurdzinski_part_label(
          out, game, &parts.highest, JURDZINSKI_PART_HIGHEST, 0, labels,
          max_items, show_tree_metrics ? node : nullptr, partial) ||
      fputs("];\n", out) < 0 ||
      !ranks_add(ranks, false, node->priority_bound, identifier)) {
    ad_tree_relative_parts_destroy(&parts);
    return false;
  }

  bool const leaf_below_zero = node->priority_bound == 0;
  uint64_t const leaf_level = leaf_below_zero ? 0 : node->priority_bound - 1;
  if (!pg_set_empty(&parts.top)) {
    char *top_id = top_leaf_identifier(identifier);
    bool const succeeded =
        top_id != nullptr &&
        (labels == AD_DOT_LABEL_NONE
             ? fprintf(out, "  %s -> %s;\n", identifier, top_id) >= 0
             : fprintf(out, "  %s -> %s [label=<&minus;&infin;>];\n",
                       identifier, top_id) >= 0) &&
        fprintf(out, "  %s [shape=ellipse, label=", top_id) >= 0 &&
        write_jurdzinski_part_label(out, game, &parts.top, JURDZINSKI_PART_TOP,
                                    0, labels, max_items, nullptr, false) &&
        fputs("];\n", out) >= 0 &&
        ranks_add(ranks, leaf_below_zero, leaf_level, top_id);
    free(top_id);
    if (!succeeded) {
      ad_tree_relative_parts_destroy(&parts);
      return false;
    }
  }

  for (size_t index = 0; index < node->child_count; index++) {
    ADChild const *child = node->children + index;
    char *child_id = child_identifier(identifier, index);
    char *side_id = nullptr;
    ADTreeRelativeParts child_parts = {0};
    bool succeeded =
        child_id != nullptr &&
        ad_tree_relative_parts(game, &child->attractor, &child->trap,
                               child->subtree, &child_parts) &&
        (labels == AD_DOT_LABEL_NONE
             ? fprintf(out, "  %s -> %s [minlen=2];\n", identifier, child_id) >=
                   0
             : fprintf(out, "  %s -> %s [label=<%zu>, minlen=2];\n", identifier,
                       child_id, index + 1) >= 0);
    if (succeeded && !pg_set_empty(&child_parts.side)) {
      side_id = side_leaf_identifier(identifier, index);
      succeeded = side_id != nullptr &&
                  (labels == AD_DOT_LABEL_NONE
                       ? fprintf(out, "  %s -> %s;\n", identifier, side_id) >= 0
                       : fprintf(out, "  %s -> %s [label=<%zu<SUP>+</SUP>>];\n",
                                 identifier, side_id, index + 1) >= 0) &&
                  fprintf(out, "  %s [shape=ellipse, label=", side_id) >= 0 &&
                  write_jurdzinski_part_label(
                      out, game, &child_parts.side, JURDZINSKI_PART_SIDE, index,
                      labels, max_items, nullptr, false) &&
                  fputs("];\n", out) >= 0 &&
                  ranks_add(ranks, leaf_below_zero, leaf_level, side_id);
    }
    ad_tree_relative_parts_destroy(&child_parts);
    free(child_id);
    free(side_id);
    if (!succeeded) {
      ad_tree_relative_parts_destroy(&parts);
      return false;
    }
  }

  ad_tree_relative_parts_destroy(&parts);
  return true;
}

[[nodiscard]] static bool
write_node(FILE *out, PGGame const *game, PGSet const *domain,
           PGSet const *core, ADNode const *node, char const *identifier,
           ADDotView const view, ADDotLabels const labels,
           size_t const max_items, bool const show_tree_metrics,
           bool const partial, PGPriorityMap const *priority_map) {
  char const *region = partial ? "D" : view == AD_DOT_VIEW_CLASSIC ? "W" : "V";
  if (fprintf(out, "  %s [label=", identifier) < 0 ||
      !(view == AD_DOT_VIEW_CLASSIC
            ? write_classic_node_label(out, game, core, node, labels, max_items,
                                       show_tree_metrics, region, priority_map)
            : write_tree_relative_node_label(
                  out, game, domain, core, node, labels, max_items,
                  show_tree_metrics, region, priority_map)) ||
      fputs("];\n", out) < 0) {
    return false;
  }

  return true;
}

static bool write_edge(FILE *out, PGGame const *game, ADChild const *child,
                       size_t index, const char *identifier,
                       const char *child_id, ADDotView view, ADDotLabels labels,
                       size_t max_items) {
  return !(fprintf(out, "  %s -> %s", identifier, child_id) < 0 ||
           (labels != AD_DOT_LABEL_NONE &&
            (fputs(" [label=", out) < 0 ||
             !(view == AD_DOT_VIEW_CLASSIC
                   ? write_classic_edge_label(out, game, child, index, labels,
                                              max_items)
                   : write_tree_relative_edge_label(out, game, child, index,
                                                    labels, max_items)) ||
             fputc(']', out) == EOF)) ||
           fputs(";\n", out) < 0);
}

static bool write_tree(FILE *out, PGGame const *game, PGSet const *domain,
                       ADNode const *root, char const *root_id, ADDotView view,
                       ADDotLabels labels, size_t max_items, bool partial,
                       PGPriorityMap const *priority_map, ADDotRanks *ranks) {
  char *identifier = strdup(root_id);
  if (!identifier) {
    return false;
  }
  bool ok = true;
  for (ADWalk walk = {.node = root}; walk.node && ok;
       ad_walk_next(&walk, root)) {
    ADNode const *node = walk.node;
    if (walk.exiting) {
      if (node != root) {
        *strrchr(identifier, '_') = '\0';
      }
      continue;
    }
    PGSet const *outer = domain, *core = domain;
    if (node != root) {
      size_t index = node->sibling_index;
      ADChild const *child = &node->parent->children[index];
      char *child_id = child_identifier(identifier, index);
      ok = child_id && (ranks || write_edge(out, game, child, index, identifier,
                                            child_id, view, labels, max_items));
      free(identifier);
      identifier = child_id;
      if (!ok) {
        break;
      }
      outer = view == AD_DOT_VIEW_CLASSIC ? &child->trap : &child->attractor;
      core = &child->trap;
    }
    ok = ranks ? write_jurdzinski_node(out, game, outer, core, node, identifier,
                                       labels, max_items, node == root,
                                       node == root && partial, ranks)
               : write_node(out, game, outer, core, node, identifier, view,
                            labels, max_items, node == root,
                            node == root && partial, priority_map);
  }
  free(identifier);
  return ok;
}

[[nodiscard]] static bool write_empty(FILE *out, PGPlayer const player,
                                      bool const attach, bool const partial,
                                      bool const shaved) {
  char const *name = player == PG_EVEN ? "Even" : "Odd";
  char const *identifier = player == PG_EVEN ? "even_empty" : "odd_empty";
  if (fprintf(
          out, "  %s [label=<<B>%s</B>: %s>];\n", identifier, name,
          shaved ? "no decomposition of the remaining game; see shaved vertices"
          : partial ? "<I>D</I> = empty; no certified dominion"
                    : "<I>W</I> = empty; no decomposition") < 0) {
    return false;
  }
  return !attach || fprintf(out, "  result -> %s;\n", identifier) >= 0;
}

[[nodiscard]] static bool write_result_node(FILE *out, ADResult const *result) {
  return fprintf(out, "  result [label=\"result (synthetic%s)\"];\n",
                 result->kind == AD_RESULT_PARTIAL ? "; partial" : "") >= 0;
}

/* A partial result leaves some vertices unresolved. They are summarized on
 * their own and never attributed to either player. */
[[nodiscard]] static bool write_unresolved(FILE *out, PGGame const *game,
                                           ADResult const *result,
                                           ADDotLabels const labels,
                                           size_t const max_items) {
  if (result->kind != AD_RESULT_PARTIAL) {
    return true;
  }
  if (fputs("  unresolved [style=dashed, label=<<B>Unresolved</B>", out) < 0 ||
      (labels == AD_DOT_LABEL_COUNTS &&
       fprintf(out, ": |<I>U</I>| = %zu", pg_set_count(&result->unresolved)) <
           0) ||
      (labels == AD_DOT_LABEL_SETS &&
       (fputs(": <I>U</I> = ", out) < 0 ||
        !pg_dot_write_set(out, game, &result->unresolved, max_items)))) {
    return false;
  }
  return fputs(">];\n  result -> unresolved [style=dashed];\n", out) >= 0;
}

[[nodiscard]] static bool
write_shaved(FILE *out, PGGame const *game, PGSet const *shaved,
             char const *identifier, bool const empty_root,
             ADDotLabels const labels, size_t const max_items,
             size_t const round, size_t const t) {
  if (shaved == nullptr || pg_set_empty(shaved)) {
    return true;
  }
  char node[80];
  if (round == 0) {
    (void)snprintf(node, sizeof(node), "%s_shaved", identifier);
  } else {
    (void)snprintf(node, sizeof(node), "%s_shaved_%zu", identifier, round);
  }
  return fprintf(out,
                 "  %s [style=\"dashed,filled\", fillcolor=lightgray, "
                 "label=<<B>shaved (%s)</B>",
                 node, strcmp(identifier, "even") == 0 ? "Even" : "Odd") >= 0 &&
         (round == 0 || fprintf(out, ", round %zu", round) >= 0) &&
         (t == SIZE_MAX || fprintf(out, ", t=%zu", t) >= 0) &&
         fprintf(out, ": %zu vertices", pg_set_count(shaved)) >= 0 &&
         (labels != AD_DOT_LABEL_SETS ||
          (fputs("<BR/>", out) >= 0 &&
           pg_dot_write_set(out, game, shaved, max_items))) &&
         fprintf(out, ">];\n  %s%s -> %s [style=dashed];\n", identifier,
                 empty_root ? "_empty" : "", node) >= 0;
}

bool ad_tree_write_dot(FILE *out, PGGame const *game, ADResult const *result,
                       ADDotPlayer const player, ADDotView const view,
                       ADDotLabels const labels, size_t const max_set_items,
                       PGPriorityMap const *priority_map,
                       PGSet const shaved[2]) {
  if (out == nullptr || game == nullptr || result == nullptr ||
      player > AD_DOT_PLAYER_ODD || view > AD_DOT_VIEW_JURDZINSKI ||
      labels > AD_DOT_LABEL_NONE || result->kind > AD_RESULT_PARTIAL) {
    return false;
  }
  bool const jurdzinski = view == AD_DOT_VIEW_JURDZINSKI;
  if (fprintf(out,
              "digraph attractor_decompositions {\n"
              "  graph [rankdir=TB, ordering=out%s];\n"
              "  node [shape=box];\n",
              jurdzinski ? ", newrank=true" : "") < 0) {
    return false;
  }

  bool const both = player == AD_DOT_PLAYER_BOTH;
  bool const partial = result->kind == AD_RESULT_PARTIAL;
  ADDotRanks ranks = {0};
  bool succeeded = !both || write_result_node(out, result);
  for (size_t candidate = 0; succeeded && candidate < 2; candidate++) {
    if ((player == AD_DOT_PLAYER_EVEN && candidate != PG_EVEN) ||
        (player == AD_DOT_PLAYER_ODD && candidate != PG_ODD)) {
      continue;
    }
    char const *identifier = candidate == PG_EVEN ? "even" : "odd";
    ADNode const *root = result->decomposition[candidate];
    PGSet const *region = &result->region[candidate];
    bool has_shaved = shaved != nullptr && !pg_set_empty(&shaved[candidate]);
    for (size_t round = 0; round < result->shave_count; round++) {
      has_shaved |= !pg_set_empty(&result->shaves[round].attracted[candidate]);
    }
    if (root == nullptr) {
      succeeded =
          write_empty(out, (PGPlayer)candidate, both, partial, has_shaved);
    } else {
      succeeded =
          (!both || fprintf(out, "  result -> %s;\n", identifier) >= 0) &&
          write_tree(out, game, region, root, identifier, view, labels,
                     max_set_items, partial, priority_map,
                     jurdzinski ? &ranks : nullptr);
    }
    succeeded = succeeded &&
                write_shaved(out, game,
                             shaved == nullptr ? nullptr : &shaved[candidate],
                             identifier, root == nullptr, labels, max_set_items,
                             0, SIZE_MAX);
    for (size_t round = 0; succeeded && round < result->shave_count; round++) {
      ADShaveRound const *shave = result->shaves + round;
      succeeded = write_shaved(out, game, &shave->attracted[candidate],
                               identifier, root == nullptr, labels,
                               max_set_items, round + 1, shave->t);
      ADNode const *certificate = shave->certified.decomposition[candidate];
      if (!succeeded || certificate == nullptr) {
        continue;
      }
      char certificate_id[80];
      (void)snprintf(certificate_id, sizeof(certificate_id), "%s_round_%zu",
                     identifier, round + 1);
      PGSet const *dominion = &shave->certified.region[candidate];
      succeeded = fprintf(out, "  %s_shaved_%zu -> %s;\n", identifier,
                          round + 1, certificate_id) >= 0 &&
                  write_tree(out, game, dominion, certificate, certificate_id,
                             view, labels, max_set_items, true, priority_map,
                             jurdzinski ? &ranks : nullptr);
    }
  }
  succeeded =
      succeeded &&
      (!both || write_unresolved(out, game, result, labels, max_set_items)) &&
      (!jurdzinski || write_jurdzinski_ranks(out, &ranks, priority_map));
  ranks_destroy(&ranks);
  return succeeded && fputs("}\n", out) >= 0;
}
