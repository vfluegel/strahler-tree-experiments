/*
 * Copyright 2017-2018 Tom van Dijk, Johannes Kepler University Linz
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
/* Derived from Vanessa Flügel's Oink strpm_simd.cpp/.hpp at
 * 85230b6d06307adbf6db6e474ec5fcf546b09400.
 * Changes: C23 SSE2/NEON kernels, native worklist integration, cutoff handling,
 * and conversion only at the tree/certificate boundary. */

#include "strpm_simd.h"
#include <assert.h>
#include <limits.h>
#include <string.h>

#if STRPM_VECTOR
#if defined(__x86_64__)
#include <immintrin.h>
#else
#include <arm_neon.h>
#endif
#endif

#ifndef STRPM_AVX2
#include "lift_simd.h"

bool strpm_simd_available(void) { return STRPM_VECTOR != 0; }

bool strpm_simd_eligible(int const depth, size_t const k, size_t const t) {
  return strpm_simd_available() && depth > 0 && depth < INT16_MAX && k >= 2 &&
         k <= 9 && t <= 7 && k <= (size_t)depth + 1;
}

bool strpm_simd_pack(PMMeasure const *from, STRPMVector *to) {
  *to = (STRPMVector){0};
  if (from->top) {
    to->count = 1;
    to->levels[0] = UINT16_MAX;
    return true;
  }
  if (from->length < 0 || from->length > 15) {
    return false;
  }
  for (int i = 0; i < from->length;) {
    if (to->count == 8 || from->levels[i] < 0 || from->levels[i] >= INT16_MAX ||
        (i != 0 && from->levels[i] < from->levels[i - 1])) {
      return false;
    }
    unsigned const lane = to->count++;
    to->levels[lane] = (uint16_t)from->levels[i];
    unsigned n = 0;
    do {
      if (n == 8 || from->bits[i] > 1) {
        return false;
      }
      to->bits[lane] |= (uint16_t)((unsigned)from->bits[i++] << n++);
    } while (i < from->length && from->levels[i] == to->levels[lane]);
    to->masks[lane] = (uint16_t)((1U << n) - 1);
  }
  return true;
}

void strpm_simd_unpack(STRPMVector const *from, PMMeasure *to) {
  to->top = from->count != 0 && from->levels[0] == UINT16_MAX;
  if (to->top) {
    return;
  }
  to->length = 0;
  for (unsigned lane = 0; lane < from->count; lane++) {
    for (unsigned mask = from->masks[lane], bit = 0; mask; mask >>= 1, bit++) {
      to->bits[to->length] = (unsigned char)((from->bits[lane] >> bit) & 1);
      to->levels[to->length++] = from->levels[lane];
    }
  }
}

#endif

#if STRPM_VECTOR
typedef uint16_t Vec __attribute__((vector_size(16)));
static Vec const lanes = {0, 1, 2, 3, 4, 5, 6, 7};

typedef struct {
  Vec bits, masks, levels;
  unsigned count;
} Label;

static inline Vec splat(unsigned const n) {
  uint16_t const x = (uint16_t)n;
  return (Vec){x, x, x, x, x, x, x, x};
}
static inline Vec choose(Vec const mask, Vec const yes, Vec const no) {
  return (mask & yes) | (~mask & no);
}
static inline Label load(STRPMVector const *m) {
  Label result = {.count = m->count};
  memcpy(&result.bits, m->bits, 16);
  memcpy(&result.masks, m->masks, 16);
  memcpy(&result.levels, m->levels, 16);
  return result;
}
static inline void save(STRPMVector *m, Label const label) {
  memcpy(m->bits, &label.bits, 16);
  memcpy(m->masks, &label.masks, 16);
  memcpy(m->levels, &label.levels, 16);
  m->count = (uint8_t)label.count;
}
/* Each 128-bit half scans one rank. The scalar carry is independent. */
#ifdef STRPM_AVX2
typedef uint16_t Scan __attribute__((vector_size(32)));
static inline Scan join(Vec const a, Vec const b) {
  return (Scan)_mm256_set_m128i((__m128i)b, (__m128i)a);
}
static inline Vec low(Scan const x) {
  return (Vec)_mm256_castsi256_si128((__m256i)x);
}
static inline Vec high(Scan const x) {
  return (Vec)_mm256_extracti128_si256((__m256i)x, 1);
}
#else
typedef Vec Scan;
static inline Scan join(Vec const a, Vec const b) {
  (void)b;
  return a;
}
static inline Vec low(Scan const x) { return x; }
#endif

