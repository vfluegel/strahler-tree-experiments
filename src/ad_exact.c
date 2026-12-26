/* Exact Strahler number. Algorithm and original program by Marcin Jurdziński.
 */
#include <stdlib.h>
#include <string.h>

#include "ad_exact.h"
#include "pg_attractor.h"
#include "utils.h"

typedef struct {
  size_t *v;
  size_t n;
} List;

static bool allocate(List *list, size_t n) {
  list->n = n;
  list->v = n ? malloc(n * sizeof(*list->v)) : nullptr;
  return !n || list->v;
}

static bool copy(List *out, List x) {
  if (!allocate(out, x.n))
    return false;
  if (x.n)
    memcpy(out->v, x.v, x.n * sizeof(*x.v));
  return true;
}

static bool equal(List x, List y) {
  return x.n == y.n && (!x.n || !memcmp(x.v, y.v, x.n * sizeof(*x.v)));
}

/* Both lists are sorted and y is a subset of x. */
static bool difference(List *out, List x, List y) {
  if (!y.n)
    return copy(out, x);
  if (y.n > x.n || !allocate(out, x.n - y.n))
    return false;
  if (!out->n)
    return true;
  for (size_t i = 0, j = 0; i < x.n; i++) {
    if (j < y.n && x.v[i] == y.v[j])
      j++;
    else
      out->v[i - j] = x.v[i];
  }
  return true;
}

static void add_vertices(PGSet *set, List x) {
  for (size_t i = 0; i < x.n; i++)
    pg_set_add(set, x.v[i]);
}

typedef struct {
  size_t generation, pending;
  PGPlayer winner;
} Mark;

typedef struct {
  PGGame const *game;
  Mark *marks;
  size_t generation;
  size_t *queue;
} Work;

static List high(Work *w, List x, uint64_t d) {
  List target = {.v = w->queue};
  for (size_t i = 0; i < x.n; i++)
    if (w->game->vertices[x.v[i]].priority >= d)
      target.v[target.n++] = x.v[i];
  return target;
}

/* Return the borrowed queue. A zero pending count marks membership in it.
 * Scan internal successors only when the first attracted edge arrives. */
static List attract(Work *w, List x, List target, PGPlayer player) {
  PGGame const *game = w->game;
  if (++w->generation == 0) {
    for (size_t i = 0; i < game->vertex_count; i++)
      w->marks[i].generation = 0;
    w->generation++;
  }
  for (size_t i = 0; i < x.n; i++) {
    Mark *m = &w->marks[x.v[i]];
    m->generation = w->generation;
    m->pending = SIZE_MAX;
  }
  List a = {w->queue, target.n};
  for (size_t i = 0; i < target.n; i++) {
    a.v[i] = target.v[i];
    w->marks[a.v[i]].pending = 0;
  }
  for (size_t i = 0; i < a.n; i++) {
    size_t u = a.v[i];
    for (size_t e = game->pred_offsets[u]; e < game->pred_offsets[u + 1]; e++) {
      size_t v = game->predecessors[e];
      Mark *m = &w->marks[v];
      if (m->generation != w->generation || !m->pending)
        continue;
      if (game->vertices[v].owner != player) {
        if (m->pending == SIZE_MAX) {
          m->pending = 0;
          for (size_t j = game->succ_offsets[v]; j < game->succ_offsets[v + 1];
               j++)
            m->pending +=
                w->marks[game->successors[j]].generation == w->generation;
        }
        if (--m->pending)
          continue;
      }
      m->pending = 0;
      a.v[a.n++] = v;
    }
  }
  return a;
}

/* Filter in input order so the remainder stays sorted, even in place. */
static void filter(Work const *w, List x, List *out) {
  out->n = 0;
  for (size_t i = 0; i < x.n; i++)
    if (w->marks[x.v[i]].pending)
      out->v[out->n++] = x.v[i];
}

static bool remainder_of(Work const *w, List x, List a, List *out) {
  if (!allocate(out, x.n - a.n))
    return false;
  if (out->n)
    filter(w, x, out);
  return true;
}

static uint64_t maximum(PGGame const *game, List x) {
  uint64_t d = 0;
  for (size_t i = 0; i < x.n; i++)
    if (game->vertices[x.v[i]].priority > d)
      d = game->vertices[x.v[i]].priority;
  return d;
}

/* Zielonka writes winners into the marks. Tentatively assign the top
 * attractor to p, then overwrite it if the opponent wins below. */
