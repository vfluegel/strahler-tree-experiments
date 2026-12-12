#define _POSIX_C_SOURCE 200809L

#include <inttypes.h>
#include <stdlib.h>
#include <string.h>

#include "ad_trace.h"
#include "ad_tree_json.h"
#include "json_utils.h"
#include "utils.h"

void ad_trace_emit(ADTrace *trace, ADTraceEvent event) {
  if (trace->failed) {
    return;
  }
  event.step = ++trace->step;
  if (trace->callback == nullptr || !trace->callback(trace->context, &event)) {
    trace->failed = true;
  }
}

static size_t host_depth(ADLiftTree const *host, size_t node) {
  return node >= host->node_count
             ? 0
             : (size_t)((host->nodes[0].level - host->nodes[node].level) / 2);
}

static ADTracePath host_path(ADLiftTree const *host, size_t node,
                             size_t *storage, size_t depth) {
  ADTracePath path = {storage, depth};
  while (depth) {
    size_t const parent = host->nodes[node].parent;
    size_t index = 0;
    for (size_t sibling = host->nodes[parent].first_child; sibling != node;
         sibling = host->nodes[sibling].next_sibling) {
      index++;
    }
    storage[--depth] = index;
    node = parent;
  }
  return path;
}

bool ad_verify_host_path(ADLiftTree const *host, size_t node,
                         ADVerifyError *error) {
  size_t depth = host_depth(host, node);
  size_t *indices = ad_verify_resize_path(error, depth);
  if (!indices) {
    return false;
  }
  (void)host_path(host, node, indices, depth);
  return true;
}

void ad_trace_host_event(ADTrace *trace, ADLiftTree const *host, size_t node,
                         ADTraceEvent event, ADLiftTree const *other,
                         size_t other_node) {
  ADLiftTree const *trees[] = {host, other};
  size_t nodes[] = {node, other_node};
  size_t *indices[2] = {0};
  for (size_t i = 0; i < 2 && trees[i]; i++) {
    size_t depth = host_depth(trees[i], nodes[i]);
    if (depth && !(indices[i] = calloc(depth, sizeof(size_t)))) {
      trace->failed = true;
      break;
    }
    ADTracePath path = host_path(trees[i], nodes[i], indices[i], depth);
    if (i == 0) {
      event.path = path;
    }
    if (other != nullptr) {
      event.paths[trees[i]->player] = path;
    }
  }
  ad_trace_emit(trace, event);
  free(indices[0]);
  free(indices[1]);
}

void ad_trace_label(ADTrace *trace, ADLiftTree const *host, size_t const vertex,
                    size_t const node, ADPositionKind const kind,
                    ADTraceKind const event, size_t const from,
                    size_t const to) {
  ad_trace_host_event(trace, host, node,
                      (ADTraceEvent){.kind = event,
                                     .player = host->player,
                                     .h = host->nodes[node].level,
                                     .part = kind == AD_POS_REGULAR     ? 'H'
                                             : kind == AD_POS_MINUS_INF ? 'T'
                                                                        : 'S',
                                     .vertex = vertex,
                                     .from = from,
                                     .to = to},
                      nullptr, 0);
}

void ad_trace_tree(ADTrace *trace, PGGame const *game, PGSet const *outer,
                   PGSet const *core, ADNode const *root, ADTracePath path) {
  if (root == nullptr || trace->failed) {
    return;
  }
  size_t *indices = nullptr;
  size_t length = 0, capacity = 0;
  for (ADWalk walk = {.node = root}; walk.node && !trace->failed;
       ad_walk_next(&walk, root)) {
    if (walk.exiting) {
      if (walk.node != root) {
        length--;
      }
      continue;
    }
    ADNode const *node = walk.node;
    if (node != root) {
      if (indices == nullptr && path.length) {
        indices = calloc(path.length, sizeof(*indices));
        if (indices == nullptr) {
          trace->failed = true;
          break;
        }
        memcpy(indices, path.indices, path.length * sizeof(*indices));
        length = capacity = path.length;
      }
      PUSH_OR(indices, length, capacity, node->sibling_index,
              goto allocation_failure);
      ADChild const *child = &node->parent->children[node->sibling_index];
      outer = &child->attractor;
      core = &child->trap;
    }
    ADTreeRelativeParts parts = {0};
    if (!ad_tree_relative_parts(game, outer, core, node, &parts)) {
      trace->failed = true;
      break;
    }
    /* An unfinished node has only the H vertices actually stored in its top. */
    pg_set_intersect_into(&parts.highest, &node->top_attractor);
    PGSet const *sets[] = {&parts.highest, &parts.top, &parts.side};
    for (size_t index = 0; index < 3; index++) {
      ad_trace_emit(trace,
                    (ADTraceEvent){.kind = AD_TRACE_SET,
                                   .player = node->player,
                                   .path = node == root
                                               ? path
                                               : (ADTracePath){indices, length},
                                   .h = node->priority_bound,
                                   .part = "HTS"[index],
                                   .vertices = sets[index],
                                   .children = node->child_count});
    }
    ad_tree_relative_parts_destroy(&parts);
  }
  free(indices);
  return;
allocation_failure:
  trace->failed = true;
  free(indices);
}

