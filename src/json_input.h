#ifndef JSON_INPUT_H
#define JSON_INPUT_H 1

#include <stdint.h>

typedef enum {
  J_NULL,
  J_NUMBER,
  J_STRING,
  J_ARRAY,
  J_OBJECT,
  J_BOOL,
  J_DECIMAL
} JSONKind;
typedef struct JSONValue JSONValue;
struct JSONValue {
  JSONKind kind;
  uint64_t number;
  char *string;
  char *key;
  JSONValue *child;
  JSONValue *next;
  JSONValue *parent;
};

/* Strict JSON for the API's integer/ASCII tree and label input vocabulary.
 * Duplicate object keys are rejected. */
JSONValue *json_parse_input(char const *text);
/* Solver exports also contain boolean flags and decimal metrics. */
JSONValue *json_parse_export(char const *text);
void json_input_destroy(JSONValue *value);
JSONValue const *json_member(JSONValue const *object, char const *key);

#endif
