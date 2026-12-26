#ifndef AD_EXACT_H
#define AD_EXACT_H 1

#include "ad_tree.h"

typedef struct {
  size_t won[2];
  size_t strahler[2];
} ADExactNumbers;

/* The game has gap-closed internal priorities. Pass nullptr for result to
 * compute only the numbers, without materializing either certificate. */
[[nodiscard]] bool ad_exact_solve(PGGame const *game, PGSet const *domain,
                                  ADResult *result, ADExactNumbers *numbers);

#endif
