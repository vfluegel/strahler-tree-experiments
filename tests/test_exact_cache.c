#include <assert.h>

/* Exercise the private cache without exposing it through the solver API. */
// NOLINTNEXTLINE(bugprone-suspicious-include)
#include "ad_exact.c"

int main(void) {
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
  assert(equal(out, value));
  free(out.v);

  entry = lookup(&cache, hash, prefix, 2, 1);
  assert(entry && recall(entry, prefix, scratch, &out));
  assert(!out.n);
  free(out.v);
  clear_cache(&cache);
  return 0;
}