static inline Scan popcount(Scan x) {
  /* The high byte of every string mask is zero. */
#if defined(__aarch64__)
  return (Vec)vcntq_u8((uint8x16_t)x);
#else
  x -= (x >> 1) & 0x55;
  x = (x & 0x33) + ((x >> 2) & 0x33);
  return (x + (x >> 4)) & 0x0f;
#endif
}
static inline unsigned sum(Vec const x) {
#if defined(__x86_64__)
  __m128i const sums = _mm_sad_epu8((__m128i)x, _mm_setzero_si128());
  return (unsigned)_mm_cvtsi128_si32(
      _mm_add_epi64(sums, _mm_srli_si128(sums, 8)));
#else
  return vaddvq_u16((uint16x8_t)x);
#endif
}
static inline Scan prefix(Scan x) {
#ifdef STRPM_AVX2
  x += (Scan)_mm256_slli_si256((__m256i)x, 2);
  x += (Scan)_mm256_slli_si256((__m256i)x, 4);
  x += (Scan)_mm256_slli_si256((__m256i)x, 8);
  return x;
#elif defined(__x86_64__)
  __m128i v = (__m128i)x;
  v = _mm_add_epi16(v, _mm_slli_si128(v, 2));
  v = _mm_add_epi16(v, _mm_slli_si128(v, 4));
  v = _mm_add_epi16(v, _mm_slli_si128(v, 8));
  return (Vec)v;
#else
  uint16x8_t v = (uint16x8_t)x, zero = vdupq_n_u16(0);
  v = vaddq_u16(v, vextq_u16(zero, v, 7));
  v = vaddq_u16(v, vextq_u16(zero, v, 6));
  v = vaddq_u16(v, vextq_u16(zero, v, 4));
  return (Vec)v;
#endif
}
static inline unsigned mask_bits(Vec const mask) {
#if defined(__x86_64__)
  return (unsigned)_mm_movemask_epi8((__m128i)mask);
#else
  uint16x8_t const weights = {1, 2, 4, 8, 16, 32, 64, 128};
  return vaddvq_u16(vandq_u16((uint16x8_t)mask, weights));
#endif
}
static inline int last(Vec const mask) {
  unsigned const bits = mask_bits(mask);
  int const index = bits == 0 ? -1 : 31 - __builtin_clz(bits);
#if defined(__x86_64__)
  return index < 0 ? -1 : index / 2;
#else
  return index;
#endif
}
static inline int minimum(int const a, int const b) { return a < b ? a : b; }
static inline bool top(Label const m) {
  return m.count != 0 && m.levels[0] == UINT16_MAX;
}
static inline void inactive(Label *m) {
  Vec const active = (Vec)(lanes < splat(m->count));
  m->bits &= active;
  m->masks &= active;
}
static inline void make_top(Label *m) {
  m->count = 1;
  m->levels[0] = UINT16_MAX;
  inactive(m);
}

static inline void truncate(Label *m, int const cutoff, int const k,
                            int const t) {
  if (top(*m)) {
    return;
  }
  Vec const keep = cutoff < 0 ? splat(0)
                              : (Vec)(lanes < splat(m->count)) &
                                    (Vec)(m->levels <= splat((unsigned)cutoff));
  unsigned const retained = (unsigned)(last(keep) + 1);
  if (retained == (unsigned)k - 1) {
    return;
  }
  Scan const masks = join(m->masks & keep, splat(0));
  unsigned const used = sum(low(popcount(masks))) - retained;
  Vec const fill =
      (Vec)(lanes >= splat(retained)) & (Vec)(lanes < splat((unsigned)k - 1));
  Vec const head = (Vec)(lanes == splat(retained));
  m->bits &= keep;
  m->masks = choose(keep, m->masks,
                    choose(head, splat((1U << ((unsigned)t - used + 1)) - 1),
                           fill & splat(1)));
  m->levels =
      choose(fill, splat((unsigned)(cutoff + 1) - retained) + lanes, m->levels);
  m->count = (unsigned)k - 1;
  inactive(m);
}

