#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "lift_simd.h"
#include "pm_internal.h"
#include "strpm_simd.h"

static STRPMKernel const *kernel;
static unsigned rng;
static size_t successors, comparisons, truncations;
static unsigned random_value(void) {
  rng = rng * 1664525U + 1013904223U;
  return rng;
}
static void equal(PMMeasure const *native, STRPMVector const *packed) {
  unsigned char bits[16] = {0};
  int levels[16] = {0};
  PMMeasure restored = {.bits = bits, .levels = levels};
  strpm_simd_unpack(packed, &restored);
  assert(native->top == restored.top);
  if (!native->top) {
    assert(native->length == restored.length);
    assert(memcmp(native->bits, bits, (size_t)native->length) == 0);
    assert(memcmp(native->levels, levels,
                  (size_t)native->length * sizeof(int)) == 0);
  }
}
/* For consecutive ranks x and y, the two strict candidates are y and
 * successor(y). Check both reductions, an inactive edge and an odd tail. */
static void check_lift(STRPMVector const x, STRPMVector const y,
                       PMMeasure const *native, int cutoff, int depth, int k,
                       int t) {
  unsigned char bits[16];
  int levels[16];
  memcpy(bits, native->bits, sizeof(bits));
  memcpy(levels, native->levels, sizeof(levels));
  PMMeasure next = *native;
  next.bits = bits;
  next.levels = levels;
  strpm_successor(&next, cutoff, depth, k, t);

  PGVertex vertex = {.priority = 2U * (unsigned)(depth - cutoff) - 1};
  size_t offsets[] = {0, 4};
  size_t edges[] = {1, 2, 3, 4};
  PGGame const game = {
      .vertices = &vertex, .succ_offsets = offsets, .successors = edges};
  uint64_t word = 0x17; /* Vertex 3 is inactive. */
  PGSet const active = {.bit_count = 5, .word_count = 1, .words = &word};
  for (int maximum = 0; maximum < 2; maximum++) {
    vertex.owner = maximum ? PG_ODD : PG_EVEN;
    STRPMVector ranks[] = {x, x, y, y, x};
    PMResult result = {.depth = depth,
                       .parameters = {.k = (size_t)k, .t = (size_t)t}};
    assert(kernel->lift(&game, &active, &result, ranks, 0, SIZE_MAX));
    assert(result.attempts == 1 && result.lifts == 1);
    equal(maximum ? &next : native, ranks);

    if (k <= 2 || native->top || pm_compare(&next, native, cutoff) <= 0) {
      continue;
    }
    /* Only the odd tail can win: [x, x, y] for max, [y, y, x] for min. */
    ranks[0] = x;
    ranks[1] = ranks[2] = maximum ? x : y;
    ranks[4] = maximum ? y : x;
    assert(kernel->lift(&game, &active, &result, ranks, 0, SIZE_MAX));
    equal(maximum ? &next : native, ranks);
    if (maximum) {
      ranks[0] = x;
      assert(kernel->lift(&game, &active, &result, ranks, 0, 1));
      equal(native, ranks);
    }

    if (k < 9) {
      /* Tag the unused last lane to distinguish equal candidates. */
      ranks[0] = ranks[1] = ranks[2] = ranks[4] = x;
      ranks[1].levels[7] = 11;
      ranks[2].levels[7] = 12;
      ranks[4].levels[7] = 14;
      assert(kernel->lift(&game, &active, &result, ranks, 0, SIZE_MAX));
      assert(ranks[0].levels[7] == 11);
    }
  }
}
static void check_successors(void) {
  for (int k = 2; k <= 9; k++) {
    for (int t = 0; t <= 7; t++) {
      int const depth = k + 4;
      assert(strpm_simd_eligible(depth, (size_t)k, (size_t)t));
      for (int cutoff = -1; cutoff < depth; cutoff++) {
        unsigned char bits[16] = {0};
        int levels[16] = {0};
        PMMeasure native = {
            .length = k - 1 + t, .bits = bits, .levels = levels};
        for (int i = t + 1; i < native.length; i++) {
          levels[i] = i - t;
        }
        STRPMVector packed;
        assert(strpm_simd_pack(&native, &packed));
        equal(&native, &packed);
        for (unsigned step = 0; step < 1200 && !native.top; step++) {
          unsigned char old_bits[16];
          int old_levels[16];
          memcpy(old_bits, bits, sizeof(bits));
          memcpy(old_levels, levels, sizeof(levels));
          PMMeasure old = native;
          old.bits = old_bits;
          old.levels = old_levels;
          STRPMVector const previous = packed;
          if (step % 50 == 0) {
            int const p = (int)(random_value() % (unsigned)(depth + 1)) - 1;
            PMMeasure canonical = native;
            canonical.bits = old_bits;
            canonical.levels = old_levels;
            STRPMVector completion = previous;
            strpm_truncate(&canonical, p, k, t);
            kernel->truncate(&completion, p, k, t);
            equal(&canonical, &completion);
            assert(pm_compare(&canonical, &native, p) == 0);
            assert(pm_compare(&canonical, &native, depth) <= 0);
            truncations++;
            memcpy(old_bits, bits, sizeof(bits));
            memcpy(old_levels, levels, sizeof(levels));
          }
          strpm_successor(&native, cutoff, depth, k, t);
          kernel->successor(&packed, cutoff, depth, k, t);
          successors++;
          equal(&native, &packed);
          if (step % 11 == 0) {
            check_lift(previous, packed, &native, cutoff, depth, k, t);
          }
          for (int p = -1; p <= depth; p++) {
            assert(kernel->compare(&packed, &previous, p) ==
                   pm_compare(&native, &old, p));
            comparisons++;
          }
          if (step % 3 == 0) {
            int const p = (int)(random_value() % (unsigned)depth);
            strpm_successor(&native, p, depth, k, t);
            kernel->successor(&packed, p, depth, k, t);
            successors++;
            equal(&native, &packed);
          }
        }
      }
    }
  }
}
static void check_max_depth(void) {
  int const depth = 32766;
  assert(strpm_simd_eligible(depth, 3, 1));
  unsigned char bits[] = {0, 1};
  int level = depth - 1;
  PMMeasure const a = {.length = 1, .bits = bits, .levels = &level};
  PMMeasure const b = {.length = 1, .bits = bits + 1, .levels = &level};
  STRPMVector x, y;
  assert(strpm_simd_pack(&a, &x));
  assert(strpm_simd_pack(&b, &y));
  x.levels[1] = 1;
  y.levels[1] = 2;
  STRPMVector stale = x;
  stale.levels[1] = 3;
  for (int p = level - 1; p <= depth; p++) {
    assert(kernel->compare(&x, &stale, p) == 0);
    assert(kernel->compare(&x, &y, p) == pm_compare(&a, &b, p));
    assert(kernel->compare(&y, &x, p) == pm_compare(&b, &a, p));
  }
}

