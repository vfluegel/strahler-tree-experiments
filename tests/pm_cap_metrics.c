#include <assert.h>
#include <pthread.h>
#include <string.h>

#include "pm_lift.h"

typedef struct {
  PGGame const *game;
  PGSet const *active;
  PGPlayer player;
} Pass;

static void lift(Pass const *pass) {
  PMResult result = {0};
  PMError error = {0};
  assert(pm_lift(pass->game, pass->active, PM_STRAHLER,
                 (PMParameters){.k = 2, .t = 2}, pass->player, &result,
                 &error));
  if (result.active_count) {
    assert(pm_verify(pass->game, pass->active, &result, &error));
    assert(result.depth == 134217728 && result.measure[0].top);
  }
  pm_result_destroy(&result);
}

static void *repeat(void *arg) {
  for (int i = 0; i < 3000; ++i) {
    lift(arg);
  }
  return nullptr;
}

int main(int argc, char **argv) {
  assert(argc == 2);
  PGGame game = {0};
  PGParseError error = {0};
  PGSet active = {0};
  assert(pg_game_read(stdin, &game, &error));
  assert(pg_set_init(&active, game.vertex_count));
  Pass passes[] = {{&game, &active, PG_EVEN}, {&game, &active, PG_ODD}};
  if (strcmp(argv[1], "off") != 0) {
    pg_set_fill(&active);
    lift(&passes[0]);
  } else {
    pthread_t threads[2];
    for (int i = 0; i < 2; ++i) {
      lift(&passes[i]); /* Serial reference records for both players. */
    }
    for (int i = 0; i < 2; ++i) {
      assert(pthread_create(threads + i, nullptr, repeat, passes + i) == 0);
    }
    for (int i = 0; i < 2; ++i) {
      assert(pthread_join(threads[i], nullptr) == 0);
    }
  }
  pg_set_destroy(&active);
  pg_game_destroy(&game);
}
