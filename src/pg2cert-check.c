/* One paper audit per process. On success replace this process with Oink's
 * standalone verifier, keeping both checks in the same measured leaf. */
#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <openssl/bn.h>
#include <openssl/evp.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <zlib.h>

#include "json_input.h"
#include "json_utils.h"
#include "ordered_tree.h"
#include "utils.h"

typedef JSONValue const Json;
enum { UNKNOWN = 2 };

static void require(bool ok, char const *why) {
  if (!ok) {
    fprintf(stderr, "certificate check failed: %s\n", why);
    exit(2);
  }
}

static void io(bool ok) {
  if (!ok) {
    perror("pg2cert-check");
    exit(1);
  }
}

static void *array(size_t n, size_t width) {
  void *a = calloc(n, width);
  io(a != nullptr);
  return a;
}

static Json *typed(Json *v, JSONKind kind, char const *name) {
  require(v && v->kind == kind, name);
  return v;
}

static char const *string(Json *v, char const *name) {
  return typed(json_member(v, name), J_STRING, name)->string;
}

static bool flag(Json *v, char const *name) {
  return typed(json_member(v, name), J_BOOL, name)->number;
}

/* gzread also accepts the plain exports used in preflight. */
static char *read_file(char const *path, size_t *length) {
  gzFile in = gzopen(path, "rb");
  io(in != nullptr);
  size_t used = 0, cap = 65536;
  char *data = array(cap, 1);
  for (;;) {
    int got = gzread(in, data + used, 65535);
    require(got >= 0, "compressed input");
    if (!got)
      break;
    used += got;
    if (cap - used < 65536) {
      io(cap <= SIZE_MAX / 2);
      cap *= 2;
      char *grown = realloc(data, cap);
      io(grown != nullptr);
      data = grown;
    }
  }
  require(gzclose(in) == Z_OK && !memchr(data, 0, used), "invalid input");
  data[used] = 0;
  if (length)
    *length = used;
  return data;
}

static JSONValue *document(char const *path) {
  char *data = read_file(path, nullptr);
  JSONValue *doc = json_parse_export(data);
  free(data);
  require(doc != nullptr, "malformed JSON");
  return doc;
}

typedef char Digest[65];

static void sha256(void const *bytes, size_t length, Digest hex) {
  unsigned char hash[32];
  io(EVP_Digest(bytes, length, hash, nullptr, EVP_sha256(), nullptr) == 1);
  for (size_t i = 0; i < sizeof(hash); i++)
    sprintf(hex + i * 2, "%02x", hash[i]);
}

static PGGame game;
static bool dense;
static unsigned char *winner;
static size_t *strategy;

static size_t load_game(char const *path, char const *expected, bool knor) {
  size_t length;
  char *data = read_file(path, &length);
  Digest digest;
  sha256(data, length, digest);
  require(!strcmp(digest, expected), "PG digest mismatch");
  FILE *in = fmemopen(data, length, "r");
  io(in != nullptr);
  PGParseError error;
  require(pg_game_read(in, &game, &error), error.message);
  io(fclose(in) == 0);
  free(data);
  size_t n = game.vertex_count, start = knor ? SIZE_MAX : game.start_vertex;
  require(n, "empty game");
  /* The parser retains one declaration per ID in ascending order. */
  dense = game.vertices[n - 1].external_id == n - 1;
  for (size_t v = 0; knor && v < n; v++) {
    PGVertex const *vertex = &game.vertices[v];
    if (vertex->name && !strcmp(vertex->name, "initial")) {
      require(start == SIZE_MAX, "ambiguous initial vertex");
      start = v;
    }
  }
  winner = array(n, sizeof(*winner));
  memset(winner, UNKNOWN, n);
  return start;
}

static size_t vertex_index(uint64_t id) {
  if (dense) {
    require(id < game.vertex_count, "vertex ID out of range");
    return id;
  }
  size_t v = pg_game_find_vertex(&game, id);
  require(v != SIZE_MAX, "unknown vertex ID");
  return v;
}

static char *skip_space(char *text) {
  while (isspace((unsigned char)*text))
    text++;
  return text;
}

static uint64_t solution_number(char **cursor, char const *why) {
  char *start = skip_space(*cursor), *end;
  require(isdigit((unsigned char)*start), why);
  errno = 0;
  unsigned long long value = strtoull(start, &end, 10);
  require(errno == 0 && end != start && value <= UINT64_MAX, why);
  *cursor = skip_space(end);
  return value;
}

static void check_target(size_t v, uintmax_t u, size_t const *source) {
  if (u >= game.vertex_count || source[u] != v + 1) {
    fprintf(stderr, "certificate check failed: strategy target %zu -> %ju %s\n",
            v, u, u >= game.vertex_count ? "out of range" : "not a successor");
    exit(2);
  }
}

/* Oink remaps single moves before checking edges. Check every target here,
 * including comma-separated moves, and preserve them all when renumbering. */
