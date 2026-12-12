#ifndef PM_LIFT_H
#define PM_LIFT_H 1

#include "parameter_pair.h"
#include "pg_attractor.h"

typedef enum { PM_STRAHLER, PM_SUCCINCT } PMAlgorithm;

typedef ParameterPair PMParameters;

typedef struct {
  bool top;
  int length;
  unsigned char *bits;
  int *levels;
} PMMeasure;

typedef struct {
  PMAlgorithm algorithm;
  PGPlayer player; /* Certified winner; Oink's counter player is 1-player. */
  int depth;
  bool borrows_order; /* Round results share the solver's vertex order. */
  bool prefix_floors;
  PMParameters scheduled; /* Before clamping k to this player's depth. */
  PMParameters parameters;
  size_t vertex_count;
  size_t active_count;
  PMMeasure *measure;
  size_t *order;
  PGSet region;
  PGSet attracted; /* Incremental removal outside the non-top set. */
  size_t lifts;
  size_t attempts;
  size_t floored_vertices; /* Excludes vertices already seeded TOP. */
  double floor_seconds;
} PMResult;

typedef struct {
  PMParameters parameters;
  /* Lexicographic start; zero k means the default 1. */
  size_t start_k;
  size_t start_t;
  PMAlgorithm algorithm;
  bool fixed;
  bool incremental;
  /* Fixed Strahler hosts: repeat after productive shaving, stopping at a
   * complete solution or a stable partial result. Default fixed runs once. */
  bool repeat_fixed;
  /* Exhaust t=0..floor(log2 n) before increasing k. With incremental removal,
   * repeat a pair while it removes vertices. */
  bool lexicographic;
  /* With lexicographic or monotone-table shaving, skip the remaining chain
   * hosts. */
  bool skip_chain;
  bool ratio;
  bool table;
  /* Precomputed nested table prefix, then the ordinary ratio fallback. */
  bool monotone_table;
  bool verify;
  bool cold_passes;   /* Differential tests can disable opponent TOP seeds. */
  bool visit_all;     /* Visit unselected pairs for traces and comparisons. */
  bool prefix_floors; /* Two local steps on the current Strahler host. */
} PMOptions;

typedef struct {
  char message[256];
} PMError;

/* Optional immutable graph data shared by PM passes on the same game.
 * The caller owns the returned array and may attach it to game->priority_order
 * while the graph and its priorities stay fixed. Null leaves lifts uncached. */
[[nodiscard]] size_t *pm_lift_order(PGGame const *game);

[[nodiscard]] bool pm_lift(PGGame const *game, PGSet const *active,
                           PMAlgorithm algorithm, PMParameters parameters,
                           PGPlayer player, PMResult *result, PMError *error);
/* The caller certifies that known_losing is a subset of active won by the
 * opponent. A null set starts every active measure at its least value. */
[[nodiscard]] bool pm_lift_seeded(PGGame const *game, PGSet const *active,
                                  PMAlgorithm algorithm,
                                  PMParameters parameters, PGPlayer player,
                                  PGSet const *known_losing, PMResult *result,
                                  PMError *error);
/* Same result as pm_lift when the caller knows no measure stays below top;
 * no lifting is done, so lifts and attempts are zero. */
[[nodiscard]] bool pm_lift_known_empty(PGGame const *game, PGSet const *active,
                                       PMAlgorithm algorithm,
                                       PMParameters parameters, PGPlayer player,
                                       PMResult *result, PMError *error);
void pm_result_destroy(PMResult *result);
[[nodiscard]] int pm_compare(PMMeasure const *left, PMMeasure const *right,
                             int pindex);

/* Checks progress at the algorithm's truncation and dominion closure. */
[[nodiscard]] bool pm_verify(PGGame const *game, PGSet const *active,
                             PMResult const *result, PMError *error);

/* In incremental mode, each result is on its own active subgame. The visitor
 * is called before that round's results are destroyed. In full-game mode it
 * is called only for the selected parameters unless visit_all is set.
 * unresolved excludes earlier rounds and preprocessing's shaved vertices. */
typedef bool (*PMVisit)(PMResult const result[static 2],
                        PGSet const *unresolved, size_t round, void *context);
[[nodiscard]] bool pm_solve(PGGame const *game, PGSet const *active,
                            PMOptions const *options, PMVisit visit,
                            void *context, PMError *error);

#endif