static inline void successor_one(Label *m, int const cutoff, int const depth,
                                 int const t) {
  assert(m->count == 1);
  unsigned const bits = m->bits[0], mask = m->masks[0];
  int const level = m->levels[0];
  unsigned const full = (1U << (t + 1)) - 1;
  bool const stuck =
      t == 0 ||
      (mask == full &&
       (bits == mask || (level == depth - 1 && bits == (mask & ~1U))));
  if (level > cutoff || stuck) {
    if (level == 0) {
      make_top(m);
      return;
    }
    m->levels[0] = (uint16_t)minimum(level - 1, cutoff);
    m->bits[0] = 1;
  } else if (mask == full) {
    unsigned const zeros = ~bits & mask;
    assert(zeros != 0);
    int const highest_zero =
        (int)(sizeof(unsigned) * CHAR_BIT) - 1 - __builtin_clz(zeros);
    /* A carry with a nonempty prefix leaves a shorter string at this level. */
    unsigned const keep = (1U << highest_zero) - 1;
    m->bits[0] = (uint16_t)(bits & keep);
    if (keep != 0) {
      m->masks[0] = (uint16_t)keep;
      return;
    }
    m->levels[0]++;
  } else {
    m->bits[0] = (uint16_t)(bits | (mask + 1));
  }
  m->masks[0] = (uint16_t)full;
}

static inline void finish_successor(Label *m, int const cutoff, int const depth,
                                    int const k, int const t, Vec counts,
                                    Vec const valid) {
  int match = last(valid);
  if (match < 0) {
    if (m->levels[0] == 0) {
      make_top(m);
      return;
    }
    m->bits[0] = 1;
    match = 0;
    m->levels[0] = (uint16_t)minimum((int)m->levels[0] - 1, cutoff);
  } else if (counts[match] == t) {
    /* The selected string carries; all other strings stay in vector registers.
     * Oink has the same scalar branch on the selected lane. */
    unsigned const mask = m->masks[match];
    unsigned const zeros = (~m->bits[match]) & mask;
    assert(zeros != 0);
    int const reset =
        __builtin_clz(zeros) - (int)(sizeof(unsigned) * CHAR_BIT) + 9;
    /* Each string mask is a contiguous run of low bits. */
    int const old_length =
        (int)(sizeof(unsigned) * CHAR_BIT) - __builtin_clz(mask);
    unsigned const keep = (1U << (8 - reset)) - 1;
    m->bits[match] &= (uint16_t)keep;
    m->masks[match] &= (uint16_t)keep;
    if (reset < 8) {
      counts[match] -= (uint16_t)(old_length - (8 - reset));
      match++;
      if (match < k - 1) {
        m->levels[match] = m->levels[match - 1] + 1;
        m->bits[match] = 0;
      }
    } else {
      counts[match] -= (uint16_t)(old_length - 1);
      if ((match + 1 == (int)m->count && m->levels[match] < depth - 1) ||
          (match + 1 < (int)m->count &&
           m->levels[match] + 1 < m->levels[match + 1])) {
        m->levels[match] = match + 1 == (int)m->count
                               ? m->levels[match] + 1
                               : m->levels[match + 1] - 1;
      } else {
        m->levels[match]++;
      }
    }
  } else if (match + 1 < (int)m->count &&
             m->levels[match] + 1 < m->levels[match + 1] &&
             m->levels[match] != cutoff) {
    match++;
    m->bits[match] = 1;
    m->levels[match] = (uint16_t)minimum(cutoff, (int)m->levels[match] - 1);
  } else {
    m->bits[match] |= (uint16_t)(m->masks[match] + 1U);
  }
  if (match < k - 1) {
    int const used = match > 0 ? counts[match - 1] : 0;
    m->masks[match] = (uint16_t)((1U << (t - used + 1)) - 1);
    int fill = minimum(k - 2 - match, depth - 1 - (int)m->levels[match]);
    if (fill < 0) {
      fill = 0;
    }
    m->count = (unsigned)(match + 1 + fill);
    Vec const after = (Vec)(lanes > splat((unsigned)match));
    Vec const tail = after & (Vec)(lanes < splat(m->count));
    m->levels =
        choose(tail, splat((unsigned)((int)m->levels[match] - match)) + lanes,
               m->levels);
    m->masks = choose(tail, splat(1), m->masks);
    m->bits &= ~after;
    inactive(m);
  }
}