static void solution(char const *path) {
  size_t length, n = game.vertex_count;
  char *data = read_file(path, &length);
  char *state, *line = strtok_r(data, "\n", &state);
  char const prefix[] = "paritysol";
  require(line && !strncmp(line, prefix, strlen(prefix)), "solution header");
  line += strlen(prefix);
  require(isspace((unsigned char)*line) &&
              solution_number(&line, "solution header") == n && *line == ';' &&
              !*skip_space(line + 1),
          "solution header");

  char *translated = nullptr;
  FILE *out = nullptr;
  if (!dense) {
    out = open_memstream(&translated, &length);
    io(out != nullptr);
    io(fprintf(out, "paritysol %zu;\n", n) >= 0);
  }
  size_t count = 0, *source = array(n, sizeof(*source));
  while ((line = strtok_r(nullptr, "\n", &state))) {
    char *move = line;
    size_t v = vertex_index(solution_number(&move, "solution record"));
    uint64_t p = solution_number(&move, "solution record");
    require(p < 2 && winner[v] == UNKNOWN, "solution record");
    if (out)
      io(fprintf(out, "%zu %" PRIu64, v, p) >= 0);
    if (game.vertices[v].owner == p) {
      for (size_t j = game.succ_offsets[v]; j < game.succ_offsets[v + 1]; j++)
        source[game.successors[j]] = v + 1;
      char sep = ' ';
      for (;;) {
        size_t u =
            vertex_index(solution_number(&move, "invalid strategy target"));
        check_target(v, u, source);
        if (out)
          io(fprintf(out, "%c%zu", sep, u) >= 0);
        sep = ',';
        if (*move != ',')
          break;
        move++;
      }
    }
    if (*move == ';')
      move = skip_space(move + 1);
    require(!*move, "unexpected text or strategy target");
    if (out)
      io(fputs(";\n", out) >= 0);
    winner[v] = p;
    count++;
  }
  require(count == n, "incomplete solution");
  free(source);
  if (out) {
    io(fclose(out) == 0);
    free(data);
    data = translated;
  } else {
    /* read_file rejects NUL, so only strtok_r could have put one here. */
    for (size_t i = 0; i < length; i++)
      if (!data[i])
        data[i] = '\n';
  }
  out = fopen("verify.sol", "wb");
  io(out != nullptr);
  bool written = fwrite(data, 1, length, out) == length && !ferror(out);
  io(fclose(out) == 0 && written);
  free(data);
}

static size_t integer(Json *v, char const *why) {
  uint64_t value = typed(v, J_NUMBER, why)->number;
  require(value <= SIZE_MAX, why);
  return value;
}

static size_t number(Json *v, char const *name) {
  return integer(json_member(v, name), name);
}

static Json *items(Json *v, char const *name) {
  return typed(json_member(v, name), J_ARRAY, name)->child;
}

static Json *pair(Json *v, char const *name, unsigned p) {
  Json *first = items(v, name);
  require(first && first->next && !first->next->next, name);
  return p ? first->next : first;
}

static void consume(Json **next, uint64_t expected, char const *why) {
  require(typed(*next, J_NUMBER, why)->number == expected, why);
  *next = (*next)->next;
}

typedef struct {
  size_t k, t, h;
} Host;

typedef struct {
  size_t nodes, height, leaves, strahler, largest;
} Shape;

static void add_child(Shape *s, Shape child) {
  s->nodes += child.nodes;
  s->leaves += child.leaves;
  if (s->height <= child.height)
    s->height = child.height + 1;
  if (child.strahler > s->largest) {
    s->largest = s->strahler = child.strahler;
  } else if (child.strahler == s->largest) {
    s->strahler = s->largest + 1;
  }
}

static Shape finish_shape(Shape s) {
  return s.nodes ? (Shape){s.nodes + 1, s.height, s.leaves, s.strahler, 0}
                 : (Shape){1, 1, 1, 1, 0};
}

/* domain stays sorted for comparisons and hashes. order is certificate DFS
 * order, pos its inverse. Each finite vertex must occur exactly once. */
static size_t *domain, *order, *pos, *pending, *queue;
static bool *active;
static size_t remaining, finite;

static void append_ids(Json *list) {
  size_t previous = 0;
  for (Json *item = list; item; item = item->next) {
    size_t v = vertex_index(typed(item, J_NUMBER, "vertex ID")->number);
    require(active[v] && pos[v] == SIZE_MAX && (item == list || previous < v),
            "duplicate, unordered or out-of-domain ID");
    previous = v;
    pos[v] = finite;
    order[finite++] = v;
  }
}

/* Attract [begin,stop) towards [lo,begin) in [lo,end). Count edges into
 * the target directly, so a large nested AD core is never re-enqueued. */
