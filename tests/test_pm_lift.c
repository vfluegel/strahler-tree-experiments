#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "parameter_queue.h"
#include "pg_preprocess.h"
#include "pm_internal.h"
#include "zielonka.h"

static PGGame read_game(FILE *stream) {
  PGGame game = {0};
  PGParseError error = {0};
  assert(pg_game_read(stream, &game, &error));
  return game;
}

static PGGame parse(char const *text) {
  FILE *stream = tmpfile();
  assert(stream != nullptr);
  assert(fputs(text, stream) >= 0);
  assert(fseek(stream, 0, SEEK_SET) == 0);
  PGGame game = read_game(stream);
  assert(fclose(stream) == 0);
  return game;
}

typedef struct {
  PGSet won[2];
  PGSet unresolved;
  size_t calls;
  PMParameters parameters;
} Collected;

static bool collect(PMResult const result[static 2], PGSet const *unresolved,
                    size_t const round, void *context) {
  Collected *collected = context;
  assert(round >= 1);
  for (size_t player = 0; player < 2; player++) {
    for (size_t vertex = pg_set_next(&result[player].region, 0);
         vertex != SIZE_MAX;
         vertex = pg_set_next(&result[player].region, vertex + 1)) {
      assert(!pg_set_contains(&collected->won[0], vertex));
      assert(!pg_set_contains(&collected->won[1], vertex));
    }
    pg_set_union_into(&collected->won[player], &result[player].region);
    pg_set_union_into(&collected->won[player], &result[player].attracted);
  }
  assert(pg_set_clone(&collected->unresolved, unresolved));
  collected->calls++;
  collected->parameters = result[0].parameters;
  return true;
}

static Collected solve(PGGame const *game, PGSet const *active,
                       PMOptions const *options) {
  Collected result = {0};
  assert(pg_set_init(&result.won[0], game->vertex_count));
  assert(pg_set_init(&result.won[1], game->vertex_count));
  PMError error = {0};
  if (!pm_solve(game, active, options, collect, &result, &error)) {
    fprintf(stderr, "pm_solve: %s (algorithm=%d incremental=%d)\n",
            error.message, options->algorithm, options->incremental);
    assert(pg_game_write_pgsolver(stderr, game, false));
    assert(false);
  }
  return result;
}

static void destroy(Collected *result) {
  pg_set_destroy(&result->won[0]);
  pg_set_destroy(&result->won[1]);
  pg_set_destroy(&result->unresolved);
}

static void check_game(PGGame *game, PGPreprocessOptions const *pre_options) {
  PGPreprocessResult preprocessed = {0};
  assert(pg_preprocess(game, pre_options, &preprocessed));
  assert(pg_preprocess_verify(game, &preprocessed));
  ADResult expected = {0};
  ZielonkaError error = {0};
  assert(zielonka_decompose(game, &preprocessed.active, game->max_priority,
                            &expected, &error));
  for (int algorithm = PM_STRAHLER; algorithm <= PM_SUCCINCT; algorithm++) {
    for (int incremental = 0; incremental <= 1; incremental++) {
      PMOptions options = {.algorithm = (PMAlgorithm)algorithm,
                           .incremental = incremental != 0,
                           .verify = true};
      Collected result = solve(game, &preprocessed.active, &options);
      assert(result.calls >= 1);
      assert(pg_set_subset(&result.won[0], &expected.region[0]));
      assert(pg_set_subset(&result.won[1], &expected.region[1]));
      assert(pg_set_count(&result.won[0]) + pg_set_count(&result.won[1]) +
                 pg_set_count(&result.unresolved) ==
             pg_set_count(&preprocessed.active));
      if (!incremental || pg_set_empty(&result.unresolved)) {
        assert(pg_set_empty(&result.unresolved));
        assert(pg_set_equal(&result.won[0], &expected.region[0]));
        assert(pg_set_equal(&result.won[1], &expected.region[1]));
      }
      destroy(&result);
    }
    PMOptions const fixed = {.algorithm = (PMAlgorithm)algorithm,
                             .fixed = true,
                             .parameters = {.k = 1, .t = 0, .bits = 0},
                             .verify = true};
    Collected result = solve(game, &preprocessed.active, &fixed);
    assert(result.calls == 1);
    assert(pg_set_subset(&result.won[0], &expected.region[0]));
    assert(pg_set_subset(&result.won[1], &expected.region[1]));
    assert(pg_set_count(&result.won[0]) + pg_set_count(&result.won[1]) +
               pg_set_count(&result.unresolved) ==
           pg_set_count(&preprocessed.active));
    destroy(&result);
  }
  ad_result_destroy(&expected);
  pg_preprocess_destroy(&preprocessed);
}

