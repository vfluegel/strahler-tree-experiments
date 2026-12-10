#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ad_lift_solve.h"
#include "ad_tree_json.h"
#include "pm_tree_dot.h"

typedef struct {
  JSONWriter writer;
  size_t *labels;
  size_t pm_lifts;
} Snapshot;

/* Compare the settled labels at each host, including TOP and inactive slots.
 * The route taken to the fixed point differs between runs. */
static bool ad_event(void *context, ADTraceEvent const *event) {
  Snapshot *snapshot = context;
  size_t const count = snapshot->writer.game->vertex_count;
  FILE *out = snapshot->writer.stream;
  if (event->kind == AD_TRACE_LABELS) {
    snapshot->labels[event->vertex] = event->to;
  } else if (event->kind == AD_TRACE_PHASE) {
    if (strcmp(event->name, "labels_reset") == 0) {
      for (size_t v = 0; v < count; v++) {
        snapshot->labels[v] = SIZE_MAX;
      }
    } else if (strcmp(event->name, "dominion_certified") == 0) {
      fprintf(out, "player %d ", event->player);
      json_set(&snapshot->writer, event->vertices);
      for (size_t v = 0; v < count; v++) {
        fprintf(out, " %zu", snapshot->labels[v]);
      }
      fputc('\n', out);
    } else if (strcmp(event->name, "k_raised") == 0 ||
               strcmp(event->name, "t_raised") == 0) {
      fprintf(out, "%s %zu\n", event->name, event->to);
    }
  }
  return !ferror(out);
}

static bool pm_round(PMResult const result[static 2], PGSet const *unresolved,
                     size_t round, void *context) {
  Snapshot *snapshot = context;
  FILE *out = snapshot->writer.stream;
  PGSet const shaved[2] = {0};
  assert(pm_write_json(out, snapshot->writer.game, result, unresolved, round,
                       AD_DOT_PLAYER_BOTH, nullptr, shaved));
  for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
    PMResult const *r = result + p;
    fprintf(out, "\n%d %zu ", p, r->active_count);
    json_set(&snapshot->writer, &r->region);
    snapshot->pm_lifts += r->lifts;
    for (size_t v = 0; r->measure != nullptr && v < r->vertex_count; v++) {
      PMMeasure const *measure = r->measure + v;
      if (measure->top) {
        fputs(" TOP", out);
      } else {
        fprintf(out, " [%d]", measure->length);
        for (int i = 0; i < measure->length; i++) {
          fprintf(out, "/%d.%d", measure->levels[i], measure->bits[i]);
        }
      }
    }
  }
  fputc('\n', out);
  return !ferror(out);
}

static void compare_search(PGGame const *game, PGSet const *active,
                           PMOptions pm, bool expect_savings) {
  char *data[2] = {0};
  size_t len[2] = {0};
  size_t lifts[2][2] = {0};
  for (int cold = 0; cold <= 1; cold++) {
    FILE *out = open_memstream(&data[cold], &len[cold]);
    Snapshot snapshot = {.writer = {.stream = out, .game = game},
                         .labels = calloc(game->vertex_count, sizeof(size_t))};
    assert(out != nullptr && snapshot.labels != nullptr);
    ADTrace trace = {.callback = ad_event, .context = &snapshot};
    ADLiftOptions ad = {.mode = AD_LIFT_HOST_ADAPTIVE,
                        .max_host_leaves = SIZE_MAX,
                        .lexicographic = pm.lexicographic,
                        .ratio = pm.ratio,
                        .table = pm.table,
                        .monotone_table = pm.monotone_table,
                        .skip_chain = pm.skip_chain,
                        .iter_shave = pm.incremental,
                        .cold_passes = cold,
                        .verify = true,
                        .trace = &trace};
    ADResult result = {0};
    ADLiftError error = {0};
    ADLiftSolveStats stats = {0};
    assert(ad_lift_solve(game, active, &ad, &result, &stats, &error));
    /* Includes each shaved dominion, tree, attractor and unresolved set. */
    assert(ad_json_result(&snapshot.writer, &result, AD_DOT_PLAYER_BOTH));
    lifts[cold][0] = stats.player[0].total_lifts + stats.player[1].total_lifts;
    ad_result_destroy(&result);
    free(snapshot.labels);
    PMError pm_error = {0};
    pm.verify = true;
    pm.visit_all = true;
    pm.cold_passes = cold;
    assert(pm_solve(game, active, &pm, pm_round, &snapshot, &pm_error));
    lifts[cold][1] = snapshot.pm_lifts;
    assert(fclose(out) == 0);
  }
  assert(len[0] == len[1] && memcmp(data[0], data[1], len[0]) == 0);
  if (expect_savings) {
    assert(lifts[0][0] < lifts[1][0]);
    assert(lifts[0][1] < lifts[1][1]);
  } else if (pm.incremental) {
    /* PM shaves each certificate before the next pass and lifts cold. */
    assert(lifts[0][1] == lifts[1][1]);
  }
  free(data[0]);
  free(data[1]);
}

static void check_fixture(char const *path, bool expect_default_savings) {
  PMOptions const searches[] = {
      {.algorithm = PM_STRAHLER},
      {.ratio = true},
      {.lexicographic = true},
      {.table = true},
      {.table = true, .monotone_table = true},
      {.table = true, .monotone_table = true, .skip_chain = true},
      {.lexicographic = true, .skip_chain = true},
      {.algorithm = PM_SUCCINCT}};
  PGGame game = {0};
  PGParseError error = {0};
  FILE *input = fopen(path, "r");
  assert(input != nullptr && pg_game_read(input, &game, &error));
  assert(fclose(input) == 0);
  PGSet active = {0};
  assert(pg_set_init(&active, game.vertex_count));
  pg_set_fill(&active);
  for (size_t j = 0; j < sizeof(searches) / sizeof(searches[0]); j++) {
    PMOptions options = searches[j];
    if (!options.skip_chain) {
      compare_search(&game, &active, options, expect_default_savings && j == 0);
    }
    options.incremental = true;
    compare_search(&game, &active, options, false);
  }
  pg_set_destroy(&active);
  pg_game_destroy(&game);
}

int main(void) {
  check_fixture("tests/games/split_winners.pg", true);
  check_fixture("tests/games/strahler_two.pg", true);
  check_fixture("tests/games/shave_strahler_three.pg", false);
  check_fixture("examples/strpm-nonstrict-tail.pg", false);
  /* Seeding changes PM's jump order on the lexicographic search. */
  check_fixture("tests/games/pm_jump_order.pg", false);
  return EXIT_SUCCESS;
}