static size_t attract(PGPlayer p, size_t lo, size_t begin, size_t stop,
                      size_t end) {
  size_t used = 0;
  for (size_t i = begin; i < stop; i++) {
    size_t v = order[i], move = SIZE_MAX, others = 0;
    for (size_t j = game.succ_offsets[v]; j < game.succ_offsets[v + 1]; j++) {
      size_t u = game.successors[j];
      if (pos[u] < lo || pos[u] >= end)
        continue;
      if (pos[u] < begin)
        move = u;
      else
        others++;
    }
    require(move != SIZE_MAX || others, "attractor dead end");
    bool own = game.vertices[v].owner == p;
    pending[v] = own ? move == SIZE_MAX : others;
    if (!pending[v]) {
      queue[used++] = v;
      if (own)
        strategy[v] = move;
    }
  }
  for (size_t i = 0; i < used; i++) {
    size_t u = queue[i];
    for (size_t j = game.pred_offsets[u]; j < game.pred_offsets[u + 1]; j++) {
      size_t v = game.predecessors[j];
      if (pos[v] < begin || pos[v] >= stop || !pending[v])
        continue;
      pending[v]--;
      if (!pending[v]) {
        queue[used++] = v;
        if (game.vertices[v].owner == p)
          strategy[v] = u;
      }
    }
  }
  return used;
}

typedef struct {
  Json *edge;
  char const *previous;
  size_t start, waiting, left, bits;
  Shape shape;
} Prefix;

static void pm_label(Prefix *parent, Prefix *child, Host host, size_t level) {
  char const *label = string(parent->edge, "label");
  size_t len = strlen(label);
  require(strspn(label, "01") == len &&
              (!parent->previous ||
               ordered_tree_compare_bitstrings(parent->previous, label) < 0),
          "PM label order");
  parent->previous = label;
  child->left = parent->left;
  child->bits = parent->bits;
  if (host.k == 1) {
    require(!len || (!level && len == host.t && strspn(label, "0") == len),
            "PM chain");
  } else if (!child->bits) {
    require(!strcmp(label, child->left ? "0" : ""), "PM zero budget");
    if (child->left)
      child->left--;
  } else if (len) {
    require(child->left && len - 1 <= child->bits &&
                (host.h - 1 - level != child->left || label[0] == '0'),
            "PM word");
    child->left--;
    child->bits -= len - 1;
  }
}

static Shape pm_pass(Json *tree, PGPlayer p, Host host) {
  if (tree->kind == J_NULL)
    return (Shape){0};
  size_t depth = host.h - 1, level = 0;
  Prefix *stack = array(host.h, sizeof(*stack));
  stack->left = host.k - 1;
  stack->bits = host.t;
  Shape shape;
  for (;;) {
    Prefix *frame = &stack[level];
    frame->edge = items(tree, "children");
    frame->start = finite;
    frame->waiting = SIZE_MAX;
    if (level < depth) {
      require(number(tree, "priority") == 2 * (depth - level) - 1 - p &&
                  frame->edge,
              "PM prefix");
      /* Empty and zero-padded bottom denote the same chain leaf. */
      if (host.k == 1 || !host.t)
        require(!frame->edge->next, "branching PM chain");
      typed(json_member(tree, "vertices"), J_NULL, "PM internal vertices");
    } else {
      typed(json_member(tree, "priority"), J_NULL, "PM leaf priority");
      Json *vertices = items(tree, "vertices");
      require(!frame->edge && vertices && !frame->left, "PM leaf");
      append_ids(vertices);
      /* Each equal-prefix class is contiguous. A strict move must precede
       * its first vertex. Non-strict moves may also stay in the class, so
       * defer their exclusive upper bound until that prefix closes. */
      for (size_t i = frame->start; i < finite; i++) {
        size_t v = order[i], q = game.vertices[v].priority;
        Prefix *cut = &stack[depth - (q + p) / 2];
        if (q % 2 != p)
          pending[v] = cut->start;
        else {
          pending[v] = cut->waiting;
          cut->waiting = v;
        }
      }
    }
    while (!frame->edge) {
      for (size_t v = frame->waiting; v != SIZE_MAX;) {
        size_t next = pending[v];
        pending[v] = finite;
        v = next;
      }
      shape = finish_shape(frame->shape);
      if (!level)
        break;
      frame = &stack[--level];
      add_child(&frame->shape, shape);
      frame->edge = frame->edge->next;
    }
    if (!frame->edge)
      break;
    frame[1] = (Prefix){0};
    pm_label(frame, frame + 1, host, level);
    tree = typed(json_member(frame->edge, "node"), J_OBJECT, "PM child");
    level++;
  }
  free(stack);
  for (size_t i = 0; i < finite; i++) {
    size_t v = order[i];
    bool good = false;
    for (size_t j = game.succ_offsets[v]; j < game.succ_offsets[v + 1]; j++) {
      size_t u = game.successors[j];
      if (!active[u])
        continue;
      if (pos[u] < pending[v]) {
        good = true;
        if (game.vertices[v].owner == p) {
          strategy[v] = u;
          break;
        }
      } else
        require(game.vertices[v].owner == p, "PM escape");
    }
    require(good, "PM progress");
  }
  return shape;
}

/* In DFS order a node occupies H, T, each child's whole block, then S.
 * Its core stops before S. Its ambient subgame (except at the root) runs
 * from the start of this block to the end of the parent's core. */
typedef struct {
  size_t parent, next, bound;
  size_t start, high, top, core, end;
  Shape shape;
} Block;