static void test_fixtures(void) {
  char const *const files[] = {"even_loop",
                               "odd_loop",
                               "split_winners",
                               "ordered_two_children",
                               "strahler_two",
                               "priority_gap_start",
                               "lifted_shape",
                               "shave_single",
                               "shave_loops",
                               "shave_wcwc",
                               "shave_partial",
                               "compress",
                               "sparse",
                               "disagree_lifting_leaves",
                               "disagree_lifting_strahler",
                               "disagree_odd_strahler",
                               "disagree_shape",
                               "disagree_zielonka_height"};
  for (size_t index = 0; index < sizeof(files) / sizeof(files[0]); index++) {
    for (unsigned mode = 0; mode < 4; mode++) {
      char path[128];
      assert(snprintf(path, sizeof(path), "tests/games/%s.pg", files[index]) >
             0);
      FILE *stream = fopen(path, "rb");
      assert(stream != nullptr);
      PGGame game = read_game(stream);
      assert(fclose(stream) == 0);
      PGPreprocessOptions const options = {.shave = mode % 2 ? PG_SHAVE_ALL : 0,
                                           .compress = mode >= 2};
      check_game(&game, &options);
      pg_game_destroy(&game);
    }
  }
}

static uint32_t random_state = UINT32_C(0x1f7a3c55);

static uint32_t next_random(void) {
  random_state = random_state * UINT32_C(1103515245) + UINT32_C(12345);
  return random_state >> 8;
}

static void test_generated(void) {
  for (size_t sample = 0; sample < 200; sample++) {
    size_t const count = 1 + next_random() % 24;
    FILE *stream = tmpfile();
    assert(stream != nullptr);
    for (size_t vertex = 0; vertex < count; vertex++) {
      unsigned const priority = next_random() % 9;
      unsigned const owner = next_random() % 2;
      size_t const degree = 1 + next_random() % 3;
      assert(fprintf(stream, "%zu %u %u ", vertex, priority, owner) > 0);
      for (size_t edge = 0; edge < degree; edge++) {
        size_t const to = next_random() % count;
        assert(fprintf(stream, "%s%zu", edge == 0 ? "" : ",", to) > 0);
      }
      assert(fputs(";\n", stream) >= 0);
    }
    assert(fseek(stream, 0, SEEK_SET) == 0);
    PGGame game = read_game(stream);
    assert(fclose(stream) == 0);
    PGPreprocessOptions const options = {.shave = sample % 2 ? PG_SHAVE_ALL : 0,
                                         .compress = sample % 3 == 0};
    check_game(&game, &options);
    pg_game_destroy(&game);
  }
}