static bool zielonka(Work *w, List full) {
  typedef struct {
    List x;
    PGPlayer player;
    bool returning;
  } Frame;
  Frame *stack = nullptr;
  size_t depth = 0, capacity = 0;
  Frame root = {0};
  if (!copy(&root.x, full))
    return false;
  PUSH_OR(stack, depth, capacity, root, {
    free(root.x.v);
    return false;
  });
  while (depth) {
    Frame *f = &stack[depth - 1];
    if (!f->x.n) {
      free(f->x.v);
      depth--;
      continue;
    }
    if (!f->returning) {
      uint64_t d = maximum(w->game, f->x);
      f->player = (PGPlayer)(d % 2);
      f->returning = true;
      List a = attract(w, f->x, high(w, f->x, d), f->player);
      for (size_t i = 0; i < a.n; i++)
        w->marks[a.v[i]].winner = f->player;
      Frame child = {0};
      if (!remainder_of(w, f->x, a, &child.x))
        goto fail;
      PUSH_OR(stack, depth, capacity, child, {
        free(child.x.v);
        goto fail;
      });
    } else {
      PGPlayer opponent = (PGPlayer)(1 - f->player);
      List target = {.v = w->queue};
      for (size_t i = 0; i < f->x.n; i++) {
        size_t v = f->x.v[i];
        if (w->marks[v].winner == opponent)
          target.v[target.n++] = v;
      }
      if (!target.n) {
        free(f->x.v);
        depth--;
        continue;
      }
      List b = attract(w, f->x, target, opponent);
      for (size_t i = 0; i < b.n; i++)
        w->marks[b.v[i]].winner = opponent;
      /* The second recursive call is a tail call. */
      filter(w, f->x, &f->x);
      f->returning = false;
    }
  }
  free(stack);
  return true;
fail:
  while (depth)
    free(stack[--depth].x.v);
  free(stack);
  return false;
}

typedef struct Entry {
  struct Entry *next;
  uint64_t hash, d;
  size_t k, key_count, value_count;
  bool complement;
  unsigned char const *value;
  unsigned char data[];
} Entry;

typedef struct {
  Entry **buckets;
  size_t count, capacity;
} Cache;

/* Unsigned base-128 deltas, starting from vertex zero for each list. */
static size_t encoded_size(List x) {
  size_t bytes = x.n, prev = 0;
  for (size_t i = 0; i < x.n; i++) {
    for (size_t gap = x.v[i] - prev; gap >= 128; gap >>= 7)
      bytes++;
    prev = x.v[i];
  }
  return bytes;
}

static unsigned char *encode(unsigned char *dst, List x) {
  size_t prev = 0;
  for (size_t i = 0; i < x.n; i++) {
    size_t gap = x.v[i] - prev;
    while (gap >= 128) {
      *dst++ = (unsigned char)(gap | 128);
      gap >>= 7;
    }
    *dst++ = (unsigned char)gap;
    prev = x.v[i];
  }
  return dst;
}

static size_t read_delta(unsigned char const **src) {
  size_t gap = 0;
  for (unsigned shift = 0;; shift += 7) {
    unsigned char byte = *(*src)++;
    gap |= (size_t)(byte & 127) << shift;
    if (byte < 128)
      return gap;
  }
}

static bool matches(Entry const *e, List x) {
  if (e->key_count != x.n)
    return false;
  unsigned char const *src = e->data;
  size_t v = 0;
  for (size_t i = 0; i < x.n; i++) {
    v += read_delta(&src);
    if (v != x.v[i])
      return false;
  }
  return true;
}

static bool recall(Entry const *e, List x, size_t *scratch, List *out) {
  List value = {scratch, e->value_count};
  if (!e->complement && !allocate(&value, e->value_count))
    return false;
  unsigned char const *src = e->value;
  size_t v = 0;
  for (size_t i = 0; i < value.n; i++) {
    v += read_delta(&src);
    value.v[i] = v;
  }
  if (e->complement)
    return difference(out, x, value);
  *out = value;
  return true;
}

static uint64_t hash_key(List x, uint64_t d, size_t k) {
  uint64_t h = d ^ ((uint64_t)k << 32);
  for (size_t i = 0; i < x.n; i++) {
    h ^= x.v[i];
    h ^= h >> 33;
    h *= UINT64_C(0xff51afd7ed558ccd);
    h ^= h >> 33;
    h *= UINT64_C(0xc4ceb9fe1a85ec53);
    h ^= h >> 33;
  }
  return h;
}

static Entry const *lookup(Cache const *cache, uint64_t hash, List x,
                           uint64_t d, size_t k) {
  if (cache->capacity)
    for (Entry *e = cache->buckets[hash % cache->capacity]; e; e = e->next)
      if (e->hash == hash && e->d == d && e->k == k && matches(e, x))
        return e;
  return nullptr;
}