/* A V(k,t) block has 2^(t+1)-1 slots. Slot i (one-based) offers
 * U(k-1,ctz(i)), so skip directly to the next multiple of 2^need.
 * Except at h=k, U has a middle U(k,t) slot and a second V block. */
static bool fits(Block const *nodes, size_t index, size_t k, size_t t,
                 size_t width, unsigned char const *need) {
  Block const *node = nodes + index;
  if (k == 1 || !t)
    return node->shape.leaves == 1;
  size_t slot = 0;
  bool middle = node->bound / 2 + 1 > k;
  size_t limit = (size_t)1 << (t + 1);
  for (size_t i = index + 1; i < node->next; i = nodes[i].next) {
    size_t bits = need[i * width + k - 1];
    if (bits > t && !middle)
      return false;
    size_t next = bits > t ? limit : ((slot >> bits) + 1) << bits;
    if (next >= limit) {
      if (!middle)
        return false;
      middle = false;
      slot = 0;
      if (need[i * width + k] <= t)
        continue;
      if (bits > t)
        return false;
      next = (size_t)1 << bits;
    }
    slot = next;
  }
  return true;
}

/* Store the least sufficient budget per occupied node and k. Larger
 * budgets contain the smaller host, so the first fitting slot is greedy. */
static void embedding(Block const *nodes, size_t count, Host host) {
  size_t width = host.k + 1;
  unsigned char *need = array(count, width);
  for (size_t i = count; i--;) {
    for (size_t k = 1; k <= host.k; k++) {
      size_t t = 0;
      if (k > nodes[i].bound / 2 + 1)
        t = host.t + 1;
      else {
        while (t <= host.t && !fits(nodes, i, k, t, width, need))
          t++;
      }
      need[i * width + k] = (unsigned char)t;
    }
  }
  require(need[host.k] <= host.t, "AD embedding");
  free(need);
}

/* Check all ancestor traps and attractor complements at once. Earlier
 * blocks were already attracted, so p may not move left of lo. Opponent
 * edges past end escape this core or an ancestor. Both owners need a move
 * in [lo,end), the smallest remaining subgame containing this part. */
static void ad_part(PGPlayer p, size_t begin, size_t stop, size_t lo,
                    size_t end, size_t bound, bool high) {
  for (size_t i = begin; i < stop; i++) {
    size_t v = order[i], q = game.vertices[v].priority;
    require(high ? q == bound : q < bound, "AD priority");
    bool own = game.vertices[v].owner == p;
    size_t move = SIZE_MAX;
    for (size_t j = game.succ_offsets[v]; j < game.succ_offsets[v + 1]; j++) {
      size_t u = game.successors[j];
      if (!active[u])
        continue;
      require(own ? pos[u] >= lo : pos[u] < end, "AD escape");
      if (lo <= pos[u] && pos[u] < end)
        move = u;
    }
    require(move != SIZE_MAX, "AD trap");
    if (own && high)
      strategy[v] = move;
  }
  if (!high && begin < stop)
    require(attract(p, lo, begin, stop, end) == stop - begin, "AD attractor");
}

static Shape ad_pass(Json *tree, PGPlayer p, size_t height, Host host) {
  if (tree->kind == J_NULL)
    return (Shape){0};
  Block *nodes = nullptr;
  size_t count = 0, capacity = 0, parent = SIZE_MAX;
  Json *node = tree;
  for (;;) {
    size_t bound = 2 * (height - 1) + p;
    if (parent != SIZE_MAX) {
      require(nodes[parent].bound >= 2, "AD depth");
      bound = nodes[parent].bound - 2;
    }
    require(number(node, "h") == bound, "AD bound");
    Block b = {.parent = parent, .bound = bound, .start = finite};
    append_ids(items(node, "H"));
    b.high = finite;
    append_ids(items(node, "T"));
    b.top = finite;
    PUSH_OR(nodes, count, capacity, b, io(false));
    parent = count - 1;
    Json *child = items(node, "children");
    while (!child) {
      Block *current = nodes + parent;
      current->next = count;
      current->core = finite;
      require(finite > current->start, "empty AD core");
      append_ids(items(node, "S"));
      current->end = finite;
      current->shape = finish_shape(current->shape);
      if (node == tree)
        break;
      parent = current->parent;
      add_child(&nodes[parent].shape, current->shape);
      child = node->next;
      node = node->parent->parent;
    }
    if (!child)
      break;
    node = child;
  }
  require(nodes->core == finite, "AD root side");
  for (size_t i = 0; i < count; i++) {
    Block b = nodes[i];
    ad_part(p, b.start, b.high, b.start, b.core, b.bound, true);
    ad_part(p, b.high, b.top, b.start, b.core, b.bound, false);
    if (i) {
      Block const *outer = nodes + b.parent;
      ad_part(p, b.core, b.end, b.start, outer->core, outer->bound, false);
    }
  }
  if (host.k)
    embedding(nodes, count, host);
  Shape shape = nodes->shape;
  free(nodes);
  return shape;
}

static void write_host(FILE *out, Host host) {
  if (!host.k)
    fputs("null", out);
  else
    fprintf(out, "[%zu,%zu,%zu]", host.k, host.t, host.h);
}