static void test_successors(void) {
  for (int algorithm = PM_STRAHLER; algorithm <= PM_SUCCINCT; algorithm++) {
    for (int depth = 1; depth <= 4; depth++) {
      for (int budget = 0; budget <= 3; budget++) {
        unsigned char bits[8] = {0};
        unsigned char previous_bits[8] = {0};
        int levels[8] = {0};
        int previous_levels[8] = {0};
        int const k = depth < 3 ? depth + 1 : 3;
        PMMeasure measure = {.length = algorithm == PM_STRAHLER ? k - 1 + budget
                                                                : budget,
                             .bits = bits,
                             .levels = levels};
        if (algorithm == PM_STRAHLER) {
          for (int i = budget + 1; i < measure.length; i++) {
            levels[i] = i - budget;
          }
        }
        for (size_t step = 0; !measure.top; step++) {
          assert(step < 10000);
          PMMeasure const previous = {.length = measure.length,
                                      .bits = previous_bits,
                                      .levels = previous_levels};
          memcpy(previous_bits, bits, sizeof(bits));
          memcpy(previous_levels, levels, sizeof(levels));
          if (algorithm == PM_STRAHLER) {
            strpm_successor(&measure, depth - 1, depth, k, budget);
          } else {
            sspm_successor(&measure, depth - 1, depth);
          }
          assert(pm_compare(&measure, &previous, depth - 1) > 0);
          assert(measure.length >= 0 && measure.length <= (int)sizeof(bits));
        }
      }
    }
  }
  unsigned char bits[] = {1, 0, 1};
  int levels[] = {0, 1, 2};
  PMMeasure measure = {.length = 3, .bits = bits, .levels = levels};
  sspm_truncate(&measure, 0);
  assert(bits[0] == 1 && bits[1] == 0 && bits[2] == 0);
  assert(levels[0] == 0 && levels[1] == 1 && levels[2] == 1);
}

static void test_partial_and_rejection(void) {
  PGGame game = parse("0 2 0 3;\n1 2 1 2;\n2 0 1 1,4;\n3 0 0 3;\n4 3 1 3;\n");
  PGPreprocessOptions const pre_options = {0};
  PGPreprocessResult preprocessed = {0};
  assert(pg_preprocess(&game, &pre_options, &preprocessed));
  PMOptions options = {.algorithm = PM_STRAHLER,
                       .fixed = true,
                       .parameters = {.k = 1, .t = 1},
                       .verify = true};
  Collected result = solve(&game, &preprocessed.active, &options);
  assert(pg_set_count(&result.won[0]) == 2);
  assert(pg_set_count(&result.unresolved) == 3);
  destroy(&result);
  options.fixed = false;
  result = solve(&game, &preprocessed.active, &options);
  assert(result.parameters.k == 2 && result.parameters.t == 1);
  assert(result.calls == 1 && pg_set_empty(&result.unresolved));
  destroy(&result);
  PMResult lifted = {0};
  PMError error = {0};
  assert(pm_lift(&game, &preprocessed.active, PM_STRAHLER,
                 (PMParameters){.k = 2, .t = 1}, PG_EVEN, &lifted, &error));
  assert(pm_verify(&game, &preprocessed.active, &lifted, &error));
  unsigned char const bit = lifted.measure[0].bits[0];
  lifted.measure[0].bits[0] = 2;
  assert(!pm_verify(&game, &preprocessed.active, &lifted, &error));
  lifted.measure[0].bits[0] = bit;
  int const level = lifted.measure[0].levels[0];
  lifted.measure[0].levels[0] = -1;
  assert(!pm_verify(&game, &preprocessed.active, &lifted, &error));
  lifted.measure[0].levels[0] = level;
  lifted.measure[0].top = true;
  assert(!pm_verify(&game, &preprocessed.active, &lifted, &error));
  lifted.measure[0].top = false;
  pg_set_remove(&lifted.region, 0);
  assert(!pm_verify(&game, &preprocessed.active, &lifted, &error));
  pm_result_destroy(&lifted);
  assert(!pm_lift(nullptr, &preprocessed.active, PM_STRAHLER, (PMParameters){0},
                  PG_EVEN, &lifted, &error));
  assert(!pm_lift(&game, &preprocessed.active, PM_STRAHLER,
                  (PMParameters){.k = 0}, PG_EVEN, &lifted, &error));
  pg_preprocess_destroy(&preprocessed);
  pg_game_destroy(&game);
  game = parse("0 1 0 0;\n");
  PGSet active = {0};
  assert(pg_set_init(&active, 1));
  pg_set_fill(&active);
  assert(pm_lift(&game, &active, PM_SUCCINCT, (PMParameters){.bits = 1},
                 PG_EVEN, &lifted, &error));
  assert(lifted.measure[0].top);
  lifted.measure[0].top = false;
  pg_set_add(&lifted.region, 0);
  assert(!pm_verify(&game, &active, &lifted, &error));
  pm_result_destroy(&lifted);
  pg_set_destroy(&active);
  pg_game_destroy(&game);
}

