#include <assert.h>

#include "scc_rank.h"

static int rank_of(char const *text, size_t exclude) {
  FILE *stream = tmpfile();
  assert(stream);
  assert(fputs(text, stream) >= 0);
  assert(fseek(stream, 0, SEEK_SET) == 0);
  PGGame game = {0};
  PGParseError error = {0};
  assert(pg_game_read(stream, &game, &error));
  fclose(stream);
  PGSet domain = {0};
  assert(pg_set_init(&domain, game.vertex_count));
  pg_set_fill(&domain);
  if (exclude != SIZE_MAX) {
    pg_set_remove(&domain, exclude);
  }
  int const rank = pg_scc_rank(&game, &domain);
  pg_set_destroy(&domain);
  pg_game_destroy(&game);
  return rank;
}

int main(void) {
  /* A chain, with and without its terminal loop. */
  char const *chain = "0 2 0 1;1 1 0 2;2 0 0 2;";
  assert(rank_of(chain, SIZE_MAX) == 1);
  assert(rank_of(chain, 2) == 0);
  /* Cutting 2 leaves the inner two-cycle. Disjoint loops are separate roots. */
  assert(rank_of("0 0 1 1;1 1 0 0,2;2 2 1 1;", SIZE_MAX) == 1);
  assert(rank_of("0 1 1 0;1 0 0 1;", SIZE_MAX) == 1);

  /* The odd priority separates the two even priority groups on the full
   * domain. Once it is shaved the three even vertices fall in a single cut. */
  char const *branch =
      "0 0 1 0,2;1 0 1 1,2;2 18446744073709551614 0 0,1;3 1 0 3;";
  assert(rank_of(branch, SIZE_MAX) == 2);
  assert(rank_of(branch, 3) == 1);

  /* The fork at vertex 2 is visible after six cuts, but not seven. */
  char const *deep = "0 0 0 0,2;1 0 0 1,2;2 2 0 0,1,3;3 3 0 2,4;"
                     "4 4 0 3,5;5 5 0 4,6;6 6 0 5,7;7 7 0 6,8;8 8 0 7;9 1 0 9;";
  assert(rank_of(deep, SIZE_MAX) == 1);
  assert(rank_of(deep, 8) == 2);
}
