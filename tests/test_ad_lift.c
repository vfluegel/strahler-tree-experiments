#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ad_lift_solve.h"
#include "reference_solver.h"
#include "stree.h"
#include "zielonka.h"

[[nodiscard]] static PGGame parse(char const *text) {
  FILE *stream = tmpfile();
  assert(stream != nullptr);
  assert(fwrite(text, 1, strlen(text), stream) == strlen(text));
  assert(fseek(stream, 0, SEEK_SET) == 0);
  PGGame game = {0};
  PGParseError error = {0};
  assert(pg_game_read(stream, &game, &error));
  assert(fclose(stream) == 0);
  return game;
}

[[nodiscard]] static PGSet full_domain(PGGame const *game) {
  PGSet domain = {0};
  assert(pg_set_init(&domain, game->vertex_count));
  pg_set_fill(&domain);
  return domain;
}

[[nodiscard]] static ADLiftOptions options_for(ADLiftHostMode const mode,
                                               size_t const k) {
  return (ADLiftOptions){
      .mode = mode,
      .k = k,
      .max_host_leaves = 1000000,
      .schedule = AD_LIFT_SCHEDULE_ROUNDS,
      .verify = true,
  };
}

/* Solve and check the result with the verifier matching its kind. */
[[nodiscard]] static ADResult solve(PGGame const *game, PGSet const *domain,
                                    ADLiftOptions const *options,
                                    ADLiftSolveStats *stats) {
  ADResult result = {0};
  ADLiftError error = {0};
  if (!ad_lift_solve(game, domain, options, &result, stats, &error)) {
    fprintf(stderr, "lifting failed: %s\n", error.message);
    assert(false);
  }
  ADVerifyError verify_error = {0};
  bool const verified =
      result.kind == AD_RESULT_COMPLETE
          ? ad_result_verify_complete(game, domain, &result, &verify_error)
          : ad_result_verify_partial(game, domain, &result, &verify_error);
  if (!verified) {
    fprintf(stderr, "result verification failed: %s\n", verify_error.message);
    assert(false);
  }
  for (size_t player = 0; player < 2; player++) {
    if (result.decomposition[player] != nullptr) {
      assert(ad_tree_relative_verify(game, &result.region[player],
                                     result.decomposition[player],
                                     &verify_error));
    }
  }
  return result;
}

static void expect_regions(ADResult const *result, size_t const even_count,
                           size_t const odd_count) {
  assert(result->kind == AD_RESULT_COMPLETE);
  assert(pg_set_count(&result->region[PG_EVEN]) == even_count);
  assert(pg_set_count(&result->region[PG_ODD]) == odd_count);
  assert(pg_set_empty(&result->unresolved));
}

