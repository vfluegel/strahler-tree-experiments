/* One paper audit per process. On success replace this process with Oink's
 * standalone verifier, keeping both checks in the same measured leaf. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <openssl/evp.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <zlib.h>

#include "json_input.h"
#include "json_utils.h"
#include "ordered_tree.h"
#include "stree.h"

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
      data = realloc(data, cap);
      io(data != nullptr);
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
  for (size_t v = 0; v < n; v++) {
    PGVertex const *vertex = &game.vertices[v];
    require(vertex->external_id == v, "expected dense original IDs");
    if (knor && vertex->name && !strcmp(vertex->name, "initial")) {
      require(start == SIZE_MAX, "ambiguous initial vertex");
      start = v;
    }
  }
  require(start < n, "missing start");
  winner = array(n, sizeof(*winner));
  memset(winner, UNKNOWN, n);
  strategy = array(n, sizeof(*strategy));
  for (size_t v = 0; v < n; v++)
    strategy[v] = SIZE_MAX;
  return start;
}

/* Keep the original solution for verify. Read just the partition and check
 * the banner (which Oink ignores) against the original game. */
static void solution(char const *path) {
  char *data = read_file(path, nullptr);
  FILE *out = fopen("verify.sol", "w");
  io(out && fputs(data, out) >= 0 && fclose(out) == 0);
  char *state, *line = strtok_r(data, "\n", &state);
  size_t n;
  int end = 0;
  require(line && sscanf(line, "paritysol %zu ; %n", &n, &end) == 1 && end &&
              !line[end] && n == game.vertex_count,
          "solution header");
  size_t count = 0;
  while ((line = strtok_r(nullptr, "\n", &state))) {
    size_t v;
    unsigned p;
    require(sscanf(line, "%zu %u", &v, &p) == 2 && v < n && p < 2 &&
                winner[v] == UNKNOWN,
            "solution record");
    winner[v] = p;
    count++;
  }
  require(count == n, "incomplete solution");
  free(data);
}

static void partition(size_t start) {
  size_t n = game.vertex_count, count[3] = {0};
  unsigned char *records = array(n, 9);
  for (size_t v = 0; v < n; v++) {
    for (unsigned j = 0; j < 8; j++)
      records[9 * v + j] = (unsigned char)((uint64_t)v >> (8 * j));
    records[9 * v + 8] = winner[v];
    count[winner[v]]++;
  }
  FILE *out = fopen("partition", "wb");
  io(out && fwrite(records, 9, n, out) == n && fclose(out) == 0);
  Digest hash;
  sha256(records, 9 * n, hash);
  free(records);
  printf("{\"complete\":%s,\"even\":%zu,\"odd\":%zu,\"unresolved\":%zu,"
         "\"winner_sha256\":\"%s\",\"start_winner\":%s,",
         count[2] ? "false" : "true", count[0], count[1], count[2], hash,
         ((char const *[]){"0", "1", "null"})[winner[start]]);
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
  require(!strcmp(string(spec, "solver"), "oink"), "unknown solver");
  solution(output);
  io(fputs("[]", passes) >= 0 && fclose(passes) == 0);
  partition(start);
  puts("\"rounds\":null,\"host\":[],\"occupied\":[]}");
  io(!ferror(stdout) && fflush(stdout) == 0 &&
     dup2(STDERR_FILENO, STDOUT_FILENO) >= 0);
  execl(argv[2], argv[2], pg, "verify.sol", (char *)nullptr);
  perror(argv[2]);
  return 127;
}
