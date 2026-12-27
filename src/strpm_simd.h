#ifndef STRPM_SIMD_H
#define STRPM_SIMD_H 1

#include "pm_lift.h"

/* Oink's NodePM layout: eight strings, each at most eight bits long.
 * No scalar symbol cache is maintained between lifts. */
typedef struct {
  uint16_t bits[8], masks[8], levels[8];
  uint8_t count, padding[7];
} STRPMVector;

static_assert(sizeof(STRPMVector) == 56);

[[nodiscard]] bool strpm_simd_available(void);
[[nodiscard]] bool strpm_simd_eligible(int depth, size_t k, size_t t);
[[nodiscard]] bool strpm_simd_pack(PMMeasure const *from, STRPMVector *to);
void strpm_simd_unpack(STRPMVector const *from, PMMeasure *to);

typedef bool STRPMLift(PGGame const *game, PGSet const *active,
                       PMResult *result, STRPMVector *measures, size_t vertex,
                       size_t target);
#if (defined(__x86_64__) || defined(__aarch64__)) &&                           \
    (defined(__GNUC__) || defined(__clang__))
#define STRPM_VECTOR 1
STRPMLift strpm_simd_lift;
#if defined(__x86_64__)
STRPMLift strpm_avx2_lift;
#endif
#else
#define STRPM_VECTOR 0
#endif

typedef struct {
  void (*successor)(STRPMVector *measure, int cutoff, int depth, int k, int t);
  void (*truncate)(STRPMVector *measure, int cutoff, int k, int t);
  int (*compare)(STRPMVector const *a, STRPMVector const *b, int cutoff);
  STRPMLift *lift;
} STRPMKernel;

/* Request the baseline explicitly, or select based on CPU and OS support. */
[[nodiscard]] STRPMKernel const *strpm_simd_kernel(bool baseline);

#endif
