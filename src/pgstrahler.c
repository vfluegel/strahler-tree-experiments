#include <errno.h>
#include <stdlib.h>
#include <string.h>

#include "ad_exact.h"
#include "cli_version.h"
#include "pg_preprocess.h"

static bool solve(char const *path) {
  FILE *in = strcmp(path, "-") == 0 ? stdin : fopen(path, "rb");
  if (!in) {
    fprintf(stderr, "%s: %s\n", path, strerror(errno));
    return false;
  }
  PGGame game = {0};
  PGParseError error = {0};
  bool ok = pg_game_read(in, &game, &error);
  if (!ok)
    fprintf(stderr, "%s:%zu:%zu: %s\n", path, error.line, error.column,
            error.message);
  if (in != stdin && fclose(in) != 0) {
    fprintf(stderr, "%s: %s\n", path, strerror(errno));
    ok = false;
  }
  PGPreprocessResult pre = {0};
  ADExactNumbers numbers;
  if (ok && (!pg_preprocess(&game, &(PGPreprocessOptions){0}, &pre) ||
             !ad_exact_solve(&game, &pre.active, nullptr, &numbers))) {
    fprintf(stderr, "%s: exact solver failed\n", path);
    ok = false;
  }
  if (ok) {
    size_t even = numbers.strahler[0], odd = numbers.strahler[1];
    ok = printf("n=%zu |W0|=%zu |W1|=%zu P0=%zu P1=%zu game=%zu\n",
                game.vertex_count, numbers.won[0], numbers.won[1], even, odd,
                even > odd ? even : odd) >= 0 &&
         fflush(stdout) == 0;
    if (!ok)
      fputs("Failed to write output\n", stderr);
  }
  pg_preprocess_destroy(&pre);
  pg_game_destroy(&game);
  return ok;
}

int main(int argc, char *argv[argc + 1]) {
  static struct option const options[] = {
      {"help", no_argument, nullptr, 'h'},
      {"version", no_argument, nullptr, 'v'},
      {nullptr, 0, nullptr, 0},
  };
  switch (cli_getopt(argc, argv, options)) {
  case 'h':
    cli_usage(stdout, argv[0], " [FILE...]");
    puts("Print the vertex count, winner counts and exact Strahler numbers\n"
         "for Even, Odd and the game. Read stdin with no FILE or with -.");
    return EXIT_SUCCESS;
  case 'v':
    return cli_print_version(argv[0]);
  case -1:
    break;
  default:
    return cli_error(argv[0], "Unknown option or invalid argument");
  }
  if (optind == argc)
    return solve("-") ? EXIT_SUCCESS : EXIT_FAILURE;
  int status = EXIT_SUCCESS;
  for (int i = optind; i < argc; i++)
    if (!solve(argv[i]))
      status = EXIT_FAILURE;
  return status;
}
