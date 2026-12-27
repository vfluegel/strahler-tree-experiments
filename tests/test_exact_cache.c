#include <assert.h>

/* Exercise the private cache without exposing it through the solver API. */
// NOLINTNEXTLINE(bugprone-suspicious-include)
#include "ad_exact.c"

static void test_cache(void) {
  Cache cache = {0};
  /* The stored value has gaps 63, 64, 8191 and 8192. */
  uint32_t ids[] = {0, 1, 2, 3, 4, 63, 128, 8320, 16513};
  List key = {ids, 9}, prefix = {ids, 8};
  List value = {ids + 5, 4};
  uint32_t scratch[9];
  uint64_t hash = hash_key(key, 2, 1);
  assert(remember(&cache, hash, key, 2, 1, value, scratch));
  assert(!lookup(&cache, hash, prefix, 2, 1));
  /* Same hash and count, different endpoint of the first run. */
  ids[4]++;
  assert(!lookup(&cache, hash, key, 2, 1));
  ids[4]--;
  assert(remember(&cache, hash, prefix, 2, 1, (List){0}, scratch));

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

static void test_gaps(void) {
  struct {
    uint32_t gap;
    size_t count, bytes;
  } cases[] = {{0, 0, 0}, {63, 1, 1}, {64, 1, 2}, {8191, 1, 2}, {8192, 1, 3}};
  Cache cache = {0};
  uint32_t scratch[2];
  for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
    List key = {&cases[i].gap, cases[i].count};
    uint64_t hash = hash_key(key, 2, 1);
    assert(remember(&cache, hash, key, 2, 1, (List){0}, scratch));
    Entry const *entry = lookup(&cache, hash, key, 2, 1);
    assert(entry && entry->key_bytes == cases[i].bytes);
  }
  clear_cache(&cache);
}

static void test_runs(void) {
  Cache cache = {0};
  uint32_t ids[258], scratch[258];
  for (uint32_t i = 0; i < 256; i++)
    ids[i] = 64 + i;
  ids[257] = SIZE_MAX > UINT32_MAX ? UINT32_MAX - 1 : 65536;
  ids[256] = ids[257] - 1;
  List key = {ids, 258}, value = {ids + 128, 130}, out;
  uint64_t hash = hash_key(key, 2, 1);
  assert(remember(&cache, hash, key, 2, 1, value, scratch));
  /* Force the same hash with only the first endpoint changed. */
  ids[0]--;
  assert(!lookup(&cache, hash, key, 2, 1));
  ids[0]++;
  Entry const *entry = lookup(&cache, hash, key, 2, 1);
  assert(entry && entry->key_bytes == (SIZE_MAX > UINT32_MAX ? 10 : 8));
  assert(entry->data[entry->key_bytes - 1] == 2); /* Final run length. */
  assert(entry->complement && recall(entry, key, scratch, &out));
  assert(out.n == value.n && !memcmp(out.v, value.v, value.n * sizeof(*ids)));
  free(out.v);
  clear_cache(&cache);
}

static void test_attract_and_cover(void) {
  PGVertex vertices[] = {{.priority = 1, .owner = PG_ODD},
                         {.priority = 2, .owner = PG_EVEN}};
  PGGame game = {.vertex_count = 2,
                 .edge_count = 3,
                 .max_priority = 2,
                 .vertices = vertices,
                 .succ_offsets = (size_t[]){0, 1, 3},
                 .successors = (size_t[]){0, 0, 1},
                 .pred_offsets = (size_t[]){0, 2, 3},
                 .predecessors = (size_t[]){0, 1, 1}};
  Mark marks[2] = {[1] = {.generation = 1, .pending = 1}};
  uint32_t queue[2], list[] = {0, 1};
  Work w = {
      .game = &game, .marks = marks, .queue = queue, .generation = UINT32_MAX};

  /* On wrap, the stale mark must not admit predecessor 1 from outside {0}. */
  List odd = {list, 1};
  List a = attract(&w, odd, odd, PG_EVEN);
  assert(a.n == 1 && a.v[0] == 0);

  /* Even's first failed peel keeps 1. Filtering in place would overwrite 0. */
  Search search[2] = {{.d = 2}, {.d = 3}};
  assert(cover(&w, (List){list, 2}, search));
  assert(list[0] == 0 && list[1] == 1);
  List even = search[PG_EVEN].region;
  assert(even.n == 1 && even.v[0] == 1);
  assert(even.v != list && even.v != list + 1);

  /* Odd starts at bound 3, so its lone loop is cached at bound 1. */
  assert(lookup(&search[PG_ODD].cache, hash_key(odd, 1, 1), odd, 1, 1));
  for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
    free(search[p].region.v);
    clear_cache(&search[p].cache);
  }
}

int main(void) {
  test_cache();
  test_gaps();
  test_runs();
  test_attract_and_cover();
  return 0;
}