static bool remember(Cache *cache, uint64_t hash, List x, uint64_t d, size_t k,
                     List y) {
  if (cache->count == cache->capacity) {
    if (cache->capacity > SIZE_MAX / 2 / sizeof(Entry *))
      return false;
    size_t capacity = cache->capacity ? 2 * cache->capacity : 16;
    Entry **buckets = (Entry **)calloc(capacity, sizeof(Entry *));
    if (!buckets)
      return false;
    for (size_t i = 0; i < cache->capacity; i++) {
      Entry *e = cache->buckets[i];
      while (e) {
        Entry *next = e->next;
        size_t slot = e->hash % capacity;
        e->next = buckets[slot];
        buckets[slot] = e;
        e = next;
      }
    }
    free((void *)cache->buckets);
    cache->buckets = buckets;
    cache->capacity = capacity;
  }
  size_t slot = hash % cache->capacity;
  bool complement = y.n > x.n / 2;
  List value = y;
  if (complement && !difference(&value, x, y))
    return false;
  Entry *e = malloc(sizeof(*e) + encoded_size(x) + encoded_size(value));
  if (!e) {
    if (complement)
      free(value.v);
    return false;
  }
  *e = (Entry){.next = cache->buckets[slot],
               .hash = hash,
               .d = d,
               .k = k,
               .key_count = x.n,
               .value_count = value.n,
               .complement = complement};
  unsigned char *dst = encode(e->data, x);
  e->value = dst;
  encode(dst, value);
  if (complement)
    free(value.v);
  cache->buckets[slot] = e;
  cache->count++;
  return true;
}

static void clear_cache(Cache *cache) {
  for (size_t i = 0; i < cache->capacity; i++) {
    Entry *e = cache->buckets[i];
    while (e) {
      Entry *next = e->next;
      free(e);
      e = next;
    }
  }
  free((void *)cache->buckets);
}

typedef enum { ENTER, PEEL, NEXT, TAKE, DONE } State;

typedef struct {
  State state;
  uint64_t d, hash;
  size_t k, child_k;
  bool used_k;
  List x; /* Borrowed from the caller. */
  List y, g, t;
  ADNode *node;
} Frame;

static ADNode *append_child(ADNode *parent, List piece, List a) {
  size_t n = parent->top_attractor.bit_count;
  ADChild child = {
      .subtree = ad_node_create(parent->player, parent->priority_bound - 2, n)};
  if (!child.subtree || !pg_set_init(&child.trap, n) ||
      !pg_set_init(&child.attractor, n)) {
    goto fail;
  }
  add_vertices(&child.trap, piece);
  add_vertices(&child.attractor, a);
  ADNode *node = child.subtree;
  if (ad_node_append_child(parent, &child))
    return node;
fail:
  ad_node_destroy(child.subtree);
  pg_set_destroy(&child.trap);
  pg_set_destroy(&child.attractor);
  return nullptr;
}

/* largest and decompose use the same peel pass. With a node, replay the
 * successful pass on the winning region and record its children in order. */
static bool largest(Work *w, Cache *cache, PGPlayer p, List x, uint64_t d,
                    size_t k, ADNode *node, List *answer) {
  PGPlayer opponent = (PGPlayer)(1 - p);
  Frame *stack = nullptr;
  size_t depth = 0, capacity = 0;
  List piece = {0};
  Frame root = {.x = x, .d = d, .k = k, .node = node};
  PUSH_OR(stack, depth, capacity, root, return false);
  while (depth) {
    Frame *f = &stack[depth - 1];
    switch (f->state) {
    case ENTER:
      /* Each root budget runs once. Only children look up entries during
       * replay, and every child has a strictly smaller d. */
      if (depth > 1) {
        f->hash = hash_key(f->x, f->d, f->k);
        Entry const *e = lookup(cache, f->hash, f->x, f->d, f->k);
        if (e) {
          if (!recall(e, f->x, w->queue, &piece))
            goto fail;
          depth--;
          break;
        }
      }
      if (!copy(&f->y, f->x))
        goto fail;
      f->state = PEEL;
      break;
    case PEEL: {
      List a = attract(w, f->y, high(w, f->y, f->d), p);
      if (f->node)
        add_vertices(&f->node->top_attractor, a);
      if (!remainder_of(w, f->y, a, &f->g))
        goto fail;
      f->used_k = false;
      f->state = NEXT;
      break;
    }
    case NEXT: {
      if (!f->g.n) {
        f->state = DONE;
        break;
      }
      f->child_k = f->k - 1;
      f->state = TAKE;
      if (f->d < 2)
        break;
      List target = high(w, f->g, f->d - 1);
      if (!target.n) {
        f->t = f->g;
      } else {
        List a = attract(w, f->g, target, opponent);
        if (!remainder_of(w, f->g, a, &f->t))
          goto fail;
      }
      if (f->t.n && f->child_k) {
        Frame child = {.x = f->t, .d = f->d - 2, .k = f->child_k};
        PUSH_OR(stack, depth, capacity, child, goto fail);
      }
      break;
    }
    case TAKE: {
      if (!piece.n && f->t.n && !f->used_k) {
        f->used_k = true;
        f->child_k = f->k;
        Frame child = {.x = f->t, .d = f->d - 2, .k = f->child_k};
        PUSH_OR(stack, depth, capacity, child, goto fail);
        break;
      }
      if (f->t.v != f->g.v)
        free(f->t.v);
      f->t = (List){0};
      if (!piece.n) {
        if (f->node)
          goto fail;
        /* Failed peel: remove the opponent attractor and retry on Y. */
        attract(w, f->y, f->g, opponent);
        filter(w, f->y, &f->y);
        free(f->g.v);
        f->g = (List){0};
        f->state = f->y.n ? PEEL : DONE;
        break;
      }
      List a = attract(w, f->g, piece, p);
      filter(w, f->g, &f->g);
      f->state = NEXT;
      if (f->node) {
        ADNode *sub = append_child(f->node, piece, a);
        if (!sub)
          goto fail;
        Frame child = {.state = PEEL,
                       .y = piece,
                       .d = f->d - 2,
                       .k = f->child_k,
                       .node = sub};
        PUSH_OR(stack, depth, capacity, child, goto fail);
      } else {
        free(piece.v);
      }
      piece = (List){0};
      break;
    }
    case DONE:
      if (f->node) {
        free(f->y.v);
      } else {
        if (depth > 1 && !remember(cache, f->hash, f->x, f->d, f->k, f->y))
          goto fail;
        if (f->y.n)
          piece = f->y;
        else
          free(f->y.v);
      }
      free(f->g.v);
      depth--;
      break;
    }
  }
  free(stack);
  *answer = piece;
  return true;
fail:
  free(piece.v);
  while (depth) {
    Frame *f = &stack[--depth];
    if (f->t.v != f->g.v)
      free(f->t.v);
    free(f->g.v);
    free(f->y.v);
  }
  free(stack);
  return false;
}

