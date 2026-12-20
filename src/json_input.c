#include <ctype.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>

#include "json_input.h"

static void space(char const **text) {
  while (**text == ' ' || **text == '\t' || **text == '\r' || **text == '\n') {
    ++*text;
  }
}

static int hex(char const ch) {
  if (ch >= '0' && ch <= '9') {
    return ch - '0';
  }
  if (ch >= 'a' && ch <= 'f') {
    return ch - 'a' + 10;
  }
  return ch >= 'A' && ch <= 'F' ? ch - 'A' + 10 : -1;
}

static char *string(char const **text, bool exported) {
  if (**text != '"') {
    return nullptr;
  }
  ++*text;
  char const *end = *text;
  while (*end != '"') {
    if (*end == '\0') {
      return nullptr;
    }
    if (*end == '\\') {
      if (end[1] == '\0') {
        return nullptr;
      }
      end++;
    }
    end++;
  }
  size_t const capacity = (size_t)(end - *text) + 1;
  char *result = malloc(capacity);
  if (result == nullptr) {
    return nullptr;
  }
  size_t length = 0;
  while (**text != '"') {
    unsigned char ch = (unsigned char)**text;
    if (ch < 32 || (!exported && ch > 126)) {
      free(result);
      return nullptr;
    }
    ++*text;
    if (ch == '\\') {
      ch = (unsigned char)**text;
      if (ch == '\0') {
        free(result);
        return nullptr;
      }
      ++*text;
      char const *escapes = "\"\\/bfnrt";
      char const *found = strchr(escapes, ch);
      if (found != nullptr) {
        ch = (unsigned char)"\"\\/\b\f\n\r\t"[found - escapes];
      } else if (ch == 'u') {
        unsigned code = 0;
        for (size_t i = 0; i < 4; i++) {
          int const digit = hex(**text);
          if (digit < 0) {
            free(result);
            return nullptr;
          }
          code = code * 16 + (unsigned)digit;
          ++*text;
        }
        if (code == 0 || code > 127) {
          free(result);
          return nullptr;
        }
        ch = (unsigned char)code;
      } else {
        free(result);
        return nullptr;
      }
    }
    result[length++] = (char)ch;
  }
  ++*text;
  result[length] = '\0';
  return result;
}

void json_input_destroy(JSONValue *value) {
  while (value != nullptr) {
    if (value->child != nullptr) {
      JSONValue *child = value->child;
      value->child = nullptr;
      value = child;
      continue;
    }
    JSONValue *next = value->next ? value->next : value->parent;
    free(value->string);
    free(value->key);
    free(value);
    value = next;
  }
}

JSONValue const *json_member(JSONValue const *object, char const *key) {
  if (object == nullptr || object->kind != J_OBJECT) {
    return nullptr;
  }
  for (JSONValue const *value = object->child; value != nullptr;
       value = value->next) {
    if (strcmp(value->key, key) == 0) {
      return value;
    }
  }
  return nullptr;
}

static bool scalar(char const **text, JSONValue *value, bool exported) {
  if (**text == '"') {
    value->kind = J_STRING;
    value->string = string(text, exported);
    if (value->string == nullptr) {
      return false;
    }
  } else if (strncmp(*text, "null", 4) == 0) {
    *text += 4;
    value->kind = J_NULL;
  } else if (exported && (strncmp(*text, "true", 4) == 0 ||
                          strncmp(*text, "false", 5) == 0)) {
    value->kind = J_BOOL;
    value->number = **text == 't';
    *text += value->number ? 4 : 5;
  } else if (**text >= '0' && **text <= '9') {
    value->kind = J_NUMBER;
    if (**text == '0' && isdigit((unsigned char)(*text)[1])) {
      return false;
    }
    while (**text >= '0' && **text <= '9') {
      unsigned const digit = (unsigned)(**text - '0');
      if (value->number > (UINT64_MAX - digit) / 10) {
        return false;
      }
      value->number = value->number * 10 + digit;
      ++*text;
    }
    if (exported && **text == '.') {
      value->kind = J_DECIMAL;
      ++*text;
      if (!isdigit((unsigned char)**text)) {
        return false;
      }
      while (isdigit((unsigned char)**text)) {
        ++*text;
      }
    }
    if (exported && (**text == 'e' || **text == 'E')) {
      value->kind = J_DECIMAL;
      ++*text;
      if (**text == '+' || **text == '-') {
        ++*text;
      }
      if (!isdigit((unsigned char)**text)) {
        return false;
      }
      while (isdigit((unsigned char)**text)) {
        ++*text;
      }
    }
  } else {
    return false;
  }
  return true;
}

static char closing(JSONValue const *container) {
  return container->kind == J_OBJECT ? '}' : ']';
}

static JSONValue *parse(char const *text, bool exported) {
  if (text == nullptr) {
    return nullptr;
  }
  JSONValue *root = nullptr, *parent = nullptr;
  JSONValue **tail = &root;
  for (;;) {
    space(&text);
    JSONValue *value = calloc(1, sizeof(*value));
    if (value == nullptr) {
      break;
    }
    value->parent = parent;
    if (parent && parent->kind == J_OBJECT) {
      value->key = string(&text, exported);
      space(&text);
      if (!value->key || *text != ':' || json_member(parent, value->key)) {
        free(value->key);
        free(value);
        break;
      }
      ++text;
      space(&text);
    }
    *tail = value;
    if (*text == '[' || *text == '{') {
      value->kind = *text++ == '{' ? J_OBJECT : J_ARRAY;
      space(&text);
      if (*text != closing(value)) {
        parent = value;
        tail = &value->child;
        continue;
      }
      ++text;
    } else if (!scalar(&text, value, exported)) {
      break;
    }
    space(&text);
    while (parent && *text == closing(parent)) {
      ++text;
      space(&text);
      value = parent;
      parent = parent->parent;
    }
    if (!parent && *text == '\0') {
      return root;
    }
    if (!parent || *text != ',') {
      break;
    }
    ++text;
    tail = &value->next;
  }
  json_input_destroy(root);
  return nullptr;
}

JSONValue *json_parse_input(char const *text) { return parse(text, false); }

JSONValue *json_parse_export(char const *text) { return parse(text, true); }
