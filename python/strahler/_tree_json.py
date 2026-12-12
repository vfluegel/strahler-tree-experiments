"""Read nested decomposition JSON and write checker inputs without recursive tree walks."""
import json
import re


_SPACE = re.compile(r'[ \t\r\n]*')


def loads(text):
    if isinstance(text, (bytes, bytearray)):
        text = text.decode(json.detect_encoding(text), 'surrogatepass')
    decoder = json.JSONDecoder()

    def space(pos):
        return _SPACE.match(text, pos).end()

    def value(pos):
        token = text[pos:pos + 1]
        if token == '{':
            return {}, pos + 1
        if token == '[':
            return [], pos + 1
        return decoder.raw_decode(text, pos)

    def consume(token, pos):
        if not text.startswith(token, pos):
            raise json.JSONDecodeError(f'Expected {token!r}', text, pos)
        return space(pos + 1)

    root, pos = value(space(0))
    parents = [root] if isinstance(root, (dict, list)) else []
    while parents:
        parent = parents[-1]
        obj = isinstance(parent, dict)
        pos = space(pos)
        if text.startswith('}' if obj else ']', pos):
            parents.pop()
            pos += 1
            continue
        if parent:
            pos = consume(',', pos)
        if obj:
            if not text.startswith('"', pos):
                raise json.JSONDecodeError('Expected object key', text, pos)
            key, pos = decoder.raw_decode(text, pos)
            pos = consume(':', space(pos))
        child, pos = value(pos)
        if obj:
            parent[key] = child
        else:
            parent.append(child)
        if isinstance(child, (dict, list)):
            parents.append(child)
    if space(pos) != len(text):
        raise json.JSONDecodeError('Extra data', text, pos)
    return root


def dumps(tree, *, sort_keys=False):
    """Encode checker inputs and nested widget documents without a depth limit."""
    def encode(value):
        return json.dumps(value, separators=(',', ':'), sort_keys=sort_keys)

    pieces = []
    ancestors = set()
    stack = []
    value = tree
    while True:
        obj = isinstance(value, dict)
        if obj or (isinstance(value, (list, tuple)) and
                   any(isinstance(v, (dict, list, tuple)) for v in value)):
            if id(value) in ancestors:
                raise ValueError('Circular reference detected')
            ancestors.add(id(value))
            pieces.append('{' if obj else '[')
            entries = value.items() if obj else enumerate(value)
            if obj and sort_keys:
                entries = sorted(entries)
            stack.append((id(value), obj, enumerate(entries)))
        else:
            pieces.append(encode(value))
        while stack:
            parent, obj, entries = stack[-1]
            entry = next(entries, None)
            if entry is not None:
                index, (key, value) = entry
                if index:
                    pieces.append(',')
                if obj:
                    if not isinstance(key, (str, int, float, type(None))):
                        raise TypeError(f'Unsupported JSON object key: {key!r}')
                    pieces.extend((encode(key if isinstance(key, str) else encode(key)), ':'))
                break
            pieces.append('}' if obj else ']')
            ancestors.remove(parent)
            stack.pop()
        else:
            return ''.join(pieces)
