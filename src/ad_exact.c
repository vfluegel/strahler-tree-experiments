/* Exact Strahler number. Algorithm and original program by Marcin Jurdziński.
 * Our change is to find the winners by covering the game with the two
 * searches, without a preliminary Zielonka solve. */
#include <stdlib.h>
#include <string.h>

#include "ad_exact.h"
#include "pg_attractor.h"
#include "utils.h"

typedef struct {
  uint32_t *v;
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
  uint32_t generation, pending;
} Mark;

typedef struct {
  PGGame const *game;
  Mark *marks;
  uint32_t generation;
  uint32_t *queue;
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
  if (!target.n)
    return (List){w->queue, 0};
  PGGame const *game = w->game;
  if (++w->generation == 0) {
    for (size_t i = 0; i < game->vertex_count; i++)
      w->marks[i].generation = 0;
    w->generation++;
  }
  for (size_t i = 0; i < x.n; i++) {
    Mark *m = &w->marks[x.v[i]];
    m->generation = w->generation;
    m->pending = UINT32_MAX;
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
        if (m->pending == UINT32_MAX) {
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
  if (!a.n) /* Empty targets leave the marks untouched. */
    return copy(out, x);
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

typedef struct Entry {
  struct Entry *next;
  uint64_t hash, d;
  uint32_t key_count, value_count, key_bytes;
  uint8_t k; /* At most 32 budgets for a uint32_t vertex count. */
  bool complement;
  unsigned char data[];
} Entry;

typedef struct {
  Entry **buckets;
  size_t count, capacity;
} Cache;

static unsigned char *write_delta(unsigned char *dst, size_t gap) {
  while (gap >= 128) {
    *dst++ = (unsigned char)(gap | 128);
    gap >>= 7;
  }
  *dst++ = (unsigned char)gap;
  return dst;
}

static size_t run_end(List x, size_t i) {
  size_t end = i + 1;
  while (end < x.n && x.v[end] == x.v[end - 1] + 1)
    end++;
  return end;
}

/* Sorted, distinct IDs. Each run stores the gap after the previous run
 * with a low bit indicating a length field for non-singletons. */
static unsigned char *encode(unsigned char *dst, List x) {
  size_t prev = 0;
  for (size_t i = 0; i < x.n;) {
    size_t end = run_end(x, i);
    size_t length = end - i;
    dst = write_delta(dst, 2 * (x.v[i] - prev) + (length > 1));
    if (length > 1)
      dst = write_delta(dst, length);
    prev = x.v[end - 1] + 1;
    i = end;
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

static size_t read_run(unsigned char const **src, size_t *v) {
  size_t gap = read_delta(src);
  *v += gap >> 1;
  return gap & 1 ? read_delta(src) : 1;
}

static bool matches(Entry const *e, List x) {
  if (e->key_count != x.n)
    return false;
  unsigned char const *src = e->data;
  size_t v = 0;
  for (size_t i = 0; i < x.n;) {
    size_t length = read_run(&src, &v);
    /* Strict ordering fixes every interior ID given both endpoints. */
    if (x.v[i] != v || x.v[i + length - 1] != v + length - 1)
      return false;
    i += length;
    v += length;
  }
  return true;
}

static bool recall(Entry const *e, List x, uint32_t *scratch, List *out) {
  List value = {scratch, e->value_count};
  if (!e->complement && !allocate(&value, e->value_count))
    return false;
  unsigned char const *src = e->data + e->key_bytes;
  size_t v = 0;
  for (size_t i = 0; i < value.n;) {
    size_t length = read_run(&src, &v);
    for (size_t j = 0; j < length; j++)
      value.v[i++] = v++;
  }
  if (e->complement)
    return difference(out, x, value);
  *out = value;
  return true;
}

static uint64_t hash_key(List x, uint64_t d, size_t k) {
  uint64_t h = d ^ ((uint64_t)k << 32);
  for (size_t i = 0; i < x.n;) {
    uint64_t first = x.v[i];
    i = run_end(x, i);
    h ^= (first << 32) | x.v[i - 1];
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
                     List y, uint32_t *scratch) {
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
  /* A gap g costs at most g+1 bytes, the optional length r at most r-1.
   * Each list fits in n bytes, so key_bytes fits and both fit in the queue. */
  unsigned char *data = (unsigned char *)scratch;
  unsigned char *mid = encode(data, x);
  size_t bytes = encode(mid, value) - data;
  if (complement)
    free(value.v);
  Entry *e = malloc(sizeof(*e) + bytes);
  if (!e)
    return false;
  *e = (Entry){.next = cache->buckets[slot],
               .hash = hash,
               .d = d,
               .k = k,
               .key_count = x.n,
               .value_count = value.n,
               .key_bytes = mid - data,
               .complement = complement};
  memcpy(e->data, data, bytes);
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

/* Without a node, find the largest eligible trap within budget k. With a
 * node, replay the successful pass on the winning region to build the tree. */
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
      /* Budget search and certificate replay both bypass the cache at the
       * root. Only child searches use it. */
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
      f->y = f->x; /* Borrow until the first failed peel. */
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
        List a = attract(w, f->y, f->g, opponent);
        if (f->y.v == f->x.v) {
          if (!remainder_of(w, f->x, a, &f->y))
            goto fail;
        } else {
          filter(w, f->y, &f->y);
        }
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
      if (!f->node && depth > 1 &&
          !remember(cache, f->hash, f->x, f->d, f->k, f->y, w->queue))
        goto fail;
      if (f->node || !f->y.n) {
        if (f->y.v != f->x.v)
          free(f->y.v);
      } else if (f->y.v != f->x.v) {
        piece = f->y;
      } else if (!copy(&piece, f->y)) {
        goto fail;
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
    if (f->y.v != f->x.v)
      free(f->y.v);
  }
  free(stack);
  return false;
}

typedef struct {
  Cache cache;
  List region;
  uint64_t d;
  size_t k;
} Search;

static bool cover(Work *w, List full, Search search[2]) {
  /* Index k requires at least 2^(k-1) disjoint nonempty leaves. */
  for (size_t leaves = full.n, k = 1; leaves; leaves >>= 1, k++) {
    for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
      Search *s = &search[p];
      PGPlayer opponent = (PGPlayer)(1 - p);
      List known = search[opponent].region;
      List x = full;
      if (known.n) {
        /* The remainder traps the opponent and contains all of p's winners. */
        List a = attract(w, full, known, opponent);
        if (!remainder_of(w, full, a, &x))
          return false;
      }
      List y = {0};
      bool ok = largest(w, &s->cache, p, x, s->d, k, nullptr, &y);
      if (known.n)
        free(x.v);
      if (!ok)
        return false;
      /* The sets grow with k. Last growth is first attainment of final size. */
      if (y.n > s->region.n)
        s->k = k;
      free(s->region.v);
      s->region = y;
      /* Each set lies in its own winning region, even between turns. */
      if (search[0].region.n + search[1].region.n == full.n)
        return true;
    }
  }
  return false;
}

bool ad_exact_solve(PGGame const *game, PGSet const *domain, ADResult *result,
                    ADExactNumbers *numbers) {
  if (result)
    *result = (ADResult){0};
  if ((!result && !numbers) || !game || game->vertex_count > UINT32_MAX ||
      !pg_subgame_is_total(game, domain))
    return false;
  size_t n = game->vertex_count;
  /* Parallel edges count separately in pending. */
  if (game->edge_count > UINT32_MAX)
    for (size_t v = 0; v < n; v++)
      if (game->succ_offsets[v + 1] - game->succ_offsets[v] > UINT32_MAX)
        return false;
  Work w = {.game = game};
  List full = {0};
  Search search[2] = {0};
  ADExactNumbers counts = {0};
  bool ok = false;
  if (n > SIZE_MAX / sizeof(*w.marks) || !allocate(&full, n))
    goto done;
  full.n = 0;
  for (size_t v = 0; v < n; v++)
    if (pg_set_contains(domain, v))
      full.v[full.n++] = v;
  /* Base both bounds on the maximum priority of the starting active game,
   * before removing any attractor. */
  uint64_t d = maximum(game, full);
  if (d == UINT64_MAX)
    goto done;
  if (result && (!pg_set_init(&result->region[0], n) ||
                 !pg_set_init(&result->region[1], n) ||
                 !pg_set_init(&result->unresolved, n)))
    goto done;
  if (full.n) {
    w.marks = calloc(n, sizeof(*w.marks));
    w.queue = malloc(n * sizeof(*w.queue));
    for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++)
      search[p].d = d + (d % 2 != p);
    if (!w.marks || !w.queue || !cover(&w, full, search))
      goto done;
    for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
      Search *s = &search[p];
      counts.won[p] = s->region.n;
      counts.strahler[p] = s->k;
      if (!result || !s->region.n)
        continue;
      add_vertices(&result->region[p], s->region);
      ADNode *root = ad_node_create(p, s->d, n);
      result->decomposition[p] = root;
      List unused = {0};
      if (!root ||
          !largest(&w, &s->cache, p, s->region, s->d, s->k, root, &unused) ||
          root->strahler != s->k)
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
  for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
    free(search[p].region.v);
    clear_cache(&search[p].cache);
  }
  if (!ok)
    ad_result_destroy(result);
  return ok;
}