static void test_tiny_games(void) {
  struct {
    char const *text;
    size_t even;
    size_t odd;
  } const cases[] = {
      {"parity 0;\n0 0 0 0 \"even\";\n", 1, 0},
      {"parity 0;\n0 1 1 0 \"odd\";\n", 0, 1},
      {"parity 1;\n0 0 0 0 \"even\";\n1 1 1 1 \"odd\";\n", 1, 1},
      {"parity 2;\n0 1 0 1,2,0;\n1 1 1 2,0,1;\n2 2 1 2,0,1;\n", 0, 3},
      {"parity 1;\n0 0 0 0 \"low\";\n1 5 1 1 \"high\";\n", 1, 1},
      {"parity 1000;\n1000 7 1 10;\n10 2 0 1000,10;\n", 2, 0},
  };
  for (size_t index = 0; index < sizeof(cases) / sizeof(cases[0]); index++) {
    PGGame game = parse(cases[index].text);
    PGSet domain = full_domain(&game);
    ADLiftOptions const options = options_for(AD_LIFT_HOST_FULL, 0);
    ADLiftSolveStats stats = {0};
    ADResult result = solve(&game, &domain, &options, &stats);
    expect_regions(&result, cases[index].even, cases[index].odd);
    for (size_t player = 0; player < 2; player++) {
      assert(stats.player[player].k == stats.player[player].k_full);
      assert(stats.player[player].root_level % 2 == player);
      assert(stats.player[player].root_level <= game.max_priority + 1);
    }
    ad_result_destroy(&result);
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
}

static void test_ordered_two_children(void) {
  /* The least lifted decomposition matches the Zielonka one here: an Odd
   * root at 3 with an empty H, two children, and S_1 = {2}. */
  PGGame game = parse("parity 2;\n"
                      "0 1 0 1,2,0 \"bridge\";\n"
                      "1 1 1 2,0,1 \"first\";\n"
                      "2 2 1 2,0,1 \"high\";\n");
  PGSet domain = full_domain(&game);
  ADLiftOptions const options = options_for(AD_LIFT_HOST_FULL, 0);
  ADResult result = solve(&game, &domain, &options, nullptr);
  expect_regions(&result, 0, 3);
  ADNode const *odd = result.decomposition[PG_ODD];
  assert(odd != nullptr && odd->priority_bound == 3);
  assert(pg_set_empty(&odd->top_attractor));
  assert(odd->child_count == 2);
  assert(pg_set_count(&odd->children[0].trap) == 1);
  assert(pg_set_contains(&odd->children[0].trap, 1));
  assert(pg_set_count(&odd->children[0].attractor) == 2);
  assert(pg_set_contains(&odd->children[0].attractor, 2));
  assert(pg_set_contains(&odd->children[1].trap, 0));
  ADTreeMetrics const metrics = ad_tree_metrics(odd);
  assert(metrics.nodes == 3 && metrics.leaves == 2 && metrics.strahler == 2);
  ad_result_destroy(&result);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_top_attractor_and_pruning(void) {
  /* Even's root has H = {0} and T = {1}; the universal host has more nodes
   * than the single-node decomposition, so empty host branches are pruned. */
  PGGame game = parse("parity 1;\n0 2 0 0;\n1 0 0 0;\n");
  PGSet domain = full_domain(&game);
  ADLiftOptions const options = options_for(AD_LIFT_HOST_FULL, 0);
  ADLiftSolveStats stats = {0};
  ADResult result = solve(&game, &domain, &options, &stats);
  expect_regions(&result, 2, 0);
  ADNode const *even = result.decomposition[PG_EVEN];
  assert(even->priority_bound == 2 && even->child_count == 0);
  assert(pg_set_count(&even->top_attractor) == 2);
  ADTreeRelativeParts parts = {0};
  assert(ad_tree_relative_parts(&game, &result.region[PG_EVEN],
                                &result.region[PG_EVEN], even, &parts));
  assert(pg_set_count(&parts.highest) == 1 &&
         pg_set_contains(&parts.highest, 0));
  assert(pg_set_count(&parts.top) == 1 && pg_set_contains(&parts.top, 1));
  ad_tree_relative_parts_destroy(&parts);
  assert(stats.player[PG_EVEN].host_nodes > stats.player[PG_EVEN].tree.nodes);
  assert(stats.player[PG_EVEN].tree.nodes == 1);
  ad_result_destroy(&result);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_shape_differs_from_zielonka(void) {
  /* Both decompositions are valid, but the least labelling over the host
   * separates vertex 4 into its own child where Zielonka merges it. */
  PGGame game = parse("0 1 0 2;\n1 0 0 2;\n2 0 0 2;\n3 3 0 4;\n4 0 1 0,4;\n");
  PGSet domain = full_domain(&game);
  ADLiftOptions const options = options_for(AD_LIFT_HOST_FULL, 0);
  ADResult lifted = solve(&game, &domain, &options, nullptr);
  ADResult zielonka = {0};
  ZielonkaError error = {0};
  assert(
      zielonka_decompose(&game, &domain, game.max_priority, &zielonka, &error));
  assert(pg_set_equal(&lifted.region[PG_EVEN], &zielonka.region[PG_EVEN]));
  assert(ad_tree_metrics(lifted.decomposition[PG_EVEN]).nodes == 5);
  assert(ad_tree_metrics(zielonka.decomposition[PG_EVEN]).nodes == 4);
  assert(lifted.decomposition[PG_EVEN]->child_count == 2);
  ADChild const *second = lifted.decomposition[PG_EVEN]->children + 1;
  assert(pg_set_count(&second->trap) == 1 && pg_set_contains(&second->trap, 4));
  assert(pg_set_count(&second->attractor) == 2);
  ad_result_destroy(&lifted);
  ad_result_destroy(&zielonka);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_priority_bounds(void) {
  /* Raw priorities above the recursion bound are rejected; compacting them
   * first, as pg2adot does, makes the game solvable. */
  PGGame game = parse("0 9 0 1,2,0;\n1 9 1 2,0,1;\n2 1000000000000 1 2,0,1;\n");
  PGSet domain = full_domain(&game);
  ADLiftOptions const options = options_for(AD_LIFT_HOST_FULL, 0);
  ADResult result = {0};
  ADLiftError error = {0};
  assert(!ad_lift_solve(&game, &domain, &options, &result, nullptr, &error));
  assert(strstr(error.message, "recursion depth") != nullptr);

  PGPriorityMap map = {0};
  assert(pg_priority_map_build(&game, &map));
  assert(pg_priority_map_apply(&map, &game));
  result = solve(&game, &domain, &options, nullptr);
  expect_regions(&result, 0, 3);
  assert(result.decomposition[PG_ODD]->priority_bound == 3);
  assert(pg_priority_map_restore(&map, &game));
  pg_priority_map_destroy(&map);
  ad_result_destroy(&result);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static uint32_t random_state = UINT32_C(0x1f7a3c55);

[[nodiscard]] static uint32_t next_random(void) {
  random_state = random_state * UINT32_C(1103515245) + UINT32_C(12345);
  return random_state >> 8;
}

/* A random total game with self-loops, mixed owners, priority gaps, and up to
 * three successors per vertex. */
[[nodiscard]] static PGGame random_game(size_t const count,
                                        unsigned const priorities) {
  FILE *stream = tmpfile();
  assert(stream != nullptr);
  for (size_t vertex = 0; vertex < count; vertex++) {
    /* Draw in a fixed order: argument evaluation order is unspecified, so
     * calling next_random() twice in one argument list makes the games
     * compiler dependent. */
    size_t const degree = 1 + next_random() % 3;
    unsigned const priority = next_random() % priorities;
    unsigned const owner = next_random() % 2;
    assert(fprintf(stream, "%zu %u %u ", vertex, priority, owner) > 0);
    for (size_t edge = 0; edge < degree; edge++) {
      assert(fprintf(stream, edge == 0 ? "%zu" : ",%zu",
                     (size_t)(next_random() % count)) > 0);
    }
    assert(fputs(";\n", stream) >= 0);
  }
  assert(fseek(stream, 0, SEEK_SET) == 0);
  PGGame game = {0};
  PGParseError error = {0};
  assert(pg_game_read(stream, &game, &error));
  assert(fclose(stream) == 0);
  return game;
}

static void test_random_reference_agreement(void) {
  for (size_t iteration = 0; iteration < 150; iteration++) {
    PGGame game = random_game(1 + next_random() % 6, 7);
    PGSet domain = full_domain(&game);
    ADLiftOptions const options = options_for(AD_LIFT_HOST_FULL, 0);
    ADResult result = solve(&game, &domain, &options, nullptr);
    PGSet expected_even = {0};
    PGSet expected_odd = {0};
    assert(reference_solve(&game, &expected_even, &expected_odd));
    assert(result.kind == AD_RESULT_COMPLETE);
    assert(pg_set_equal(&result.region[PG_EVEN], &expected_even));
    assert(pg_set_equal(&result.region[PG_ODD], &expected_odd));
    ad_result_destroy(&result);

    /* The full n-ary host of the same height is universal too. */
    ADLiftOptions kary = options_for(AD_LIFT_HOST_KARY, 0);
    kary.arity = game.vertex_count;
    result = solve(&game, &domain, &kary, nullptr);
    assert(result.kind == AD_RESULT_COMPLETE);
    assert(pg_set_equal(&result.region[PG_EVEN], &expected_even));
    assert(pg_set_equal(&result.region[PG_ODD], &expected_odd));
    pg_set_destroy(&expected_even);
    pg_set_destroy(&expected_odd);
    ad_result_destroy(&result);
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
}

/* Larger games are beyond the brute-force reference; compare them with the
 * independent Zielonka implementation instead. */
static void test_random_zielonka_agreement(void) {
  for (size_t iteration = 0; iteration < 60; iteration++) {
    PGGame game = random_game(7 + next_random() % 18, 9);
    PGSet domain = full_domain(&game);
    ADLiftOptions const options = options_for(AD_LIFT_HOST_FULL, 0);
    ADResult result = solve(&game, &domain, &options, nullptr);
    ADResult zielonka = {0};
    ZielonkaError error = {0};
    assert(zielonka_decompose(&game, &domain, game.max_priority, &zielonka,
                              &error));
    assert(pg_set_equal(&result.region[PG_EVEN], &zielonka.region[PG_EVEN]));
    assert(pg_set_equal(&result.region[PG_ODD], &zielonka.region[PG_ODD]));
    ad_result_destroy(&zielonka);
    ad_result_destroy(&result);
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
}

static void test_restricted_soundness(void) {
  size_t partial = 0;
  for (size_t iteration = 0; iteration < 80; iteration++) {
    PGGame game = random_game(2 + next_random() % 5, 7);
    PGSet domain = full_domain(&game);
    PGSet winning[2] = {0};
    assert(reference_solve(&game, &winning[PG_EVEN], &winning[PG_ODD]));
    for (size_t k = 1;; k++) {
      ADLiftOptions const options = options_for(AD_LIFT_HOST_STRAHLER, k);
      ADLiftSolveStats stats = {0};
      ADResult result = solve(&game, &domain, &options, &stats);
      bool const universal =
          k >= stats.player[PG_EVEN].k_full && k >= stats.player[PG_ODD].k_full;
      for (size_t player = 0; player < 2; player++) {
        assert(pg_set_subset(&result.region[player], &winning[player]));
        if (universal) {
          assert(pg_set_equal(&result.region[player], &winning[player]));
        }
      }
      if (result.kind == AD_RESULT_PARTIAL) {
        partial++;
        assert(!pg_set_empty(&result.unresolved));
      }
      ad_result_destroy(&result);
      if (universal) {
        break;
      }
    }
    pg_set_destroy(&winning[PG_EVEN]);
    pg_set_destroy(&winning[PG_ODD]);
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
  /* The seed exercises genuinely partial restricted results. */
  assert(partial > 0);
}

[[nodiscard]] static ADLiftTree strahler_host(int const k, int const t,
                                              PGPlayer const player,
                                              uint64_t const root_level) {
  char *stream = stree_leaf_stream(k, t, (int)(root_level / 2) + 1);
  assert(stream != nullptr);
  OrderedTreeNode *base = nullptr;
  OrderedTreeError parse_error = {0};
  assert(ordered_tree_parse_leaf_stream(stream, &base, &parse_error));
  free(stream);
  ADLiftTree host = {0};
  ADLiftError error = {0};
  assert(ad_lift_tree_build(base, player, root_level, &host, &error));
  ordered_tree_destroy(base);
  return host;
}

static void test_schedules_agree(void) {
  /* Round-based and single-vertex short lifts reach the same least labelling.
   * Both move by one compatible position per lift, so they also perform the
   * same number of lifts. */
  for (size_t iteration = 0; iteration < 40; iteration++) {
    PGGame game = random_game(2 + next_random() % 5, 6);
    PGSet domain = full_domain(&game);
    for (size_t player = 0; player < 2; player++) {
      ADLiftTree host = strahler_host(2, 2, (PGPlayer)player, 4 + player);
      ADLiftLabelling rounds = {0};
      ADLiftLabelling single = {0};
      ADLiftError error = {0};
      assert(ad_lift_run(&game, &domain, &host, AD_LIFT_SCHEDULE_ROUNDS,
                         &rounds, &error));
      assert(ad_lift_run(&game, &domain, &host, AD_LIFT_SCHEDULE_SINGLE,
                         &single, &error));
      assert(memcmp(rounds.labels, single.labels,
                    game.vertex_count * sizeof(rounds.labels[0])) == 0);
      assert(pg_set_equal(&rounds.dominion, &single.dominion));
      assert(rounds.stats.lifts == single.stats.lifts);
      assert(rounds.stats.rounds <= single.stats.rounds);
      assert(rounds.stats.top_count == single.stats.top_count);
      ADVerifyError verify_error = {0};
      assert(ad_lift_verify(&game, &domain, &host, &rounds, &verify_error));
      ad_lift_labelling_destroy(&rounds);
      ad_lift_labelling_destroy(&single);
      ad_lift_tree_destroy(&host);
    }
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
}

static void test_seeded_labels(void) {
  for (size_t iteration = 0; iteration < 30; iteration++) {
    PGGame game = random_game(2 + next_random() % 5, 6);
    PGSet domain = full_domain(&game);
    PGSet winning[2] = {0};
    assert(reference_solve(&game, winning, winning + 1));
    for (size_t player = 0; player < 2; player++) {
      ADLiftTree host = strahler_host(2, 2, (PGPlayer)player, 4 + player);
      ADLiftLabelling cold = {0};
      ADLiftLabelling warm = {0};
      ADLiftError error = {0};
      assert(ad_lift_run(&game, &domain, &host, AD_LIFT_SCHEDULE_ROUNDS, &cold,
                         &error));
      assert(ad_lift_run_seeded(&game, &domain, &host, AD_LIFT_SCHEDULE_ROUNDS,
                                winning + 1 - player, &warm, &error));
      assert(memcmp(cold.labels, warm.labels,
                    game.vertex_count * sizeof(cold.labels[0])) == 0);
      assert(warm.stats.lifts <= cold.stats.lifts);
      ADVerifyError verify_error = {0};
      assert(ad_lift_verify(&game, &domain, &host, &warm, &verify_error));
      assert(ad_lift_continue(&game, &domain, &host, &warm, &error));
      assert(warm.stats.lifts == 0);
      assert(memcmp(cold.labels, warm.labels,
                    game.vertex_count * sizeof(cold.labels[0])) == 0);
      ad_lift_labelling_destroy(&cold);
      ad_lift_labelling_destroy(&warm);
      ADLiftLabelling unused = {0};
      PGSet wrong_size = {0};
      assert(!ad_lift_run_seeded(&game, &domain, &host, AD_LIFT_SCHEDULE_ROUNDS,
                                 &wrong_size, &unused, &error));
      ad_lift_tree_destroy(&host);
    }
    pg_set_destroy(winning);
    pg_set_destroy(winning + 1);
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
}

static void test_verifier_rejections(void) {
  /* In the Odd run on a one-node host, vertex 0 cannot stay in its regular
   * block because its only edge leads to Even's self-loop at vertex 1. */
  PGGame game = parse("0 1 1 1;\n1 0 0 1;\n");
  PGSet domain = full_domain(&game);
  ADLiftTree host = strahler_host(1, 0, PG_ODD, 1);
  ADLiftLabelling labelling = {0};
  ADLiftError error = {0};
  assert(ad_lift_run(&game, &domain, &host, AD_LIFT_SCHEDULE_ROUNDS, &labelling,
                     &error));
  assert(labelling.labels[0] == host.top && labelling.labels[1] == host.top);
  assert(pg_set_empty(&labelling.dominion));
  assert(labelling.stats.top_count == 2);
  assert(labelling.stats.max_position == SIZE_MAX);
  ADVerifyError verify_error = {0};
  assert(ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  ADNode *root = nullptr;
  assert(ad_lift_materialize(&game, &host, &labelling, &root, &error));
  assert(root == nullptr);

  /* Regular condition. */
  labelling.labels[0] = host.nodes[0].regular;
  pg_set_add(&labelling.dominion, 0);
  assert(!ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  assert(strstr(verify_error.message, "regular") != nullptr);
  /* Lazy condition. */
  labelling.labels[0] = host.top;
  pg_set_remove(&labelling.dominion, 0);
  labelling.labels[1] = host.nodes[0].minus_inf;
  pg_set_add(&labelling.dominion, 1);
  assert(!ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  assert(strstr(verify_error.message, "lazy") != nullptr);
  /* Priority compatibility. */
  labelling.labels[1] = host.nodes[0].regular;
  assert(!ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  assert(strstr(verify_error.message, "compatible") != nullptr);
  /* Dominion bookkeeping and ranges. */
  labelling.labels[1] = host.top;
  assert(!ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  assert(strstr(verify_error.message, "dominion") != nullptr);
  pg_set_remove(&labelling.dominion, 1);
  labelling.labels[1] = host.top + 1;
  assert(!ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  labelling.labels[1] = host.top;
  pg_set_remove(&domain, 1);
  assert(!ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  pg_set_add(&domain, 1);
  assert(ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  assert(!ad_lift_verify(nullptr, &domain, &host, &labelling, &verify_error));
  ad_lift_labelling_destroy(&labelling);
  ad_lift_tree_destroy(&host);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_materialize_rejects_empty_core(void) {
  /* A priority-0 vertex placed in the 1+ leaf of an empty child: valid
   * labellings never do this, and materialization refuses it. */
  PGGame game = parse("0 0 0 0;\n");
  PGSet domain = full_domain(&game);
  OrderedTreeNode *base = nullptr;
  OrderedTreeError parse_error = {0};
  assert(ordered_tree_parse_leaf_stream("0|", &base, &parse_error));
  ADLiftTree host = {0};
  ADLiftError error = {0};
  assert(ad_lift_tree_build(base, PG_EVEN, 2, &host, &error));
  ordered_tree_destroy(base);
  size_t labels[1] = {host.nodes[1].after};
  ADLiftLabelling labelling = {.labels = labels, .vertex_count = 1};
  assert(pg_set_init(&labelling.dominion, 1));
  pg_set_add(&labelling.dominion, 0);
  ADVerifyError verify_error = {0};
  assert(!ad_lift_verify(&game, &domain, &host, &labelling, &verify_error));
  ADNode *root = nullptr;
  assert(!ad_lift_materialize(&game, &host, &labelling, &root, &error));
  assert(root == nullptr && strstr(error.message, "empty child core"));
  assert(!ad_lift_materialize(&game, nullptr, &labelling, &root, &error));
  pg_set_destroy(&labelling.dominion);

  ADLiftLabelling unused = {0};
  assert(!ad_lift_run(&game, &domain, nullptr, AD_LIFT_SCHEDULE_ROUNDS, &unused,
                      &error));
  ad_lift_labelling_destroy(nullptr);
  ad_lift_tree_destroy(&host);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

/* Partial at K = 1: the Even dominion {0, 3, 4} is certified, but Even's win
 * from {1, 2} needs a Strahler-2 decomposition. */
static char const *const partial_game = "0 2 0 3;\n1 2 1 2;\n2 0 1 1,4;\n"
                                        "3 0 0 3;\n4 3 1 3;\n";

static void test_partial_and_adaptive(void) {
  PGGame game = parse(partial_game);
  PGSet domain = full_domain(&game);
  ADLiftOptions options = options_for(AD_LIFT_HOST_STRAHLER, 1);
  ADResult result = solve(&game, &domain, &options, nullptr);
  assert(result.kind == AD_RESULT_PARTIAL);
  assert(pg_set_count(&result.region[PG_EVEN]) == 3);
  assert(pg_set_empty(&result.region[PG_ODD]));
  assert(result.decomposition[PG_ODD] == nullptr);
  assert(pg_set_count(&result.unresolved) == 2);
  ADVerifyError verify_error = {0};
  assert(!ad_result_verify_complete(&game, &domain, &result, &verify_error));

  /* The partial verifier checks the dominion structure. */
  pg_set_add(&result.unresolved, 0);
  assert(!ad_result_verify_partial(&game, &domain, &result, &verify_error));
  pg_set_remove(&result.unresolved, 0);
  PGSet saved = {0};
  assert(pg_set_clone(&saved, &result.region[PG_EVEN]));
  pg_set_remove(&result.region[PG_EVEN], 4);
  pg_set_add(&result.unresolved, 4);
  assert(!ad_result_verify_partial(&game, &domain, &result, &verify_error));
  pg_set_move(&result.region[PG_EVEN], &saved);
  pg_set_remove(&result.unresolved, 4);
  assert(ad_result_verify_partial(&game, &domain, &result, &verify_error));
  ad_result_destroy(&result);

  /* Adaptive t uses U^{min(H,t+1)}_{t,H}: at t = 1, Even's U^2_{1,3}
   * already suffices, while Odd's empty region is found at t = 0. */
  options = options_for(AD_LIFT_HOST_ADAPTIVE, 0);
  ADLiftSolveStats stats = {0};
  result = solve(&game, &domain, &options, &stats);
  expect_regions(&result, 5, 0);
  assert(stats.t_full == 2);
  assert(stats.adaptive_complete && stats.first_complete_t == 1);
  assert(stats.player[PG_EVEN].first_full_t == 1);
  assert(stats.player[PG_ODD].first_full_t == 0);
  assert(stats.player[PG_EVEN].k == 2 && stats.player[PG_EVEN].t == 1);
  assert(!stats.budget_exhausted);
  ad_result_destroy(&result);

  /* A start above t_full is clamped to the universal hosts. */
  options.t = 9;
  result = solve(&game, &domain, &options, &stats);
  assert(stats.first_complete_t == 2);
  assert(stats.player[PG_EVEN].k == stats.player[PG_EVEN].k_full);
  assert(stats.player[PG_EVEN].t == stats.t_full);
  ad_result_destroy(&result);

  /* Capping K at 1 never reaches Even's Strahler-2 decomposition, so the
   * search ends partial without claiming universality. */
  options = options_for(AD_LIFT_HOST_ADAPTIVE, 1);
  result = solve(&game, &domain, &options, &stats);
  assert(result.kind == AD_RESULT_PARTIAL && !stats.adaptive_complete);
  assert(stats.player[PG_EVEN].k == 1 && stats.player[PG_EVEN].t == 2);
  ad_result_destroy(&result);

  /* The leaf limit stops the adaptive loop after t = 0 with a sound partial
   * result, but it is an error for the universal host. */
  options = options_for(AD_LIFT_HOST_ADAPTIVE, 0);
  options.max_host_leaves = 1;
  ADLiftError error = {0};
  assert(ad_lift_solve(&game, &domain, &options, &result, &stats, &error));
  assert(stats.budget_exhausted && error.message[0] != '\0');
  assert(result.kind == AD_RESULT_PARTIAL);
  assert(ad_result_verify_partial(&game, &domain, &result, &verify_error));
  ad_result_destroy(&result);
  options.max_host_leaves = 0;
  assert(!ad_lift_solve(&game, &domain, &options, &result, &stats, &error));
  options = options_for(AD_LIFT_HOST_FULL, 0);
  options.max_host_leaves = 5;
  assert(!ad_lift_solve(&game, &domain, &options, &result, &stats, &error));
  assert(stats.budget_exhausted && strstr(error.message, "limit") != nullptr);

  /* The single-vertex schedule gives the same restricted result. */
  options = options_for(AD_LIFT_HOST_STRAHLER, 1);
  options.schedule = AD_LIFT_SCHEDULE_SINGLE;
  result = solve(&game, &domain, &options, nullptr);
  assert(pg_set_count(&result.region[PG_EVEN]) == 3);
  ad_result_destroy(&result);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_exhaustive_search(void) {
  PGGame game = parse(partial_game);
  PGSet domain = full_domain(&game);
  for (size_t symmetric = 0; symmetric < 2; symmetric++) {
    for (size_t iterate = 0; iterate < 2; iterate++) {
      ADLiftOptions options = options_for(AD_LIFT_HOST_ADAPTIVE, 0);
      options.symmetric = symmetric;
      options.iter_shave = iterate;
      options.ratio = true;
      ADLiftSolveStats stats = {0};
      ADResult result = solve(&game, &domain, &options, &stats);
      expect_regions(&result, iterate ? 2 : 5, 0);
      assert(stats.adaptive_complete && stats.player[0].t == 1);
      assert(stats.player[0].k == (iterate ? 1 : 2));
      ad_result_destroy(&result);
      options.ratio = false;
      options.lexicographic = true;
      options.start_k = 2;
      options.t = 99;
      result = solve(&game, &domain, &options, &stats);
      expect_regions(&result, 5, 0);
      assert(stats.player[0].k == 2 && stats.player[0].t == 2);
      ad_result_destroy(&result);
      options.start_k = 4;
      ADLiftError error = {0};
      assert(!ad_lift_solve(&game, &domain, &options, &result, &stats, &error));
      assert(strstr(error.message, "start k") != nullptr);
    }
  }
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void expect_same_tree(ADNode const *left, ADNode const *right) {
  assert((left == nullptr) == (right == nullptr));
  if (left == nullptr) {
    return;
  }
  assert(left->player == right->player);
  assert(left->priority_bound == right->priority_bound);
  assert(pg_set_equal(&left->top_attractor, &right->top_attractor));
  assert(left->child_count == right->child_count);
  for (size_t index = 0; index < left->child_count; index++) {
    ADChild const *a = left->children + index;
    ADChild const *b = right->children + index;
    assert(pg_set_equal(&a->trap, &b->trap));
    assert(pg_set_equal(&a->attractor, &b->attractor));
    expect_same_tree(a->subtree, b->subtree);
  }
}

static void test_incremental(void) {
  size_t saved_lifts = 0;
  for (size_t iteration = 0; iteration < 60; iteration++) {
    PGGame game = random_game(2 + next_random() % 18, 7);
    PGSet domain = full_domain(&game);
    /* Exercise starts, caps, and a budget-limited partial result too. */
    ADLiftOptions options = options_for(AD_LIFT_HOST_ADAPTIVE, iteration % 3);
    options.t = iteration % 2;
    if (iteration % 4 == 0) {
      size_t const budgets[] = {1, 3, 9, 20};
      options.max_host_leaves = budgets[(iteration / 4) % 4];
      options.t = 0;
    }
    ADLiftSolveStats cold_stats = {0};
    ADResult cold = solve(&game, &domain, &options, &cold_stats);
    options.incremental = true;
    ADLiftSolveStats warm_stats = {0};
    ADResult warm = solve(&game, &domain, &options, &warm_stats);
    assert(cold.kind == warm.kind);
    assert(pg_set_equal(&cold.unresolved, &warm.unresolved));
    assert(cold_stats.budget_exhausted == warm_stats.budget_exhausted);
    assert(cold_stats.first_complete_t == warm_stats.first_complete_t);
    for (size_t player = 0; player < 2; player++) {
      assert(pg_set_equal(&cold.region[player], &warm.region[player]));
      expect_same_tree(cold.decomposition[player], warm.decomposition[player]);
      assert(cold_stats.player[player].first_full_t ==
             warm_stats.player[player].first_full_t);
      assert(warm_stats.player[player].total_lifts <=
             cold_stats.player[player].total_lifts);
      saved_lifts += cold_stats.player[player].total_lifts -
                     warm_stats.player[player].total_lifts;
    }
    ad_result_destroy(&cold);
    ad_result_destroy(&warm);
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
  assert(saved_lifts > 0);
}

static PGSet shaved_winners(ADResult const *result, PGPlayer player) {
  PGSet won = {0};
  assert(pg_set_clone(&won, &result->region[player]));
  for (size_t round = 0; round < result->shave_count; round++) {
    pg_set_union_into(&won, &result->shaves[round].attracted[player]);
  }
  return won;
}

static void check_iter_shave(PGGame const *game) {
  PGSet domain = full_domain(game);
  ADResult expected = {0};
  ZielonkaError error = {0};
  assert(
      zielonka_decompose(game, &domain, game->max_priority, &expected, &error));
  OrderedTreeNode *base = nullptr;
  OrderedTreeError tree_error = {0};
  assert(ordered_tree_parse_leaf_stream("|", &base, &tree_error));
  for (size_t mode = 0; mode < 8; mode++) {
    ADLiftOptions options = options_for(AD_LIFT_HOST_FULL, 0);
    options.iter_shave = true;
    if (mode == 1 || mode == 7) {
      options.mode = AD_LIFT_HOST_STRAHLER;
      options.k = 1;
    } else if (mode == 2) {
      options.mode = AD_LIFT_HOST_KARY;
      options.arity = 1;
    } else if (mode == 3) {
      options.mode = AD_LIFT_HOST_TREE;
      options.tree = base;
    } else if (mode == 4 || mode == 5) {
      options.mode = AD_LIFT_HOST_ADAPTIVE;
      options.incremental = mode == 5;
    }
    options.symmetric = mode >= 6;
    ADResult result = solve(game, &domain, &options, nullptr);
    if (mode == 0 || mode == 4 || mode == 5 || mode == 6) {
      assert(result.kind == AD_RESULT_COMPLETE);
    }
    for (size_t player = 0; player < 2; player++) {
      PGSet won = shaved_winners(&result, (PGPlayer)player);
      assert(pg_set_subset(&won, &expected.region[player]));
      if (result.kind == AD_RESULT_COMPLETE) {
        assert(pg_set_equal(&won, &expected.region[player]));
      }
      pg_set_destroy(&won);
    }
    ad_result_destroy(&result);
  }
  ordered_tree_destroy(base);
  ad_result_destroy(&expected);
  pg_set_destroy(&domain);
}

static void test_iter_shave(void) {
  PGGame game = parse(partial_game);
  PGSet domain = full_domain(&game);
  ADLiftOptions options = options_for(AD_LIFT_HOST_STRAHLER, 1);
  options.iter_shave = true;
  ADLiftSolveStats stats = {0};
  ADResult result = solve(&game, &domain, &options, &stats);
  assert(result.kind == AD_RESULT_COMPLETE && stats.iterations == 2);
  assert(result.shave_count == 1);
  assert(pg_set_count(&result.shaves[0].attracted[PG_EVEN]) == 3);
  assert(pg_set_count(&result.region[PG_EVEN]) == 2);
  /* Both a damaged attractor and a damaged retained certificate must fail. */
  ADVerifyError verification = {0};
  pg_set_remove(&result.shaves[0].attracted[PG_EVEN], 0);
  assert(!ad_result_verify_complete(&game, &domain, &result, &verification));
  pg_set_add(&result.shaves[0].attracted[PG_EVEN], 0);
  pg_set_add(&result.shaves[0].certified.unresolved, 0);
  assert(!ad_result_verify_complete(&game, &domain, &result, &verification));
  pg_set_remove(&result.shaves[0].certified.unresolved, 0);
  assert(ad_result_verify_complete(&game, &domain, &result, &verification));
  ad_result_destroy(&result);
  options = options_for(AD_LIFT_HOST_ADAPTIVE, 0);
  options.iter_shave = true;
  result = solve(&game, &domain, &options, &stats);
  assert(stats.first_complete_t == 0);
  assert(stats.player[PG_EVEN].first_full_t == 0);
  assert(stats.player[PG_ODD].first_full_t == 0);
  ad_result_destroy(&result);
  options.max_host_leaves = 1;
  result = solve(&game, &domain, &options, &stats);
  assert(result.kind == AD_RESULT_COMPLETE && !stats.budget_exhausted);
  assert(stats.iterations == 2 && result.shave_count == 1);
  assert(stats.player[PG_EVEN].t == 0 &&
         stats.player[PG_EVEN].host_leaves == 1);
  ad_result_destroy(&result);
  pg_set_destroy(&domain);
  check_iter_shave(&game);
  pg_game_destroy(&game);
  for (size_t trial = 0; trial < 60; trial++) {
    game = random_game(1 + next_random() % 20, 7);
    check_iter_shave(&game);
    pg_game_destroy(&game);
  }
  char const *const fixtures[] = {
      "disagree_lifting_leaves",  "disagree_lifting_strahler",
      "disagree_odd_strahler",    "disagree_shape",
      "disagree_zielonka_height", "iter_shave",
  };
  for (size_t i = 0; i < sizeof(fixtures) / sizeof(fixtures[0]); i++) {
    char path[128];
    (void)snprintf(path, sizeof(path), "tests/games/%s.pg", fixtures[i]);
    FILE *input = fopen(path, "r");
    PGParseError parse_error = {0};
    assert(input != nullptr && pg_game_read(input, &game, &parse_error));
    assert(fclose(input) == 0);
    check_iter_shave(&game);
    pg_game_destroy(&game);
  }
}

static bool ignore_trace(void *context, ADTraceEvent const *event) {
  (void)context;
  (void)event;
  return true;
}

static void compare_shave_history(ADResult const *actual,
                                  ADResult const *expected) {
  assert(actual->kind == expected->kind);
  assert(pg_set_equal(&actual->unresolved, &expected->unresolved));
  assert(actual->shave_count == expected->shave_count);
  for (size_t r = 0; r < expected->shave_count; r++) {
    ADShaveRound const *a = &actual->shaves[r];
    ADShaveRound const *b = &expected->shaves[r];
    assert(a->k == b->k && a->t == b->t);
    assert(pg_set_equal(&a->certified.unresolved, &b->certified.unresolved));
    for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
      assert(pg_set_equal(&a->certified.region[p], &b->certified.region[p]));
      assert(pg_set_equal(&a->attracted[p], &b->attracted[p]));
    }
  }
  for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
    assert(pg_set_equal(&actual->region[p], &expected->region[p]));
    PGSet won = shaved_winners(actual, p);
    PGSet expected_won = shaved_winners(expected, p);
    assert(pg_set_equal(&won, &expected_won));
    pg_set_destroy(&won);
    pg_set_destroy(&expected_won);
  }
}

static void compare_shaving_runs(PGGame const *game, PGSet const *domain,
                                 ADLiftOptions options) {
  ADLiftSolveStats stats = {0};
  ADResult actual = solve(game, domain, &options, &stats);
  ADLiftOptions reference = options;
  reference.lift_known_empty = true;
  ADLiftSolveStats lifted = {0};
  ADResult expected = solve(game, domain, &reference, &lifted);
  compare_shave_history(&actual, &expected);
  assert(stats.iterations == lifted.iterations);
  for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
    assert(stats.player[p].k == lifted.player[p].k);
    assert(stats.player[p].t == lifted.player[p].t);
    assert(stats.player[p].host_nodes == lifted.player[p].host_nodes);
    assert(stats.player[p].host_leaves == lifted.player[p].host_leaves);
    assert(stats.player[p].host_positions == lifted.player[p].host_positions);
  }
  if (options.symmetric) {
    assert(stats.iterations == 2 && stats.budget_exhausted);
    assert(stats.symmetric.certification_lifts > 0);
    assert(stats.symmetric.certification_lifts ==
           lifted.symmetric.certification_lifts);
    options.symmetric = false;
    ADResult ordinary = solve(game, domain, &options, nullptr);
    compare_shave_history(&actual, &ordinary);
    ad_result_destroy(&ordinary);
  } else if (options.table || options.ratio || options.lexicographic) {
    assert(actual.kind == AD_RESULT_COMPLETE && actual.shave_count >= 2);
    assert(actual.shaves[0].k == actual.shaves[1].k &&
           actual.shaves[0].t == actual.shaves[1].t);
    assert(stats.player[PG_EVEN].k > actual.shaves[0].k);
    assert(stats.player[PG_EVEN].total_lifts <
           lifted.player[PG_EVEN].total_lifts);
  } else {
    /* On strahler_two the two remaining vertices are both TOP for Odd. */
    assert(actual.kind == AD_RESULT_COMPLETE && stats.iterations == 2 &&
           actual.shave_count == 1);
    ADLiftStats const *odd = &stats.player[PG_ODD].lift;
    assert(odd->lifts == 0 && odd->rounds == 0 && odd->attractors == 0);
    assert(odd->top_count == 2);
    assert(odd->max_position == SIZE_MAX);
    if (!options.incremental) {
      assert(lifted.player[PG_ODD].lift.lifts > 0);
    }
  }
  ad_result_destroy(&actual);
  ad_result_destroy(&expected);
}

static void check_empty_pass(char const *path, ADLiftOptions options) {
  FILE *input = fopen(path, "r");
  PGGame game = {0};
  PGParseError error = {0};
  assert(input != nullptr && pg_game_read(input, &game, &error));
  assert(fclose(input) == 0);
  PGSet domain = full_domain(&game);
  options.mode = AD_LIFT_HOST_ADAPTIVE;
  options.iter_shave = true;
  options.verify = true;
  /* The one-leaf budget stops AD-sym on the round that still needs
   * certification. */
  options.max_host_leaves = options.symmetric ? 1 : SIZE_MAX;
  compare_shaving_runs(&game, &domain, options);
  ADTrace trace = {.callback = ignore_trace};
  options.trace = &trace;
  compare_shaving_runs(&game, &domain, options);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_empty_passes(void) {
  char const *two = "tests/games/strahler_two.pg";
  char const *three = "tests/games/shave_strahler_three.pg";
  check_empty_pass(two, (ADLiftOptions){0});
  check_empty_pass(two, (ADLiftOptions){.incremental = true});
  check_empty_pass(three, (ADLiftOptions){.table = true});
  check_empty_pass(three, (ADLiftOptions){.ratio = true});
  check_empty_pass(three, (ADLiftOptions){.lexicographic = true});
  ADLiftOptions skip_chain_tab = {
      .table = true, .monotone_table = true, .skip_chain = true};
  check_empty_pass(three, skip_chain_tab);
  skip_chain_tab.symmetric = true;
  check_empty_pass(three, skip_chain_tab);
}

static void test_table_budget_stats(void) {
  FILE *input = fopen("tests/games/disagree_lifting_strahler.pg", "r");
  PGGame game = {0};
  PGParseError parse_error = {0};
  assert(input != nullptr && pg_game_read(input, &game, &parse_error));
  assert(fclose(input) == 0);
  PGSet domain = full_domain(&game);
  for (size_t symmetric = 0; symmetric < 2; symmetric++) {
    ADLiftOptions options = options_for(AD_LIFT_HOST_ADAPTIVE, 0);
    options.table = true;
    options.iter_shave = true;
    options.symmetric = symmetric != 0;
    options.max_host_leaves = 1;
    ADLiftSolveStats stats = {0};
    ADResult result = solve(&game, &domain, &options, &stats);
    assert(result.kind == AD_RESULT_PARTIAL && stats.budget_exhausted);
    assert(stats.iterations == 6 && result.shave_count == 6);
    assert(stats.player[PG_EVEN].k == 3 && stats.player[PG_ODD].k == 2);
    assert(stats.player[PG_EVEN].t == 0 && stats.player[PG_ODD].t == 0);
    assert(stats.vertices == game.vertex_count);
    assert(stats.player[PG_EVEN].host_leaves == 1);
    assert(stats.player[PG_ODD].host_leaves == 1);
    ad_result_destroy(&result);
  }
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_nonnested_hosts(void) {
  struct {
    char const *path;
    size_t vertices;
    size_t even[2];
  } const cases[] = {
      {"examples/ad-nonmonotone.pg", 70, {70, 0}},
      {"examples/strpm-nonmonotone.pg", 44, {44, 44}},
  };
  size_t const pairs[][2] = {{3, 2}, {4, 3}};
  for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
    FILE *input = fopen(cases[i].path, "r");
    PGGame game = {0};
    PGParseError parse_error = {0};
    assert(input != nullptr && pg_game_read(input, &game, &parse_error));
    assert(fclose(input) == 0 && game.vertex_count == cases[i].vertices);
    PGSet domain = full_domain(&game);
    ADResult truth = {0};
    ZielonkaError error = {0};
    assert(
        zielonka_decompose(&game, &domain, game.max_priority, &truth, &error));
    expect_regions(&truth, game.vertex_count, 0);
    for (size_t j = 0; j < sizeof(pairs) / sizeof(pairs[0]); j++) {
      ADLiftOptions options = options_for(AD_LIFT_HOST_STRAHLER, pairs[j][0]);
      options.fixed_t = true;
      options.t = pairs[j][1];
      ADResult result = solve(&game, &domain, &options, nullptr);
      assert(pg_set_count(&result.region[PG_EVEN]) == cases[i].even[j]);
      assert(pg_set_empty(&result.region[PG_ODD]));
      assert(pg_set_count(&result.unresolved) ==
             game.vertex_count - cases[i].even[j]);
      assert((result.kind == AD_RESULT_COMPLETE) ==
             (cases[i].even[j] == game.vertex_count));
      ad_result_destroy(&result);
    }
    ad_result_destroy(&truth);
    pg_set_destroy(&domain);
    pg_game_destroy(&game);
  }
}

static void test_kary_hosts(void) {
  PGGame game = parse(partial_game);
  PGSet domain = full_domain(&game);
  ADLiftOptions options = options_for(AD_LIFT_HOST_KARY, 0);
  ADLiftSolveStats stats = {0};
  ADResult result = {0};
  ADLiftError error = {0};
  assert(!ad_lift_solve(&game, &domain, &options, &result, &stats, &error));

  /* The 1-ary host is a chain and certifies only {0, 3, 4}. */
  options.arity = 1;
  result = solve(&game, &domain, &options, &stats);
  assert(result.kind == AD_RESULT_PARTIAL);
  assert(pg_set_count(&result.region[PG_EVEN]) == 3);
  assert(stats.player[PG_EVEN].arity == 1 && stats.player[PG_EVEN].k == 0);
  assert(stats.player[PG_EVEN].host_nodes == 3);
  ad_result_destroy(&result);

  options.arity = 2;
  result = solve(&game, &domain, &options, &stats);
  expect_regions(&result, 5, 0);
  assert(stats.player[PG_EVEN].host_nodes == 7);
  assert(stats.player[PG_EVEN].host_leaves == 4);
  assert(stats.player[PG_ODD].host_nodes == 3);
  ad_result_destroy(&result);

  /* Arity n is universal. */
  options.arity = 5;
  result = solve(&game, &domain, &options, &stats);
  expect_regions(&result, 5, 0);
  ad_result_destroy(&result);

  options.max_host_leaves = 24;
  assert(!ad_lift_solve(&game, &domain, &options, &result, &stats, &error));
  assert(stats.budget_exhausted && strstr(error.message, "5-ary") != nullptr);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_tree_hosts(void) {
  PGGame game = parse(partial_game);
  PGSet domain = full_domain(&game);
  OrderedTreeNode *chain = nullptr;
  OrderedTreeError parse_error = {0};
  assert(ordered_tree_parse_leaf_stream("e|", &chain, &parse_error));
  ADLiftOptions options = options_for(AD_LIFT_HOST_TREE, 0);
  options.tree = chain;
  ADLiftSolveStats stats = {0};
  ADResult result = solve(&game, &domain, &options, &stats);
  assert(stats.player[PG_EVEN].k == 0 && stats.player[PG_EVEN].host_nodes == 2);
  assert(pg_set_subset(&result.region[PG_EVEN], &domain));
  ad_result_destroy(&result);

  /* Too deep for Odd's root level 3. */
  OrderedTreeNode *deep = nullptr;
  assert(ordered_tree_parse_leaf_stream("e,e|", &deep, &parse_error));
  options.tree = deep;
  ADLiftError error = {0};
  assert(!ad_lift_solve(&game, &domain, &options, &result, &stats, &error));
  assert(strstr(error.message, "allows at most 1") != nullptr);
  ordered_tree_destroy(deep);
  ordered_tree_destroy(chain);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

static void test_solver_inputs(void) {
  PGGame game = parse("0 0 0 0;\n1 1 1 0;\n");
  PGSet domain = full_domain(&game);
  ADLiftOptions options = options_for(AD_LIFT_HOST_STRAHLER, 0);
  ADResult result = {0};
  ADLiftError error = {0};
  assert(!ad_lift_solve(&game, &domain, &options, &result, nullptr, &error));
  options = options_for(AD_LIFT_HOST_TREE, 0);
  assert(!ad_lift_solve(&game, &domain, &options, &result, nullptr, &error));
  options = options_for(AD_LIFT_HOST_FULL, 0);
  options.incremental = true;
  assert(!ad_lift_solve(&game, &domain, &options, &result, nullptr, &error));
  options.incremental = false;
  assert(!ad_lift_solve(&game, &domain, nullptr, &result, nullptr, &error));
  assert(!ad_lift_solve(nullptr, &domain, &options, &result, nullptr, &error));
  /* Vertex 1 only moves to 0, so {1} is not total. */
  pg_set_remove(&domain, 0);
  assert(!ad_lift_solve(&game, &domain, &options, &result, nullptr, &error));

  /* Restricting the domain to the total subgame {0} works; the empty domain
   * is trivially complete. */
  pg_set_clear(&domain);
  pg_set_add(&domain, 0);
  result = solve(&game, &domain, &options, nullptr);
  expect_regions(&result, 1, 0);
  ad_result_destroy(&result);
  pg_set_clear(&domain);
  ADLiftSolveStats stats = {0};
  result = solve(&game, &domain, &options, &stats);
  expect_regions(&result, 0, 0);
  assert(result.decomposition[PG_EVEN] == nullptr && stats.vertices == 0);
  ad_result_destroy(&result);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
}

int main(void) {
  test_tiny_games();
  test_ordered_two_children();
  test_top_attractor_and_pruning();
  test_shape_differs_from_zielonka();
  test_priority_bounds();
  test_random_reference_agreement();
  test_random_zielonka_agreement();
  test_restricted_soundness();
  test_schedules_agree();
  test_seeded_labels();
  test_verifier_rejections();
  test_materialize_rejects_empty_core();
  test_partial_and_adaptive();
  test_exhaustive_search();
  test_incremental();
  test_iter_shave();
  test_empty_passes();
  test_table_budget_stats();
  test_nonnested_hosts();
  test_kary_hosts();
  test_tree_hosts();
  test_solver_inputs();
  return 0;
}
