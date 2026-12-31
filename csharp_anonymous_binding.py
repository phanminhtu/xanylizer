"""Exact anonymous type shapes for explicitly named, proved scalar/nested values."""
from csharp_extension_binding import primitive_receiver, PRIMITIVES


def anonymous_shape(node, method, owner, raw, codec, bindings, aliases, cache, extension_context=None, depth=0):
    """Return a display key and property anchors, or no proof for the entire shape.

    C# anonymous type identity includes ordered names and exact static types.
    Never manufacture a key from property spelling alone.
    """
    if not node or node.type != 'anonymous_object_creation_expression' or depth > 16 or node.has_error:
        return None
    if node.id in cache:
        return cache[node.id]
    cache[node.id] = None

    def expression_type(expression, nesting=0):
        if not expression or nesting + depth > 16 or expression.has_error:
            return None
        if expression.type == 'anonymous_object_creation_expression':
            shape = anonymous_shape(expression, method, owner, raw, codec, bindings, aliases, cache,
                                    extension_context, depth + nesting + 1)
            return shape[0] if shape else None
        if expression.type == 'implicit_array_creation_expression':
            children = [c for c in expression.children if c.type != 'comment']
            if [c.type for c in children] != ['new', '[', ']', 'initializer_expression']:
                return None
            elements = [c for c in children[-1].named_children if c.type != 'comment']
            elements = [expression_type(c, nesting + 1) for c in elements]
            return elements[0] + '[]' if elements and elements[0] and len(set(elements)) == 1 else None
        if expression.type == 'parenthesized_expression':
            children = [c for c in expression.named_children if c.type != 'comment']
            return expression_type(children[0], nesting + 1) if len(children) == 1 else None
        value = primitive_receiver(expression, method, owner, raw, codec, bindings, aliases, extension_context)
        return value if value in PRIMITIVES else None

    children = [c for c in node.children if c.type != 'comment']
    if len(children) < 3 or [c.type for c in children[:2]] != ['new', '{'] or children[-1].type != '}':
        return None
    properties, part, names = [], [], set()
    for child in [*children[2:-1], None]:
        if child is not None and child.type != ',':
            part.append(child)
            continue
        if not part and child is None:
            break
        if len(part) != 3 or part[0].type != 'identifier' or part[1].type != '=' or not part[2].is_named:
            return None
        name = raw[part[0].start_byte:part[0].end_byte].decode(codec).removeprefix('@')
        value = expression_type(part[2])
        if not name or name in names or not value:
            return None
        names.add(name)
        properties.append((name, value, part[0]))
        part = []
    key = ('<anonymous type: ' + ', '.join(kind + ' ' + name for name, kind, _ in properties) + '>'
           if properties else '<empty anonymous type>')
    result = key, tuple(properties)
    cache[node.id] = result
    return result