static void write_shape(FILE *out, Shape s) {
  fprintf(out, "{\"nodes\":%zu,\"height\":%zu,\"leaves\":%zu,\"strahler\":%zu}",
          s.nodes, s.height, s.leaves, s.strahler);
}

static void write_leaves(FILE *out, Host host) {
  if (!host.k) {
    fputs("null", out);
    return;
  }
  if (host.k == 1 || !host.t) {
    fputc('1', out);
    return;
  }
  /* PM hosts are implicit. Their exact leaf counts can exceed the uint64
   * table in stree.c. Keep just one height of its U/V recurrence, updating
   * k downwards so U(k-1,t,h-1) is still available. */
  require(host.t < SIZE_MAX / host.k, "host dimensions");
  size_t width = host.t + 1, cells = host.k * width;
  BIGNUM **u = (BIGNUM **)array(cells, sizeof(BIGNUM *));
  BIGNUM *v = BN_new();
  io(v != nullptr);
  for (size_t i = 0; i < cells; i++) {
    u[i] = BN_new();
    io(u[i] && BN_one(u[i]));
  }
  for (size_t h = 2; h <= host.h; h++) {
    for (size_t k = h < host.k ? h : host.k; k >= 2; k--) {
      io(BN_one(v));
      for (size_t t = 1; t <= host.t; t++) {
        size_t at = (k - 1) * width + t;
        io(BN_lshift1(v, v) && BN_add(v, v, u[at - width]));
        if (h == k)
          io(BN_copy(u[at], v) != nullptr);
        else {
          /* U(k,t,h) = U(k,t,h-1) + 2 V(k,t,h). */
          io(BN_add(u[at], u[at], v));
          io(BN_add(u[at], u[at], v));
        }
      }
    }
  }
  char *decimal = BN_bn2dec(u[cells - 1]);
  io(decimal && fputs(decimal, out) >= 0);
  OPENSSL_free(decimal);
  BN_free(v);
  for (size_t i = 0; i < cells; i++)
    BN_free(u[i]);
  free((void *)u);
}

static void optional_string(FILE *out, Json *spec, char const *name) {
  Json *v = json_member(spec, name);
  if (!v || v->kind == J_NULL)
    fputs("null", out);
  else
    json_string(out, typed(v, J_STRING, name)->string);
}

/* The journal hashes canonical JSON arrays of ascending original IDs. */
static void set_hash(FILE *out, size_t limit) {
  char *data;
  size_t length;
  FILE *stream = open_memstream(&data, &length);
  io(stream != nullptr);
  char sep = '[';
  for (size_t i = 0; i < remaining; i++) {
    size_t v = domain[i];
    if (pos[v] < limit) {
      fprintf(stream, "%c%" PRIu64, sep, game.vertices[v].external_id);
      sep = ',';
    }
  }
  if (sep == '[')
    fputc('[', stream);
  io(fputc(']', stream) >= 0 && !ferror(stream) && fclose(stream) == 0);
  Digest hash;
  sha256(data, length, hash);
  free(data);
  fprintf(out, "\"%s\"", hash);
}

static Host fixed;
static Host hosts[2];
static Shape shapes[2];
static size_t rounds;

static void record(FILE *out, Json *spec, size_t round, PGPlayer p,
                   size_t won) {
  Host host = hosts[p];
  if (rounds > 1 || p)
    fputc(',', out);
  fputs("{\"run_id\":", out);
  optional_string(out, spec, "run_id");
  fputs(",\"phase\":", out);
  optional_string(out, spec, "phase");
  fprintf(out,
          ",\"round\":%zu,\"subpass\":%u,\"player\":%u,\"domain\":%zu,"
          "\"original_n\":%zu,\"original_m\":%zu,\"requested\":",
          round, p, p, remaining, game.vertex_count, game.edge_count);
  if (fixed.k)
    fprintf(out, "[%zu,%zu]", fixed.k, fixed.t);
  else
    fputs("null", out);
  fprintf(out, ",\"clipped\":%s,\"domain_sha256\":",
          !fixed.k || !host.k                      ? "null"
          : host.k != fixed.k || host.t != fixed.t ? "true"
                                                   : "false");
  set_hash(out, remaining);
  fputs(",\"finite_sha256\":", out);
  set_hash(out, finite);
  fputs(",\"won_sha256\":", out);
  set_hash(out, won);
  fprintf(out,
          ",\"finite\":%zu,\"attracted\":%zu,\"top\":%zu,\"host\":", finite,
          won - finite, remaining - finite);
  write_host(out, host);
  fputs(",\"leaves\":", out);
  write_leaves(out, host);
  fputs(",\"occupied\":", out);
  write_shape(out, shapes[p]);
  fputc('}', out);
}

static void shrink(void) {
  size_t count = 0;
  for (size_t i = 0; i < remaining; i++) {
    size_t v = domain[i];
    if (winner[v] == UNKNOWN)
      domain[count++] = v;
    else {
      active[v] = false;
      pos[v] = SIZE_MAX;
    }
  }
  remaining = count;
}