static void test_lifo_order(void) {
  PGGame game = parse("0 1 0 1;\n1 2 0 0;\n2 3 0 0;\n"
                      "3 4 1 2;\n4 5 1 3;\n");
  PGSet active = {0};
  assert(pg_set_init(&active, game.vertex_count));
  pg_set_fill(&active);
  PMResult result = {0};
  PMError error = {0};
  assert(pm_lift(&game, &active, PM_STRAHLER, (PMParameters){.k = 2, .t = 1},
                 PG_EVEN, &result, &error));
  assert(pm_verify(&game, &active, &result, &error));
  /* Nonstrict lifts reset the tail to 00 rather than copying Oink's 10.
   * The least fixed point no longer depends on the worklist order. */
  PMMeasure const *measure = &result.measure[3];
  assert(!measure->top && measure->length == 2);
  assert(measure->levels[0] == 1 && measure->levels[1] == 1);
  assert(measure->bits[0] == 0 && measure->bits[1] == 0);
  pm_result_destroy(&result);
  pg_set_destroy(&active);
  pg_game_destroy(&game);
}

static void test_ratio_queue(void) {
  /* Generated by std::priority_queue with Oink's comparator and push order. */
  size_t const expected[][2] = {{1, 1}, {2, 1}, {2, 2}, {3, 2}, {2, 3}, {3, 3},
                                {4, 3}, {1, 2}, {4, 2}, {3, 1}, {1, 3}, {4, 1}};
  ParameterQueue queue = {0};
  assert(parameter_queue_init(&queue, 4, 3));
  for (size_t i = 0; i < sizeof(expected) / sizeof(expected[0]); i++) {
    assert(queue.count != 0);
    assert(queue.heap[0].k == expected[i][0] &&
           queue.heap[0].t == expected[i][1]);
    /* Retrying a productive pair leaves the queue unchanged. */
    parameter_queue_push(&queue, queue.heap[0]);
    assert(queue.heap[0].k == expected[i][0] &&
           queue.heap[0].t == expected[i][1]);
    parameter_queue_advance(&queue);
  }
  assert(queue.count == 0);
  parameter_queue_destroy(&queue);
  assert(parameter_queue_init(&queue, 1, 0));
  assert(queue.count == 0);
  parameter_queue_destroy(&queue);
}

static void test_repeat_fixed(void) {
  PGGame game = parse("0 1 0 2;1 0 0 2;2 0 0 2;3 3 0 4;4 0 1 0,4;");
  PGSet active = {0};
  assert(pg_set_init(&active, game.vertex_count));
  pg_set_fill(&active);
  PMOptions options = {.algorithm = PM_STRAHLER,
                       .fixed = true,
                       .parameters = {.k = 1, .t = 0},
                       .incremental = true,
                       .verify = true};
  Collected once = solve(&game, &active, &options);
  assert(once.calls == 1 && !pg_set_empty(&once.unresolved));
  destroy(&once);
  options.repeat_fixed = true;
  Collected repeated = solve(&game, &active, &options);
  assert(repeated.calls == 2 && pg_set_empty(&repeated.unresolved));
  assert(pg_set_count(&repeated.won[PG_EVEN]) == game.vertex_count);
  assert(pg_set_empty(&repeated.won[PG_ODD]));
  destroy(&repeated);
  options.incremental = false;
  PMError error = {0};
  assert(!pm_solve(&game, &active, &options, collect, nullptr, &error));
  pg_set_destroy(&active);
  pg_game_destroy(&game);
}