static inline void scan_successors(Label *a, Label *b, int const cutoff,
                                   int const depth, int const k, int const t) {
  assert(a->count != 0 && (b == nullptr || b->count != 0));
  Label const *const other = b == nullptr ? a : b;
  Scan const masks = join(a->masks, other->masks);
  Scan const levels = join(a->levels, other->levels);
  Scan const bits = join(a->bits, other->bits);
  Scan const base = join(splat((unsigned)depth - a->count),
                         splat((unsigned)depth - other->count));
  Scan const per_lane = popcount(masks >> 1);
  Scan const counts = prefix(per_lane);
  Scan const before = counts - per_lane;
  Scan const filled = (Scan)(levels == base + join(lanes, lanes));
  Scan const stuck =
      (Scan)(before == (uint16_t)t) |
      ((Scan)(counts == (uint16_t)t) &
       (((Scan)(bits == (masks & 0xfffe)) & filled) | (Scan)(bits == masks)));
  Scan const valid =
      (Scan)(masks > 0) & (Scan)(levels <= (uint16_t)cutoff) & ~stuck;
  finish_successor(a, cutoff, depth, k, t, low(counts), low(valid));
#ifdef STRPM_AVX2
  if (b != nullptr) {
    finish_successor(b, cutoff, depth, k, t, high(counts), high(valid));
  }
#endif
}

/* Inlining both calls in the SSE2 lift slows sparse games. */
#if defined(__x86_64__) && !defined(STRPM_AVX2)
#define STRPM_INLINE
#else
#define STRPM_INLINE inline
#endif
static STRPM_INLINE void successor(Label *m, int const cutoff, int const depth,
                                   int const k, int const t) {
  if (top(*m)) {
    return;
  }
  if (m->count == 0 || cutoff < 0) {
    make_top(m);
    return;
  }
  if (k == 2) {
    /* With one string there are no other lanes to count or move. */
    successor_one(m, cutoff, depth, t);
    return;
  }
  scan_successors(m, nullptr, cutoff, depth, k, t);
}

static inline int compare(Label const a, Label const b, int const cutoff) {
  if (top(a) || top(b)) {
    return (int)top(a) - (int)top(b);
  }
  if (cutoff < 0) {
    return 0;
  }
  /* Bits beyond the end of each string are zero. */
  Vec const delta = (a.bits ^ b.bits) | (a.masks ^ b.masks);
  Vec const bit = delta & (splat(0) - delta);
  Vec const greater = (Vec)(((a.bits | ~(a.masks | b.bits)) & bit) != splat(0));
  Vec const different = (Vec)(delta != splat(0));
#ifdef STRPM_AVX2
  /* Empty masks and levels past the cutoff share a sentinel. It fits in
   * a signed lane since cutoff <= depth <= 32766. */
  assert(cutoff < INT16_MAX);
  Scan const masks = join(a.masks, b.masks);
  Scan const levels = join(a.levels, b.levels) | (Scan)(masks == 0);
  __m256i const end = _mm256_set1_epi16((short)(cutoff + 1));
  Scan const clipped = (Scan)_mm256_min_epu16((__m256i)levels, end);
  __m128i const left = (__m128i)low(clipped), right = (__m128i)high(clipped);
  Vec const a_earlier = (Vec)_mm_cmpgt_epi16(right, left);
  Vec const b_earlier = (Vec)_mm_cmpgt_epi16(left, right);
  Vec const same = (Vec)_mm_cmpeq_epi16(left, right) &
                   (Vec)_mm_cmpgt_epi16(_mm256_castsi256_si128(end), left) &
                   different;
#else
  Vec const pi = splat((unsigned)cutoff);
  Vec const in_a = (Vec)(lanes < splat(a.count)) & (Vec)(a.levels <= pi);
  Vec const in_b = (Vec)(lanes < splat(b.count)) & (Vec)(b.levels <= pi);
  Vec const a_earlier = in_a & (~in_b | (Vec)(a.levels < b.levels));
  Vec const b_earlier = in_b & (~in_a | (Vec)(b.levels < a.levels));
  Vec const same = in_a & in_b & (Vec)(a.levels == b.levels) & different;
#endif
  Vec const a_one = (Vec)((a.bits & splat(1)) != splat(0));
  Vec const b_one = (Vec)((b.bits & splat(1)) != splat(0));
  Vec const wins =
      (a_earlier & a_one) | (b_earlier & ~b_one) | (same & greater);
  unsigned const differences = mask_bits(a_earlier | b_earlier | same);
  if (differences == 0) {
    return 0;
  }
  /* The first differing lane occupies the same bit position in both masks. */
  unsigned const first = differences & (0U - differences);
  return (mask_bits(wins) & first) != 0 ? 1 : -1;
}