static PGPriorityMap check_game(Json *doc) {
  PGPriorityMap map;
  io(pg_priority_map_build(&game, &map) && pg_priority_map_apply(&map, &game));
  Json *meta = json_member(doc, "game");
  Json *next = items(meta, "priorities");
  require(number(meta, "vertices") == game.vertex_count &&
              number(meta, "edges") == game.edge_count &&
              !meta->child->next->next->next,
          "game metadata");
  for (size_t i = 0; i < map.count; i++)
    consume(&next, map.entries[i].original, "priorities");
  require(!next, "priorities");
  return map;
}

static Host pm_host(Json *tree, size_t depth) {
  Json *params = json_member(tree, "parameters");
  Host host = {number(params, "k"), number(params, "t"), depth + 1};
  require(host.k && host.k <= host.h && number(params, "depth") == depth &&
              number(params, "bits") <= 1 && !items(tree, "shaved"),
          "PM host or initial shaving");
  if (fixed.k)
    require(host.k == (fixed.k < host.h ? fixed.k : host.h) &&
                host.t == fixed.t,
            "PM clipping");
  return host;
}

static Host ad_host(Json *doc, Json *step, Json *params, PGPlayer p, size_t h,
                    bool occupied) {
  size_t cap = 0;
  for (size_t n = game.vertex_count; n > 1; n >>= 1)
    cap++;
  size_t max_k = h < cap + 1 ? h : cap + 1;
  Host host = fixed;
  if (!fixed.k && step) {
    if (!params) {
      fprintf(stderr, "missing AD shave host in round %zu\n", rounds);
      exit(3);
    }
    Json *k = typed(params, J_ARRAY, "AD round pair")->child;
    require(k && k->next && !k->next->next, "AD round pair");
    host = (Host){integer(k, "K"), integer(k->next, "t"), h};
    require(host.k, "AD host");
  }
  if (host.k) {
    host.h = h;
    if (host.k > max_k)
      host.k = max_k;
    if (host.t > cap)
      host.t = cap;
  }
  if (!step) {
    Json *actual = pair(doc, "parameters", p);
    if (json_member(actual, "K") && number(actual, "K")) {
      Host last = {number(actual, "K"), number(actual, "t"),
                   number(actual, "H")};
      require(!host.k || (host.k == last.k && host.t == last.t), "AD clipping");
      host = last;
    }
  }
  require((!occupied && !host.k) ||
              (host.k && host.k <= max_k && host.t <= cap && host.h == h),
          "AD host bounds");
  return host;
}

static size_t wins(PGPlayer p, bool shave, Json *attracted, bool pm) {
  size_t end = finite;
  for (size_t i = 0; i < remaining; i++) {
    size_t v = domain[i];
    if (pos[v] == SIZE_MAX) {
      pos[v] = end;
      order[end++] = v;
    }
  }
  size_t won = finite;
  if (shave && finite) {
    size_t count = attract(p, 0, finite, remaining, remaining);
    /* Only the inverse order is used after attraction. */
    for (size_t i = finite; i < remaining; i++) {
      size_t v = order[i];
      pos[v] = pending[v] ? --end : won++;
    }
    require(won == finite + count, "attractor size");
  }
  for (size_t i = 0; i < remaining; i++) {
    size_t v = domain[i];
    if (pos[v] >= won)
      continue;
    require(winner[v] == UNKNOWN, "overlapping regions");
    winner[v] = p;
    if (shave && (!pm || pos[v] >= finite))
      consume(&attracted, game.vertices[v].external_id, "attraction");
  }
  require(!attracted, "unexpected attraction");
  return won;
}

static void check_exact(Json *doc, Json *spec) {
  require(flag(doc, "complete") && !items(doc, "unresolved"),
          "incomplete exact result");
  require(!json_member(doc, "round_pairs") &&
              (!json_member(doc, "budget_exhausted") ||
               !flag(doc, "budget_exhausted")),
          "unexpected exact host search");
  for (unsigned p = 0; p < 2; p++)
    require(!typed(pair(doc, "parameters", p), J_OBJECT, "parameters")->child,
            "unexpected exact host");

  /* Full audit requests include the disabled defaults for other solvers. */
  char const *const bounds[] = {"k", "t", "leaf_cap", "pad_levels"};
  for (size_t i = 0; i < sizeof(bounds) / sizeof(*bounds); i++) {
    Json *bound = json_member(spec, bounds[i]);
    require(!bound || bound->kind == J_NULL, "unexpected exact host bound");
  }
  char const *const flags[] = {"initial_shave", "iter_shave", "repeat_fixed",
                               "prefix_floors", "scc",        "compress"};
  for (size_t i = 0; i < sizeof(flags) / sizeof(*flags); i++)
    require(!json_member(spec, flags[i]) || !flag(spec, flags[i]), flags[i]);
  require(!json_member(spec, "player") ||
              !strcmp(string(spec, "player"), "both"),
          "player");
  require((!json_member(spec, "host_mode") ||
           !strcmp(string(spec, "host_mode"), "none")) &&
              (!json_member(spec, "policy") || !*string(spec, "policy")) &&
              (!json_member(spec, "backend_request") ||
               !*string(spec, "backend_request")),
          "unexpected exact lifting request");
}