typedef struct {
  PGGame const *game;
  PMParameters parameters;
  PGSet remaining;
  size_t rounds;
  bool skipped[2];
} PMReplay;

static void assert_same_labels(PMResult const *actual, PMResult const *expected,
                               PGSet const *active) {
  assert(actual->active_count == expected->active_count);
  assert(pg_set_equal(&actual->region, &expected->region));
  for (size_t v = pg_set_next(active, 0); v != SIZE_MAX;
       v = pg_set_next(active, v + 1)) {
    PMMeasure const *a = &actual->measure[v];
    PMMeasure const *b = &expected->measure[v];
    assert(a->top == b->top);
    if (!b->top) {
      assert(a->length == b->length);
      for (int i = 0; i < b->length; i++) {
        assert(a->bits[i] == b->bits[i] && a->levels[i] == b->levels[i]);
      }
    }
  }
}

static void test_tiny_prefix_floors(void) {
  /* All total graphs on two named vertices, both owners and priorities 0..3. */
  char const *const edges[] = {"0", "1", "0,1"};
  PMParameters const hosts[] = {
      {.k = 1, .t = 2}, {.k = 2, .t = 0}, {.k = 2, .t = 1}, {.k = 3, .t = 2}};
  PGSet active = {0};
  assert(pg_set_init(&active, 2));
  pg_set_fill(&active);
  for (size_t graph = 0; graph < 9; graph++) {
    char text[64];
    snprintf(text, sizeof(text), "0 0 0 %s;1 0 0 %s;", edges[graph / 3],
             edges[graph % 3]);
    PGGame game = parse(text);
    for (unsigned assignment = 0; assignment < 64; assignment++) {
      for (size_t v = 0; v < 2; v++) {
        unsigned const code = (assignment >> (3 * v)) & 7U;
        game.vertices[v].priority = code / 2;
        game.vertices[v].owner = (PGPlayer)(code % 2);
      }
      game.max_priority = game.vertices[0].priority > game.vertices[1].priority
                              ? game.vertices[0].priority
                              : game.vertices[1].priority;
      for (size_t h = 0; h < sizeof(hosts) / sizeof(hosts[0]); h++) {
        for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
          PMResult cold = {0}, floored = {0};
          PMError error = {0};
          assert(
              pm_lift(&game, &active, PM_STRAHLER, hosts[h], p, &cold, &error));
          assert(pm_lift_pass(&game, &active, PM_STRAHLER, hosts[h], p, nullptr,
                              false, true, nullptr, &floored, &error));
          assert_same_labels(&floored, &cold, &active);
          pm_result_destroy(&floored);
          pm_result_destroy(&cold);
        }
      }
    }
    pg_game_destroy(&game);
  }
  pg_set_destroy(&active);
}

static bool compare_lift_round(PMResult const result[static 2],
                               PGSet const *unresolved, size_t round,
                               void *context) {
  PMReplay *replay = context;
  replay->rounds++;
  assert(round == replay->rounds);
  for (PGPlayer player = PG_EVEN; player <= PG_ODD; player++) {
    PMResult expected = {0};
    PMError error = {0};
    assert(pm_lift(replay->game, &replay->remaining, PM_STRAHLER,
                   replay->parameters, player, &expected, &error));
    PMResult const *actual = &result[player];
    assert(actual->parameters.k == expected.parameters.k &&
           actual->parameters.t == expected.parameters.t);
    assert_same_labels(actual, &expected, &replay->remaining);
    if (expected.active_count > 0 && actual->attempts == 0) {
      assert(actual->lifts == 0 && expected.attempts > 0 && expected.lifts > 0);
      replay->skipped[player] = true;
    }
    PGSet attracted = {0};
    assert(pg_attractor(replay->game, &replay->remaining, &expected.region,
                        player, &attracted));
    pg_set_subtract_into(&replay->remaining, &attracted);
    pg_set_subtract_into(&attracted, &expected.region);
    assert(pg_set_equal(&actual->attracted, &attracted));
    pg_set_destroy(&attracted);
    pm_result_destroy(&expected);
  }
  assert(pg_set_equal(unresolved, &replay->remaining));
  return true;
}