static bool minimize(Work *w, Cache *cache, PGPlayer p, List full, List region,
                     uint64_t d, ADResult *result, size_t *number) {
  if (!region.n)
    return true;
  if (d % 2 != p)
    d++;
  /* Index k requires at least 2^(k-1) leaves. */
  for (size_t leaves = region.n, k = 1; leaves; leaves >>= 1, k++) {
    List y = {0};
    if (!largest(w, cache, p, full, d, k, nullptr, &y))
      return false;
    bool found = equal(y, region);
    free(y.v);
    if (found) {
      *number = k;
      if (!result)
        return true;
      ADNode *root = ad_node_create(p, d, w->game->vertex_count);
      result->decomposition[p] = root;
      return root && largest(w, cache, p, region, d, k, root, &y) &&
             root->strahler == k;
    }
  }
  return false;
}

bool ad_exact_solve(PGGame const *game, PGSet const *domain, ADResult *result,
                    ADExactNumbers *numbers) {
  if (result)
    *result = (ADResult){0};
  if ((!result && !numbers) || !pg_subgame_is_total(game, domain))
    return false;
  size_t n = game->vertex_count;
  Work w = {.game = game};
  List full = {0}, region = {0};
  ADExactNumbers counts = {0};
  bool ok = false;
  if (n > SIZE_MAX / sizeof(*w.marks) || !allocate(&full, n))
    goto done;
  full.n = 0;
  for (size_t v = 0; v < n; v++)
    if (pg_set_contains(domain, v))
      full.v[full.n++] = v;
  uint64_t d = maximum(game, full);
  if (d == UINT64_MAX)
    goto done;
  if (result && (!pg_set_init(&result->region[0], n) ||
                 !pg_set_init(&result->region[1], n) ||
                 !pg_set_init(&result->unresolved, n)))
    goto done;
  if (full.n) {
    w.marks = calloc(n, sizeof(*w.marks));
    w.queue = malloc(full.n * sizeof(*w.queue));
    if (!w.marks || !w.queue || !allocate(&region, full.n) ||
        !zielonka(&w, full))
      goto done;
    for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
      region.n = 0;
      for (size_t i = 0; i < full.n; i++) {
        size_t v = full.v[i];
        if (w.marks[v].winner == p)
          region.v[region.n++] = v;
      }
      counts.won[p] = region.n;
      if (result)
        add_vertices(&result->region[p], region);
      Cache cache = {0};
      bool solved =
          minimize(&w, &cache, p, full, region, d, result, &counts.strahler[p]);
      clear_cache(&cache);
      if (!solved)
        goto done;
    }
  }
  if (numbers)
    *numbers = counts;
  ok = true;
done:
  free(w.marks);
  free(w.queue);
  free(full.v);
  free(region.v);
  if (!ok)
    ad_result_destroy(result);
  return ok;
}
