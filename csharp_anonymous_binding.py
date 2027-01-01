"""Exact anonymous type shapes for proved scalar/nested/constructed values."""
from csharp_extension_binding import primitive_receiver, PRIMITIVES
from csharp_receiver_binding import generic_parts


def named_display_type(value, owner, bindings, depth=0):
    """Format exact explicit type identity, never the lossy collection receiver."""
    if not value or depth > 12 or '!' in value:
        return None
    if value.endswith('[]'):
        element = named_display_type(value[:-2], owner, bindings, depth + 1)
        return element + '[]' if element else None
    value = value.removeprefix('@').removeprefix('#')
    if value in PRIMITIVES:
        return value
    if value.startswith('global::'):
        if generic_parts(value):
            return None
        target = bindings.resolve((owner, value))
        return (target.replace('+', '.') if target and not target.startswith('file:') and
                not bindings.type_parameters.get(target) else None)
    if not value.startswith('external::'):
        return None
    value = value[10:]
    parts = generic_parts(value)
    definition = parts[0] if parts else value
    if definition in bindings.types or bindings.external_types.get(definition, (None,))[0] not in (
            'class', 'struct', 'interface'):
        return None
    if not parts:
        aliases = {'System.Boolean': 'bool', 'System.Char': 'char', 'System.Byte': 'byte',
                   'System.SByte': 'sbyte', 'System.Int16': 'short', 'System.UInt16': 'ushort',
                   'System.Int32': 'int', 'System.UInt32': 'uint', 'System.Int64': 'long',
                   'System.UInt64': 'ulong', 'System.Single': 'float', 'System.Double': 'double',
                   'System.Decimal': 'decimal', 'System.String': 'string', 'System.Object': 'object'}
        return aliases.get(definition, definition.replace('+', '.')) if chr(96) not in definition else None
    base, separator, arity = definition.rpartition(chr(96))
    if (not separator or chr(96) in base or not arity.isdecimal() or int(arity) != len(parts[1])):
        return None
    args = [named_display_type(t, owner, bindings, depth + 1) for t in parts[1]]
    return base.replace('+', '.') + '<' + ', '.join(args) + '>' if all(args) else None


def anonymous_properties_syntax(node, raw, codec):
    """Extract exact declared property names without inferring their value types."""
    if not node or node.type != 'anonymous_object_creation_expression' or node.has_error:
        return None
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
        if len(part) == 3 and part[0].type == 'identifier' and part[1].type == '=' and part[2].is_named:
            anchor, expression = part[0], part[2]
            explicit = True
        elif len(part) == 1 and part[0].type == 'identifier':
            anchor = expression = part[0]
            explicit = False
        elif len(part) == 1 and part[0].type == 'member_access_expression':
            expression = part[0]
            explicit = False
            anchor = expression.child_by_field_name('name')
            if not anchor or anchor.type != 'identifier':
                return None
        else:
            return None
        name = raw[anchor.start_byte:anchor.end_byte].decode(codec).removeprefix('@')
        if not name or name in names:
            return None
        names.add(name)
        properties.append((name, anchor, expression, explicit))
        part = []
    return properties