static void check_empty_pass(PGGame const *game, PMParameters parameters,
                             PGPlayer skipped, size_t rounds) {
  PMOptions const options = {.algorithm = PM_STRAHLER,
                             .parameters = parameters,
                             .fixed = true,
                             .incremental = true,
                             .repeat_fixed = true,
                             .verify = true};
  PGSet active = {0};
  assert(pg_set_init(&active, game->vertex_count));
  pg_set_fill(&active);
  PMReplay replay = {.game = game, .parameters = parameters};
  assert(pg_set_clone(&replay.remaining, &active));
  PMError error = {0};
  assert(
      pm_solve(game, &active, &options, compare_lift_round, &replay, &error));
  assert(replay.rounds == rounds && replay.skipped[skipped]);
  pg_set_destroy(&replay.remaining);
  pg_set_destroy(&active);
}

static void test_empty_passes(void) {
  FILE *input = fopen("tests/games/lifted_shape_cycle.pg", "r");
  assert(input != nullptr);
  PGGame game = read_game(input);
  assert(fclose(input) == 0);
  PMParameters const chain = {.k = 1, .t = 0};
  check_empty_pass(&game, chain, PG_ODD, 3);
  for (size_t v = 0; v < game.vertex_count; v++) {
    game.vertices[v].priority++;
    game.vertices[v].owner = 1 - game.vertices[v].owner;
  }
  game.max_priority++;
  check_empty_pass(&game, chain, PG_EVEN, 3);
  pg_game_destroy(&game);

  input = fopen("tests/games/shave_strahler_three.pg", "r");
  assert(input != nullptr);
  game = read_game(input);
  assert(fclose(input) == 0);
  check_empty_pass(&game, (PMParameters){.k = 2, .t = 1}, PG_EVEN, 2);
  pg_game_destroy(&game);
}

static void test_nonnested_hosts(void) {
  struct {
    char const *path;
    size_t vertices;
    size_t even[2];
  } const cases[] = {
      {"examples/ad-nonmonotone.pg", 70, {0, 0}},
      {"examples/strpm-nonmonotone.pg", 44, {44, 22}},
  };
  size_t const pairs[][2] = {{3, 2}, {4, 3}};
  for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
    FILE *input = fopen(cases[i].path, "r");
    assert(input != nullptr);
    PGGame game = read_game(input);
    assert(fclose(input) == 0 && game.vertex_count == cases[i].vertices);
    PGSet active = {0};
    assert(pg_set_init(&active, game.vertex_count));
    pg_set_fill(&active);
    ADResult truth = {0};
    ZielonkaError error = {0};
    assert(
        zielonka_decompose(&game, &active, game.max_priority, &truth, &error));
    assert(pg_set_count(&truth.region[PG_EVEN]) == game.vertex_count);
    assert(pg_set_empty(&truth.region[PG_ODD]));
    for (size_t j = 0; j < sizeof(pairs) / sizeof(pairs[0]); j++) {
      PMOptions const options = {
          .algorithm = PM_STRAHLER,
          .fixed = true,
          .parameters = {.k = pairs[j][0], .t = pairs[j][1]},
          .verify = true};
      Collected result = solve(&game, &active, &options);
      assert(result.calls == 1);
      assert(pg_set_count(&result.won[PG_EVEN]) == cases[i].even[j]);
      assert(pg_set_empty(&result.won[PG_ODD]));
      assert(pg_set_count(&result.unresolved) ==
             game.vertex_count - cases[i].even[j]);
      destroy(&result);
    }
    ad_result_destroy(&truth);
    pg_set_destroy(&active);
    pg_game_destroy(&game);
  }
}