static void path(FILE *stream, ADTracePath const value) {
  fputc('[', stream);
  for (size_t index = 0; index < value.length; index++) {
    fprintf(stream, "%s%zu", index == 0 ? "" : ",", value.indices[index]);
  }
  fputc(']', stream);
}

static bool deliver_line(ADTraceJSON *writer, ADTraceJSON *copy,
                         char *const *line, size_t const *length,
                         bool written) {
  bool const closed = fclose(copy->stream) == 0;
  writer->truncated = copy->truncated;
  bool const delivered = closed && (written || copy->truncated) &&
                         writer->callback(writer->context, *line, *length);
  free(*line);
  return written && delivered;
}

bool ad_trace_json_header(ADTraceJSON *writer, char const *version,
                          char const *algorithm, int const argc,
                          char *const argv[]) {
  if (writer->callback != nullptr) {
    char *line = nullptr;
    size_t length = 0;
    ADTraceJSON copy = *writer;
    copy.callback = nullptr;
    copy.stream = open_memstream(&line, &length);
    if (copy.stream == nullptr) {
      return false;
    }
    bool const written =
        ad_trace_json_header(&copy, version, algorithm, argc, argv);
    // Flush before reading open_memstream's buffer and length.
    bool const flushed = fflush(copy.stream) == 0;
    return deliver_line(writer, &copy, &line, &length, written && flushed);
  }
  FILE *stream = writer->stream;
  fputs("{\"event\":\"header\",", stream);
  json_header(stream, "strahler-trace/1", version, algorithm, argc, argv);
  if (writer->default_search != nullptr) {
    fputs(",\"default_search\":", stream);
    json_string(stream, writer->default_search);
  }
  fputs("}\n", stream);
  return !ferror(stream);
}

bool ad_trace_json_incomplete(ADTraceJSON *writer, size_t const step,
                              char const *reason, int const status) {
  if (writer->callback != nullptr) {
    char *line = nullptr;
    size_t length = 0;
    ADTraceJSON copy = *writer;
    copy.callback = nullptr;
    copy.stream = open_memstream(&line, &length);
    if (copy.stream == nullptr) {
      return false;
    }
    bool const written = ad_trace_json_incomplete(&copy, step, reason, status);
    bool const flushed = fflush(copy.stream) == 0;
    return deliver_line(writer, &copy, &line, &length, written && flushed);
  }
  fprintf(writer->stream,
          "{\"event\":\"incomplete\",\"step\":%zu,\"reason\":", step);
  json_string(writer->stream, reason);
  fprintf(writer->stream, ",\"exit_status\":%d}\n", status);
  return !ferror(writer->stream);
}

