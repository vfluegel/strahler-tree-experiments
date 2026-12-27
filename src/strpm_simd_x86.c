/* A second translation unit for the same kernel, with two ranks per scan. */
#include "strpm_simd.h"

#if STRPM_VECTOR && defined(__x86_64__)
#define STRPM_AVX2
#define strpm_simd_lift strpm_avx2_lift
#ifdef __clang__
#pragma clang attribute push(__attribute__((target("avx2"))),                  \
                             apply_to = function)
#else
#pragma GCC push_options
#pragma GCC target("avx2")
#endif
// NOLINTNEXTLINE(bugprone-suspicious-include)
#include "strpm_simd.c"
#ifdef __clang__
#pragma clang attribute pop
#else
#pragma GCC pop_options
#endif
#endif
