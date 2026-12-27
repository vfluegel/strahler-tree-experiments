#include <assert.h>

/* Exercise the private cache without exposing it through the solver API. */
// NOLINTNEXTLINE(bugprone-suspicious-include)
#include "ad_exact.c"

static void test_cache(void) {
  Cache cache = {0};
  size_t ids[] = {0, 1, 2, 3, 4, 128, 255, 383, 16767};
  List key = {ids, 9}, prefix = {ids, 8};
  List value = {ids + 5, 4}; /* Gaps of 127, 128 and 16384. */
  uint64_t hash = hash_key(key, 2, 1);
  assert(remember(&cache, hash, key, 2, 1, value));
  assert(!lookup(&cache, hash, prefix, 2, 1));
  assert(remember(&cache, hash, prefix, 2, 1, (List){0}));

  size_t scratch[9];
  List out;
  Entry const *entry = lookup(&cache, hash, key, 2, 1);
  assert(entry && recall(entry, key, scratch, &out));
  assert(out.n == value.n);
  assert(!memcmp(out.v, value.v, value.n * sizeof(*value.v)));
  free(out.v);

  entry = lookup(&cache, hash, prefix, 2, 1);
  assert(entry && recall(entry, prefix, scratch, &out));
  assert(!out.n);
  free(out.v);
  clear_cache(&cache);
}

static void test_cover_bound(void) {
  PGVertex vertices[] = {{.priority = 2, .owner = PG_EVEN},
                         {.priority = 1, .owner = PG_ODD}};
  size_t ids[] = {0, 1}, offsets[] = {0, 1, 2};
  PGGame game = {.vertex_count = 2,
                 .edge_count = 2,
                 .max_priority = 2,
                 .vertices = vertices,
                 .succ_offsets = offsets,
                 .successors = ids,
                 .pred_offsets = offsets,
                 .predecessors = ids};
  Mark marks[2] = {0};
  size_t queue[2];
  Work w = {.game = &game, .marks = marks, .queue = queue};
  Search search[2] = {{.d = 2}, {.d = 3}};
  assert(cover(&w, (List){ids, 2}, search));

  /* Odd starts at bound 3, so its lone loop is cached at bound 1. */
  List odd = {ids + 1, 1};
  assert(lookup(&search[PG_ODD].cache, hash_key(odd, 1, 1), odd, 1, 1));
  for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
    free(search[p].region.v);
    clear_cache(&search[p].cache);
  }
}

int main(void) {
  test_cache();
  test_cover_bound();
  return 0;
}