def anonymous_local_initializer(node, method, raw, codec, bindings, aliases):
    """Locate one exact anonymous var initializer in the receiver's lexical scope."""
    from csharp_receiver_binding import SCOPED_EXPRESSIONS, local_names, scope_shadows

    if node.type == 'anonymous_object_creation_expression':
        return node
    if (node.type != 'identifier' or bindings.global_var_alias or 'var' in bindings.simple_type_names or
            any('var' in scope for scope in aliases.values())):
        return None
    name = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
    current = node.parent
    while current != method:
        if not current:
            return None
        if current.type in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause'):
            if scope_shadows(current, name, raw, codec) is not False:
                return None
        elif current.type == 'switch_statement':
            names = local_names(current, raw, codec)
            if names is None or name in names:
                return None
        elif current.type in SCOPED_EXPRESSIONS:
            return None
        if current.type in ('block', 'switch_section'):
            entry = bindings.local_declarations(current, raw, codec).get(name)
            if entry:
                statement, declaration, variables, variable = entry
                kind = declaration.child_by_field_name('type')
                if (statement.end_byte > node.start_byte or not kind or kind.type != 'implicit_type' or
                        len(variables) != 1 or any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                    return None
                variable_name = variable.child_by_field_name('name')
                values = [c for c in variable.named_children if c != variable_name and c.type != 'comment']
                if len(values) == 1 and values[0].type == 'anonymous_object_creation_expression':
                    return values[0]
                return None
        current = current.parent
    return None


def static_byte_vector_scalar(node, method, owner, raw, codec, bindings, aliases, extension_context):
    """Exact static CLR scalar result from a single proved byte vector."""
    from csharp_receiver_binding import local_names, anonymous_shadows
    if not extension_context or node.type != 'invocation_expression' or node.has_error:
        return None
    function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    if not function or function.type != 'member_access_expression' or not args:
        return None
    qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
            raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'ToBase64String'):
        return None
    name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
    locals_, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
    if (locals_ is None or scoped is None or name in locals_ or name in scoped or
            bindings.static_imports(method) or bindings.receiver(qualifier, method, owner, raw, codec, aliases) or
            not bindings.unshadowed_qualifier(owner, name, require_type_name=False) or
            bindings.value_type(qualifier, raw, codec, owner, method, aliases) != '@external::System.Convert'):
        return None
    info = bindings.external_types.get('System.Convert')
    if ('System.Convert' in bindings.types or not info or info[0] != 'class' or
            'ToBase64String' not in info[2] or len(info) <= 23 or
            info[23].get('ToBase64String(byte[])') != 'string'):
        return None
    arguments = [c for c in args.named_children if c.type != 'comment']
    if len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name'):
        return None
    values = [c for c in arguments[0].children if c.type != 'comment']
    if len(values) != 1 or not values[0].is_named:
        return None
    extensions, namespaces = extension_context
    return 'string' if extensions.exact_byte_vector(values[0], method, owner, raw, codec, bindings, aliases,
                                                     namespaces) else None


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
    grouped_values = {}
    if extension_context:
        if (not bindings.bind_data_row_anonymous_selector(node, method, owner, raw, codec, aliases, extension_context[1]) and
                not bindings.bind_external_array_anonymous_selector(node, method, owner, raw, codec, aliases, extension_context[1])):
            grouped_values = bindings.framework_grouped_anonymous_values(
                node, method, owner, raw, codec, aliases, extension_context[1]) or {}

    def expression_type(expression, nesting=0):
        if not expression or nesting + depth > 16 or expression.has_error:
            return None
        if expression.id in grouped_values:
            return grouped_values[expression.id]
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
        if extension_context and expression.type == 'invocation_expression':
            field = bindings.framework_data_row_field_result(expression, method, owner, raw, codec,
                                                             aliases, extension_context[1])
            if field:
                return named_display_type(field, owner, bindings)
        static = static_byte_vector_scalar(expression, method, owner, raw, codec, bindings, aliases, extension_context)
        if static:
            return static
        value = primitive_receiver(expression, method, owner, raw, codec, bindings, aliases, extension_context)
        if value in PRIMITIVES:
            return value
        if expression.type == 'integer_literal':
            # An unsuffixed positive decimal greater than UInt32.MaxValue
            # and at most Int64.MaxValue has exact static type long. This
            # shape proof needs no constant-to-parameter conversion rules.
            spelling = raw[expression.start_byte:expression.end_byte].decode(codec)
            if len(spelling) <= 19 and spelling.isascii() and spelling.isdecimal() and (
                    4294967295 < int(spelling) <= 9223372036854775807):
                return 'long'
        if expression.type in ('object_creation_expression', 'array_creation_expression', 'cast_expression'):
            explicit = expression.child_by_field_name('type')
            value = bindings.value_type(explicit, raw, codec, owner, method, aliases)
            return named_display_type(value, owner, bindings)
        return None

    entries = anonymous_properties_syntax(node, raw, codec)
    if entries is None:
        return None
    properties = []
    for name, anchor, expression, explicit in entries:
        value = expression_type(expression)
        if not value:
            return None
        properties.append((name, value, anchor, explicit))
    key = ('<anonymous type: ' + ', '.join(kind + ' ' + name for name, kind, _, _ in properties) + '>'
           if properties else '<empty anonymous type>')
    result = key, tuple(properties)
    cache[node.id] = result
    return result
