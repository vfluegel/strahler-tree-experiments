#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "cli_commands.h"

bool cli_game_copy(PGGame const *source, PGGame *destination) {
  PGVertex *vertices =
      malloc((source->vertex_count == 0 ? 1 : source->vertex_count) *
             sizeof(*vertices));
  if (vertices == nullptr) {
    return false;
  }
  memcpy(vertices, source->vertices, source->vertex_count * sizeof(*vertices));
  *destination = *source;
  destination->vertices = vertices;
  return true;
}

[[nodiscard]] static bool same_file(struct stat const *left,
                                    struct stat const *right) {
  return left->st_dev == right->st_dev && left->st_ino == right->st_ino;
}

/* Open before checking identity, and truncate only after protecting inputs and
 * output streams, including aliases through symlinks and /dev/stdout. */
FILE *cli_open_trace(char const *path, char const *game_path,
                     char const *tree_path) {
  int const descriptor = open(path, O_WRONLY | O_CREAT, 0666);
  if (descriptor < 0) {
    return nullptr;
  }
  struct stat destination = {0};
  struct stat source = {0};
  bool safe = fstat(descriptor, &destination) == 0;
  if ((fstat(STDOUT_FILENO, &source) == 0 &&
       same_file(&source, &destination)) ||
      (fstat(STDERR_FILENO, &source) == 0 &&
       same_file(&source, &destination)) ||
      (game_path == nullptr && fstat(STDIN_FILENO, &source) == 0 &&
       same_file(&source, &destination)) ||
      (game_path != nullptr && stat(game_path, &source) == 0 &&
       same_file(&source, &destination)) ||
      (tree_path != nullptr && stat(tree_path, &source) == 0 &&
       same_file(&source, &destination))) {
    errno = EINVAL;
    safe = false;
  }
  if (!safe ||
      (S_ISREG(destination.st_mode) && ftruncate(descriptor, 0) != 0)) {
    int const saved_errno = errno;
    (void)close(descriptor);
    errno = saved_errno;
    return nullptr;
  }
  FILE *stream = fdopen(descriptor, "w");
  if (stream == nullptr) {
    int const saved_errno = errno;
    (void)close(descriptor);
    errno = saved_errno;
  }
  return stream;
}