static void check_strings(void) {
  /* Independent scalar bitstring ordering, including unequal string lengths
   * and strings on either side of the priority cutoff. */
  for (unsigned na = 0; na <= 8; na++) {
    for (unsigned nb = 0; nb <= 8; nb++) {
      unsigned const A = (1U << na) - 1, B = (1U << nb) - 1;
      for (unsigned a = 0; a <= A; a++) {
        for (unsigned b = 0; b <= B; b++) {
          unsigned char abits[8], bbits[8];
          int alevels[8] = {0}, blevels[8] = {0};
          for (unsigned i = 0; i < 8; i++) {
            abits[i] = (unsigned char)((a >> i) & 1);
            bbits[i] = (unsigned char)((b >> i) & 1);
          }
          PMMeasure const x = {
              .length = (int)na, .bits = abits, .levels = alevels};
          PMMeasure const y = {
              .length = (int)nb, .bits = bbits, .levels = blevels};
          STRPMVector left, right;
          assert(strpm_simd_pack(&x, &left));
          assert(strpm_simd_pack(&y, &right));
          assert(kernel->compare(&left, &right, 0) == pm_compare(&x, &y, 0));
          assert(kernel->compare(&left, &right, -1) == 0);
          comparisons++;
        }
      }
    }
  }
}

static void check_single_string_successors(void) {
  int const depth = 4;
  for (int t = 0; t <= 7; t++) {
    for (int length = 1; length <= t + 1; length++) {
      for (unsigned value = 0; value < (1U << length); value++) {
        for (int level = 0; level < depth; level++) {
          for (int cutoff = -1; cutoff < depth; cutoff++) {
            unsigned char bits[8] = {0};
            int levels[8] = {0};
            for (int i = 0; i < length; i++) {
              bits[i] = (unsigned char)((value >> i) & 1);
              levels[i] = level;
            }
            PMMeasure native = {
                .length = length, .bits = bits, .levels = levels};
            STRPMVector packed;
            assert(strpm_simd_pack(&native, &packed));
            strpm_successor(&native, cutoff, depth, 2, t);
            kernel->successor(&packed, cutoff, depth, 2, t);
            equal(&native, &packed);
            successors++;
          }
        }
      }
    }
  }
}

static void check_kernel(STRPMKernel const *selected, char const *name) {
  kernel = selected;
  rng = 7019;
  successors = comparisons = truncations = 0;
  check_max_depth();
  check_strings();
  check_single_string_successors();
  check_successors();
  printf("Strahler PM %s: %zu successors, %zu truncations, %zu comparisons\n",
         name, successors, truncations, comparisons);
}

int main(void) {
  assert(!strpm_simd_eligible(10, 10, 3));
  assert(!strpm_simd_eligible(10, 3, 8));
  assert(!strpm_simd_eligible(UINT16_MAX, 3, 1));
  if (!strpm_simd_available()) {
    puts("SKIP: Strahler PM SIMD requires SSE2 or NEON");
    return 77;
  }
  STRPMKernel const *baseline = strpm_simd_kernel(true);
  STRPMKernel const *selected = strpm_simd_kernel(false);
  check_kernel(baseline, lift_isa() == LIFT_NEON ? "NEON" : "SSE2");
  if (lift_isa() == LIFT_AVX2) {
    assert(selected != baseline);
    check_kernel(selected, "AVX2");
  } else {
    assert(selected == baseline);
    puts("SKIP: Strahler PM AVX2 unavailable");
  }
}
