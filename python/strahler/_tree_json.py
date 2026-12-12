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


def dumps(tree):
    """Only children nest in the checker vocabulary. Encode other fields normally."""
    def encode(value):
        return json.dumps(value, separators=(',', ':'))

    pieces = []
    ancestors = set()
    stack = []
    node = tree
    while True:
        if isinstance(node, dict) and isinstance(node.get('children'), (list, tuple)):
            if id(node) in ancestors:
                raise ValueError('Circular reference detected')
            ancestors.add(id(node))
            fields = encode({k: v for k, v in node.items() if k != 'children'})
            pieces.append(fields[:-1] + (',' if len(node) > 1 else '') + '"children":[')
            stack.append((id(node), enumerate(node['children'])))
        else:
            pieces.append(encode(node))
        while stack:
            parent, children = stack[-1]
            child = next(children, None)
            if child is not None:
                index, node = child
                if index:
                    pieces.append(',')
                break
            pieces.append(']}')
            stack.pop()
            ancestors.remove(parent)
        else:
            return ''.join(pieces)