static void strpm_simd_successor(STRPMVector *m, int const cutoff,
                                 int const depth, int const k, int const t) {
  Label label = load(m);
  successor(&label, cutoff, depth, k, t);
  save(m, label);
}
static void strpm_simd_truncate(STRPMVector *m, int const cutoff, int const k,
                                int const t) {
  Label label = load(m);
  truncate(&label, cutoff, k, t);
  save(m, label);
}
static int strpm_simd_compare(STRPMVector const *a, STRPMVector const *b,
                              int const cutoff) {
  return compare(load(a), load(b), cutoff);
}

bool strpm_simd_lift(PGGame const *game, PGSet const *active, PMResult *result,
                     STRPMVector *measures, size_t const vertex,
                     size_t const target) {
  result->attempts++;
  STRPMVector *const current = measures + vertex;
  if (current->count != 0 && current->levels[0] == UINT16_MAX) {
    return false;
  }
  uint64_t const priority = game->vertices[vertex].priority;
  int const cutoff =
      result->depth -
      (int)(result->player == PG_ODD ? (priority + 1) / 2 : priority / 2) - 1;
  bool const maximum = game->vertices[vertex].owner != result->player;
  bool const strict = priority % 2 != result->player;
  int const k = (int)result->parameters.k, t = (int)result->parameters.t;
  Label best;
  if (maximum && target != SIZE_MAX) {
    best = load(measures + target);
    if (strict) {
      successor(&best, cutoff, result->depth, k, t);
    }
  } else {
    bool have_best = false;
    for (size_t edge = game->succ_offsets[vertex];
         edge < game->succ_offsets[vertex + 1]; edge++) {
      size_t const to = game->successors[edge];
      if (!pg_set_contains(active, to)) {
        continue;
      }
      Label candidate = load(measures + to);
      if (strict) {
#ifdef STRPM_AVX2
        /* Reduce adjacent active successors in order. Ties keep the first. */
        if (k > 2 && cutoff >= 0 && !top(candidate) &&
            edge + 1 < game->succ_offsets[vertex + 1] &&
            pg_set_contains(active, game->successors[edge + 1]) &&
            measures[game->successors[edge + 1]].levels[0] != UINT16_MAX) {
          Label second = load(measures + game->successors[++edge]);
          scan_successors(&candidate, &second, cutoff, result->depth, k, t);
          int const order = compare(second, candidate, cutoff);
          if (maximum ? order > 0 : order < 0) {
            candidate = second;
          }
        } else
#endif
        {
          successor(&candidate, cutoff, result->depth, k, t);
        }
      }
      int const cmp = have_best ? compare(candidate, best, cutoff) : 0;
      if (!have_best || (maximum ? cmp > 0 : cmp < 0)) {
        best = candidate;
        have_best = true;
      }
    }
    assert(have_best);
  }
  if (compare(best, load(current), cutoff) <= 0) {
    return false;
  }
  if (!strict) {
    truncate(&best, cutoff, k, t);
  }
  save(current, best);
  result->lifts++;
  return true;
}

#ifdef STRPM_AVX2
STRPMKernel const strpm_avx2 = {
#else
static STRPMKernel const strpm_baseline = {
#endif
    .successor = strpm_simd_successor,
    .truncate = strpm_simd_truncate,
    .compare = strpm_simd_compare,
    .lift = strpm_simd_lift};
#endif

#ifndef STRPM_AVX2
STRPMKernel const *strpm_simd_kernel(bool const baseline) {
#if STRPM_VECTOR && defined(__x86_64__)
  extern STRPMKernel const strpm_avx2;
  if (!baseline && lift_isa() == LIFT_AVX2) {
    return &strpm_avx2;
  }
#else
  (void)baseline;
#endif
#if STRPM_VECTOR
  return &strpm_baseline;
#else
  return nullptr;
#endif
}
#endif
