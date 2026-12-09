#ifndef PARAMETER_PAIR_H
#define PARAMETER_PAIR_H 1

#include <stdbool.h>
#include <stddef.h>

/* bits is used only by succinct PM. */
typedef struct {
  size_t k;
  size_t t;
  size_t bits;
} ParameterPair;

static inline bool parameter_lex_advance(ParameterPair *pair, size_t k_max,
                                         size_t t_max, bool skip_chain) {
  if (skip_chain && pair->k == 1) {
    if (k_max < 2 || t_max < 1) {
      return false;
    }
    pair->k = 2;
    pair->t = 1;
  } else if (pair->t < t_max) {
    pair->t++;
  } else if (pair->k < k_max) {
    pair->k++;
    pair->t = 0;
  } else {
    return false;
  }
  return true;
}

#endif