bool ad_trace_json_event(void *context, ADTraceEvent const *event) {
  ADTraceJSON *writer = context;
  if (writer->callback != nullptr) {
    char *line = nullptr;
    size_t length = 0;
    ADTraceJSON copy = *writer;
    copy.callback = nullptr;
    copy.stream = open_memstream(&line, &length);
    if (copy.stream == nullptr) {
      return false;
    }
    bool const written = ad_trace_json_event(&copy, event);
    bool const flushed = fflush(copy.stream) == 0;
    return deliver_line(writer, &copy, &line, &length, written && flushed);
  }
  FILE *stream = writer->stream;
  if (event->step > writer->limit) {
    fprintf(stream,
            "{\"event\":\"truncated\",\"step\":%zu,\"limit\":%zu,\"player\":%d,"
            "\"path\":",
            event->step, writer->limit, (int)event->player);
    path(stream, event->path);
    fputs("}\n", stream);
    writer->truncated = true;
    return false;
  }
  static char const *const names[] = {
      "call",   "return", "attractor", "set",   "move",  "check",
      "labels", "lift",   "round_end", "phase", "result"};
  fprintf(stream, "{\"event\":\"%s\",\"step\":%zu,\"player\":%d,\"path\":",
          names[event->kind], event->step, (int)event->player);
  path(stream, event->path);
  switch (event->kind) {
  case AD_TRACE_CALL:
    fprintf(stream, ",\"h\":%" PRIu64 ",\"paths\":[", event->h);
    path(stream, event->paths[0]);
    fputc(',', stream);
    path(stream, event->paths[1]);
    fputs("],\"subgame\":", stream);
    json_set(&(JSONWriter){stream, writer->game}, event->subgame);
    break;
  case AD_TRACE_RETURN:
    fputs(",\"vertices\":", stream);
    json_set(&(JSONWriter){stream, writer->game}, event->vertices);
    break;
  case AD_TRACE_ATTRACTOR:
    fputs(",\"kind\":", stream);
    json_string(stream, event->name);
    fputs(",\"target\":", stream);
    json_set(&(JSONWriter){stream, writer->game}, event->target);
    fputs(",\"vertices\":", stream);
    json_set(&(JSONWriter){stream, writer->game}, event->vertices);
    if (event->subgame != nullptr) {
      fputs(",\"subgame\":", stream);
      json_set(&(JSONWriter){stream, writer->game}, event->subgame);
    }
    if (event->safe != nullptr) {
      fputs(",\"safe\":", stream);
      json_set(&(JSONWriter){stream, writer->game}, event->safe);
    }
    break;
  case AD_TRACE_SET:
  case AD_TRACE_MOVE:
    fprintf(stream,
            ",\"part\":\"%c\",\"h\":%" PRIu64 ",\"children\":%zu,\"vertices\":",
            event->part, event->h, event->children);
    json_set(&(JSONWriter){stream, writer->game}, event->vertices);
    if (event->kind == AD_TRACE_MOVE) {
      fputs(",\"to_path\":", stream);
      path(stream, event->other_path);
      fprintf(stream, ",\"to_part\":\"%c\"", event->other_part);
    }
    break;
  case AD_TRACE_CHECK:
    fprintf(stream, ",\"is_attractor_decomposition\":%s,\"subgame\":",
            event->valid ? "true" : "false");
    json_set(&(JSONWriter){stream, writer->game}, event->subgame);
    fputs(",\"reason\":", stream);
    json_string(stream, event->name);
    break;
  case AD_TRACE_LABELS:
  case AD_TRACE_LIFT:
    fprintf(stream, ",\"vertex\":%" PRIu64 ",\"part\":\"%c\",\"h\":%" PRIu64,
            writer->game->vertices[event->vertex].external_id, event->part,
            event->h);
    if (event->kind == AD_TRACE_LIFT) {
      fprintf(stream, ",\"from\":%zu,\"to\":%zu", event->from, event->to);
    }
    break;
  case AD_TRACE_PHASE:
    fputs(",\"phase\":", stream);
    json_string(stream, event->name);
    fprintf(stream, ",\"value\":%zu,\"vertices\":", event->to);
    json_set(&(JSONWriter){stream, writer->game}, event->vertices);
    if (event->round_pair != nullptr) {
      fprintf(stream, ",\"round_pair\":[%zu,%zu]", event->round_pair->k,
              event->round_pair->t);
    }
    if (event->result != nullptr) {
      fputs(",\"result\":", stream);
      if (!ad_json_result(&(JSONWriter){stream, writer->game}, event->result,
                          AD_DOT_PLAYER_BOTH)) {
        return false;
      }
    }
    break;
  case AD_TRACE_RESULT:
    fputs(",\"initial_won\":[", stream);
    json_set(&(JSONWriter){stream, writer->game}, writer->initial_won);
    fputc(',', stream);
    json_set(&(JSONWriter){stream, writer->game},
             writer->initial_won == nullptr ? nullptr
                                            : writer->initial_won + 1);
    fputs("],\"result\":", stream);
    if (!ad_json_result(&(JSONWriter){stream, writer->game}, event->result,
                        AD_DOT_PLAYER_BOTH)) {
      return false;
    }
    break;
  case AD_TRACE_ROUND_END:
    break;
  }
  fputs("}\n", stream);
  return !ferror(stream);
}