static void test_nonstrict_tail(void) {
  FILE *input = fopen("examples/strpm-nonstrict-tail.pg", "r");
  assert(input != nullptr);
  PGGame game = read_game(input);
  assert(fclose(input) == 0 && game.vertex_count == 32);
  PGSet active = {0};
  assert(pg_set_init(&active, game.vertex_count));
  pg_set_fill(&active);
  PMError error = {0};
  for (size_t t = 1; t <= 2; t++) {
    for (PGPlayer player = PG_EVEN; player <= PG_ODD; player++) {
      PMResult result = {0};
      assert(pm_lift(&game, &active, PM_STRAHLER,
                     (PMParameters){.k = 2, .t = t}, player, &result, &error));
      assert(pm_verify(&game, &active, &result, &error));
      for (size_t v = 0; v < 32; v++) {
        assert(pg_set_contains(&result.region, v) ==
               (player == PG_EVEN ? v < 31 : v == 31));
        if ((player == PG_EVEN && v >= 22 && v <= 30) ||
            (player == PG_ODD && v == 31)) {
          PMMeasure const *m = &result.measure[v];
          assert(!m->top && m->length == (int)t + 1);
          for (int i = 0; i < m->length; i++) {
            assert(m->bits[i] == 0);
            assert(m->levels[i] == (player == PG_EVEN ? 1 : 0));
          }
        }
      }
      pm_result_destroy(&result);
    }
    PMOptions const options = {.algorithm = PM_STRAHLER,
                               .fixed = true,
                               .parameters = {.k = 2, .t = t},
                               .incremental = true,
                               .repeat_fixed = true,
                               .verify = true};
    Collected result = solve(&game, &active, &options);
    assert(result.calls == 1 && pg_set_empty(&result.unresolved));
    assert(pg_set_count(&result.won[PG_EVEN]) == 31);
    assert(pg_set_count(&result.won[PG_ODD]) == 1);
    destroy(&result);
  }
  pg_set_destroy(&active);
  pg_game_destroy(&game);
}

static void test_priority_order(void) {
  PGGame game = parse("0 0 0 0;1 511 0 0;2 256 0 0;3 511 0 0;"
                      "4 0 0 0;5 4096 0 0;");
  size_t const vertices[] = {0, 4, 2, 1, 3, 5};
  size_t const predecessors[] = {5, 3, 1, 2, 4, 0};
  PGSet active = {0};
  assert(pg_set_init(&active, game.vertex_count));
  pg_set_fill(&active);
  PMError error = {0};
  PMParameters const parameters = {.k = 1, .t = 1};
  PMResult uncached = {0}, cached = {0};
  assert(pm_lift(&game, &active, PM_STRAHLER, parameters, PG_EVEN, &uncached,
                 &error));
  assert(memcmp(uncached.order, vertices, sizeof(vertices)) == 0);
  size_t *order = pm_lift_order(&game);
  assert(order != nullptr);
  assert(memcmp(order + game.vertex_count, predecessors,
                sizeof(predecessors)) == 0);
  game.priority_order = order;
  assert(pm_lift(&game, &active, PM_STRAHLER, parameters, PG_EVEN, &cached,
                 &error));
  assert(memcmp(cached.order, vertices, sizeof(vertices)) == 0);
  assert(cached.lifts == uncached.lifts);
  assert(cached.attempts == uncached.attempts);
  assert(pg_set_equal(&cached.region, &uncached.region));
  pm_result_destroy(&cached);
  pm_result_destroy(&uncached);
  free(order);
  pg_set_destroy(&active);
  pg_game_destroy(&game);
}

int main(void) {
  test_tiny_prefix_floors();
  test_priority_order();
  test_nonstrict_tail();
  test_nonnested_hosts();
  test_repeat_fixed();
  test_empty_passes();
  test_ratio_queue();
  test_successors();
  test_partial_and_rejection();
  test_lifo_order();
  test_fixtures();
  test_generated();
  return EXIT_SUCCESS;
}