static unsigned start_winner(size_t start) {
  return start == SIZE_MAX ? UNKNOWN : winner[start];
}

static void certificates(Json *doc, Json *spec, FILE *passes) {
  bool pm = !strcmp(string(spec, "solver"), "pm");
  require((pm || !strcmp(string(spec, "solver"), "ad")) &&
              !strcmp(string(doc, "schema"),
                      pm ? "strahler-pm/1" : "strahler-decomp/1") &&
              !strcmp(string(doc, "algorithm"), string(spec, "algorithm")),
          "unexpected certificate");
  PGPriorityMap map = check_game(doc);
  bool exact = !pm && !strcmp(string(spec, "algorithm"), "exact");
  if (exact)
    check_exact(doc, spec);
  Json *k = json_member(spec, "k");
  if (k && k->kind != J_NULL)
    fixed = (Host){number(spec, "k"), number(spec, "t"), 0};
  bool shave = !exact && flag(spec, "iter_shave");
  Json *step = items(doc, pm ? "rounds" : "shaves"), *params = nullptr;
  if (pm)
    require(step && (shave || !step->next), "selective PM union");
  else {
    require(shave || !step, "unexpected AD shave");
    for (unsigned p = 0; p < 2; p++)
      require(
          !typed(pair(doc, "initial_won", p), J_ARRAY, "initial wins")->child,
          "initial wins");
    if (json_member(doc, "round_pairs"))
      params = items(doc, "round_pairs");
  }

  size_t n = game.vertex_count;
  strategy = array(n, sizeof(*strategy));
  pos = array(n, sizeof(*pos));
  domain = array(n, sizeof(*domain));
  order = array(n, sizeof(*order));
  pending = array(n, sizeof(*pending));
  queue = array(n, sizeof(*queue));
  active = array(n, sizeof(*active));
  remaining = n;
  for (size_t v = 0; v < n; v++) {
    active[v] = true;
    strategy[v] = SIZE_MAX;
    domain[v] = v;
  }

  bool *certified = pm ? nullptr : array(n, sizeof(*certified));
  size_t round = 0;
  for (;;) {
    rounds++;
    Json *row = pm ? step : step ? json_member(step, "certified") : doc;
    if (pm) {
      size_t next = number(row, "round");
      require(next > round, "PM round order");
      round = next;
    } else {
      if (step)
        require(!items(row, "shaves"), "nested AD shave");
      round = rounds;
    }
    for (PGPlayer p = PG_EVEN; p <= PG_ODD; p++) {
      finite = 0;
      for (size_t i = 0; i < remaining; i++)
        pos[domain[i]] = SIZE_MAX;
      Json *tree = pair(row, "trees", p);
      size_t depth = (game.max_priority + 1 + p) / 2;
      Json *attracted = nullptr;
      if (pm) {
        hosts[p] = pm_host(tree, depth);
        Json *root = json_member(tree, "tree");
        require(root != nullptr, "PM tree");
        shapes[p] = pm_pass(root, p, hosts[p]);
        attracted = items(tree, "attracted");
      } else {
        size_t h = depth + 1 - p;
        if (!exact && strcmp(string(spec, "algorithm"), "zielonka") != 0)
          hosts[p] = ad_host(doc, step, params, p, h, tree->kind != J_NULL);
        shapes[p] = ad_pass(tree, p, h, hosts[p]);
        Json *region =
            typed(pair(row, "regions", p), J_ARRAY, "AD region")->child;
        for (size_t i = 0; i < remaining; i++) {
          size_t v = domain[i];
          if (pos[v] < finite) {
            consume(&region, game.vertices[v].external_id, "AD root");
            certified[v] = true;
          }
        }
        require(!region, "AD region");
        if (step)
          attracted =
              typed(pair(step, "attracted", p), J_ARRAY, "AD shave")->child;
      }
      size_t won = wins(p, pm ? shave : step != nullptr, attracted, pm);
      record(passes, spec, round, p, won);
      if (pm && shave)
        shrink();
    }
    /* An intermediate AD row reports the partition before the two outer
     * attractors. Both trees were certified in the same ambient game. */
    Json *unresolved = items(row, "unresolved");
    size_t left = 0;
    for (size_t i = 0; i < remaining; i++) {
      size_t v = domain[i];
      if (pm ? winner[v] == UNKNOWN : !certified[v]) {
        consume(&unresolved, game.vertices[v].external_id, "unresolved");
        left++;
      }
    }
    require(!unresolved && flag(row, "complete") == !left, "round partition");
    shrink();
    if (!step)
      break;
    step = step->next;
    if (pm && !step)
      break;
    if (params)
      params = params->next;
  }
  io(pg_priority_map_restore(&map, &game));
  pg_priority_map_destroy(&map);
  Json *start = json_member(spec, "native_start");
  if (start && start->kind != J_NULL) {
    uint64_t id = typed(json_member(start, "id"), J_NUMBER, "id")->number;
    require(id == game.start_id, "native start ID");
    unsigned p = start_winner(game.start_vertex);
    require(!strcmp(string(start, "winner"),
                    ((char const *[]){"even", "odd", "unresolved"})[p]),
            "native start winner");
  }
}

/* Give temporary self-loops their priority's winner only in verify.sol. */
static void export_solution(void) {
  size_t n = game.vertex_count;
  FILE *out = fopen("verify.sol", "w");
  io(out != nullptr);
  fprintf(out, "paritysol %zu;\n", n);
  for (size_t v = 0; v < n; v++) {
    PGVertex const *node = &game.vertices[v];
    unsigned p = winner[v] == UNKNOWN ? node->priority % 2 : winner[v];
    fprintf(out, "%zu %u", v, p);
    if (node->owner == p)
      fprintf(out, " %zu", winner[v] == UNKNOWN ? v : strategy[v]);
    fputs(";\n", out);
  }
  io(!ferror(out) && fclose(out) == 0);
}

/* The audit counts repeated edges. Only now deduplicate and isolate unresolved
 * vertices, checking that the certified strategy cannot reach them. */
static void prepare_game(void) {
  size_t n = game.vertex_count, edges = 0;
  size_t *source = array(n, sizeof(*source));
  for (size_t v = 0; v < n; v++) {
    size_t begin = game.succ_offsets[v];
    game.succ_offsets[v] = edges;
    if (winner[v] == UNKNOWN) {
      game.successors[edges++] = v;
      continue;
    }
    bool own = game.vertices[v].owner == winner[v];
    for (size_t j = begin; j < game.succ_offsets[v + 1]; j++) {
      size_t u = game.successors[j];
      require(own || winner[u] != UNKNOWN, "opponent escape");
      if (source[u] != v + 1) {
        source[u] = v + 1;
        game.successors[edges++] = u;
      }
    }
    if (strategy && own) {
      size_t u = strategy[v];
      check_target(v, u, source);
      require(winner[u] != UNKNOWN, "strategy escape");
    }
  }
  free(source);
  game.succ_offsets[n] = game.edge_count = edges;
}

static void export_game(void) {
  /* Only Oink needs dense IDs. The partition has already used the originals. */
  if (!dense)
    for (size_t v = 0; v < game.vertex_count; v++)
      game.vertices[v].external_id = v;
  FILE *out = fopen("verify.pg", "w");
  io(out && pg_game_write_pgsolver(out, &game, false) && fclose(out) == 0);
}

static void export_results(size_t start) {
  size_t n = game.vertex_count, count[3] = {0};
  unsigned char *records = array(n, 9);
  for (size_t v = 0; v < n; v++) {
    uint64_t id = game.vertices[v].external_id;
    for (unsigned j = 0; j < 8; j++)
      records[9 * v + j] = (unsigned char)(id >> (8 * j));
    records[9 * v + 8] = winner[v];
    count[winner[v]]++;
  }
  FILE *out = fopen("partition", "wb");
  io(out && fwrite(records, 9, n, out) == n && fclose(out) == 0);
  Digest hash;
  sha256(records, 9 * n, hash);
  free(records);
  export_game();
  printf("{\"complete\":%s,\"even\":%zu,\"odd\":%zu,\"unresolved\":%zu,"
         "\"winner_sha256\":\"%s\",\"start_winner\":%s,",
         count[2] ? "false" : "true", count[0], count[1], count[2], hash,
         ((char const *[]){"0", "1", "null"})[start_winner(start)]);
}

int main(int argc, char **argv) {
  if (argc != 3) {
    fprintf(stderr, "usage: pg2cert-check AUDIT.json VERIFY\n");
    return 1;
  }
  JSONValue *request = document(argv[1]);
  Json *spec = json_member(request, "exec");
  char const *pg = string(request, "pg"), *output = string(request, "output");
  size_t start =
      load_game(pg, string(spec, "pg_sha256"), flag(request, "knor"));
  FILE *passes = fopen("passes.json", "w");
  io(passes != nullptr);
  fputc('[', passes);
  if (!strcmp(string(spec, "solver"), "oink"))
    solution(output);
  else {
    JSONValue *doc = document(output);
    certificates(doc, spec, passes);
    json_input_destroy(doc);
  }
  prepare_game();
  if (strategy)
    export_solution();
  io(fputc(']', passes) >= 0 && !ferror(passes) && fclose(passes) == 0);
  export_results(start);
  if (rounds) {
    printf("\"rounds\":%zu,\"host\":[", rounds);
    write_host(stdout, hosts[0]);
    fputc(',', stdout);
    write_host(stdout, hosts[1]);
    fputs("],\"occupied\":[", stdout);
    write_shape(stdout, shapes[0]);
    fputc(',', stdout);
    write_shape(stdout, shapes[1]);
    puts("]}");
  } else
    puts("\"rounds\":null,\"host\":[],\"occupied\":[]}");
  io(!ferror(stdout) && fflush(stdout) == 0 &&
     dup2(STDERR_FILENO, STDOUT_FILENO) >= 0);
  execl(argv[2], argv[2], "verify.pg", "verify.sol", (char *)nullptr);
  perror(argv[2]);
  return 127;
}
