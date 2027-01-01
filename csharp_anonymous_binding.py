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


def static_reflection_string_scalar(node, method, owner, raw, codec, bindings, aliases, extension_context):
    """Exact static string encoding of a proved string, including reflected object text."""
    from csharp_receiver_binding import anonymous_shadows, local_names
    from csharp_scalar_binding import scalar_signature

    def plain_call(call, name):
        if not call or call.type != 'invocation_expression' or call.has_error:
            return None
        function, args = call.child_by_field_name('function'), call.child_by_field_name('arguments')
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        if not member or member.type != 'identifier' or spelling(member) != name or not args:
            return None
        rows = [c for c in args.named_children if c.type != 'comment']
        if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
            return None
        values = [c for c in rows[0].children if c.type != 'comment']
        receiver = function.child_by_field_name('expression')
        return (receiver, values[0]) if receiver and len(values) == 1 and values[0].is_named else None

    def spelling(part):
        return raw[part.start_byte:part.end_byte].decode(codec).removeprefix('@') if part else None

    def exact_group(typename, member, expected):
        info = bindings.external_types.get(typename)
        if (not info or typename in bindings.types or info[0] != 'class' or member not in info[2] or len(info) <= 37 or
                not isinstance(info[37], dict)):
            return False
        rows = info[37].get(member, ())
        return (isinstance(rows, (tuple,list)) and len(rows) == len(expected) and
                all(isinstance(row,(tuple,list)) and len(row)==3 and type(row[0]) is int and
                    isinstance(row[1],str) and isinstance(row[2],(tuple,list)) and
                    all(isinstance(item,str) for item in row[2]) for row in rows) and
                {(arity, result, tuple(formals)) for arity, result, formals in rows} == expected)

    call = plain_call(node, 'UrlEncode')
    if not call or not extension_context:
        return None
    qualifier, operand = call
    lexical, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
    name = spelling(qualifier)
    if (qualifier.type != 'identifier' or lexical is None or scoped is None or name in lexical | scoped or
            bindings.static_imports(method) or bindings.receiver(qualifier, method, owner, raw, codec, aliases) or
            not bindings.unshadowed_qualifier(owner, name, require_type_name=False) or
            bindings.value_type(qualifier, raw, codec, owner, method, aliases) != '@external::System.Web.HttpUtility' or
            not exact_group('System.Web.HttpUtility','UrlEncode',{
                (0,'#string',('#string',)), (0,'#string',('#string','System.Text.Encoding')),
                (0,'#string',('#byte[]',)), (0,'#string',('#byte[]','#int','#int'))})):
        return None
    if primitive_receiver(operand, method, owner, raw, codec, bindings, aliases, extension_context) == 'string':
        return 'string'
    if operand.type != 'conditional_access_expression':
        return None
    condition = operand.child_by_field_name('condition')
    parts = [c for c in operand.named_children if c != condition and c.type != 'comment']
    if len(parts) != 1 or parts[0].type != 'invocation_expression':
        return None
    function, args = parts[0].child_by_field_name('function'), parts[0].child_by_field_name('arguments')
    member = function.child_by_field_name('name') if function and function.type == 'member_binding_expression' else None
    if not member or spelling(member) != 'ToString' or not args or any(c.type != 'comment' for c in args.named_children):
        return None
    call = plain_call(condition, 'GetValue')
    if not call:
        return None
    receiver, value = call
    # This conditional-access shape is only legal and statically typed if
    # the reflected argument is an ordinary caller generic slot (boxing).
    if receiver.type != 'identifier' or value.type != 'identifier' or method.type != 'method_declaration':
        return None
    selector = node
    while selector and selector != method and selector.type != 'lambda_expression':
        selector = selector.parent
    if not selector or selector == method or bindings.contextual_parameters.get(selector.id) != (
            spelling(receiver), (owner, 'external::System.Reflection.PropertyInfo')):
        return None
    signature = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                                bindings=bindings, owner=owner, aliases=aliases)
    captured = spelling(value)
    scope = anonymous_shadows(value, method, raw, codec)
    if (not signature or signature.generic_arity != 1 or signature.constraints or signature.params or
            any(signature.modes) or scope is None or captured in scope or captured not in signature.names or
            signature[signature.names.index(captured)] != '~0'):
        return None
    if not exact_group('System.Reflection.PropertyInfo','GetValue',{
            (0,'#object',('#object',)), (0,'#object',('#object','#object[]')),
            (0,'#object',('#object','System.Reflection.BindingFlags','System.Reflection.Binder','#object[]','System.Globalization.CultureInfo'))}):
        return None
    obj = bindings.external_types.get('System.Object')
    member_info = bindings.external_types.get('System.Reflection.MemberInfo')
    if (not obj or obj[0] != 'class' or obj[1] or 'System.Object' in bindings.types or
            len(obj) <= 11 or obj[11].get('ToString') is None or
            obj[11]['ToString'][0] != 'string' or [tuple(s) for s in obj[11]['ToString'][1]] != [()] or
            not member_info or member_info[0] != 'class' or member_info[1][:1] != ('System.Object',) or
            'System.Reflection.MemberInfo' in bindings.types or any('GetValue' in i[2] for i in (obj,member_info))):
        return None
    return 'string'


def framework_anonymous_enumerable_call(node, operation, method, bindings, namespaces):
    """Check the exact framework operation on an IEnumerable of an anonymous shape.

    The element's nominal CLR name does not exist in source. Check the
    generic receiver definition and every visible competing signature
    instead of inventing a stand-in element type.
    """
    tick = chr(96)
    enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
    row_collection = 'System.Data.EnumerableRowCollection' + tick + '1'
    typed = 'System.Data.TypedTableBase' + tick + '1'
    parallel = 'System.Linq.ParallelQuery' + tick + '1'
    queryable = 'System.Linq.IQueryable' + tick + '1'
    immutable = 'System.Collections.Immutable.ImmutableArray' + tick + '1'
    ancestor = bindings.grouped_linq_ancestry(enumerable)
    if (not ancestor or any(bindings.external_types[name][0] != 'interface' or
                           operation in bindings.external_types[name][2] for name in ancestor) or
            ancestor != {enumerable, 'System.Collections.IEnumerable'}):
        return False
    if operation == 'Where':
        arity, result_slot, output = 1, '$0', '#bool'
    elif operation == 'Select':
        arity, result_slot, output = 2, '$1', '$1'
    else:
        return False
    fn2 = 'System.Func' + tick + '2<$0,' + output + '>'
    fn3 = 'System.Func' + tick + '3<$0,#int,' + output + '>'
    expr = 'System.Linq.Expressions.Expression' + tick + '1'
    def signature(source, result, fn):
        return arity, result + '<' + result_slot + '>', (source + '<$0>', fn)
    expected = {
        'System.Data.EnumerableRowCollectionExtensions': (signature(row_collection, row_collection, fn2),),
        'System.Data.TypedTableBaseExtensions': (signature(typed, row_collection, fn2),),
        'System.Linq.Enumerable': (signature(enumerable, enumerable, fn2), signature(enumerable, enumerable, fn3)),
        'System.Linq.ParallelEnumerable': (signature(parallel, parallel, fn2), signature(parallel, parallel, fn3)),
        'System.Linq.Queryable': (signature(queryable, queryable, expr + '<' + fn2 + '>'),
                                  signature(queryable, queryable, expr + '<' + fn3 + '>')),
        'System.Linq.ImmutableArrayExtensions': (signature(immutable, enumerable, fn2),),
    }
    candidates = bindings.framework_extension_candidates(operation, node, method, namespaces, expected)
    if not candidates or 'System.Linq.Enumerable' not in candidates:
        return False
    alternatives = {
        'System.Linq.Queryable': (queryable, 'interface'),
        'System.Linq.ParallelEnumerable': (parallel, 'class'),
        'System.Data.EnumerableRowCollectionExtensions': (row_collection, 'class'),
        'System.Data.TypedTableBaseExtensions': (typed, 'class'),
        'System.Linq.ImmutableArrayExtensions': (immutable, 'struct'),
    }
    return not any(definition in ancestor or definition in bindings.types or
                   bindings.external_types.get(definition, (None,))[0] != kind
                   for declaring, (definition, kind) in alternatives.items() if declaring in candidates)


def framework_anonymous_array_pipeline(node, properties, method, owner, raw, codec, bindings, aliases, extension_context):
    """Direct anonymous projection -> boolean Where -> interpolating Select.

    Each callback uses its own lexical parameter. Record only declared
    properties and a verified scalar extension predicate, never infer an
    anonymous declaration or callback from the property names alone.
    """
    from csharp_extension_binding import cli_extension_absent
    if not extension_context:
        return None
    extensions, namespaces = extension_context
    if (not extensions.global_scope_complete or extensions.static_import or
            not bindings.source_extension_inventory_complete):
        return None

    def outer_call(call, operation):
        access = call.parent if call else None
        outer = access.parent if access and access.type == 'member_access_expression' else None
        found = bindings.grouped_linq_call(outer, operation, 1, raw, codec)
        return (outer, found[1][0]) if found and found[0] == call else None

    def spelling(part):
        return raw[part.start_byte:part.end_byte].decode(codec).removeprefix('@') if part else None

    def read(expression, parameter):
        if not expression or expression.type != 'member_access_expression' or expression.has_error:
            return None
        receiver, member = expression.child_by_field_name('expression'), expression.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or spelling(receiver) != spelling(parameter) or not member or member.type != 'identifier':
            return None
        return next(((name, value, member) for name, value, _, _ in properties
                     if name == spelling(member) and value in PRIMITIVES), None)

    selector = node.parent
    argument = selector.parent if selector else None
    args = argument.parent if argument and argument.type == 'argument' else None
    projection = args.parent if args and args.type == 'argument_list' else None
    first = outer_call(projection, 'Where')
    if not first:
        return None
    where, test = first
    second = outer_call(where, 'Select')
    if not second or not bindings.bind_external_array_anonymous_selector(
            node, method, owner, raw, codec, aliases, namespaces):
        return None
    predicate = bindings.grouped_linq_lambda(test)
    if not predicate or not framework_anonymous_enumerable_call(where, 'Where', method, bindings, namespaces):
        return None
    parameter, body = predicate
    target = None
    direct = read(body, parameter)
    if direct and direct[1] == 'bool':
        predicate_read = direct
    elif body.type == 'invocation_expression':
        fn, args = body.child_by_field_name('function'), body.child_by_field_name('arguments')
        if not fn or fn.type != 'member_access_expression' or not args or any(c.type != 'comment' for c in args.named_children):
            return None
        member = fn.child_by_field_name('name')
        predicate_read = read(fn.child_by_field_name('expression'), parameter)
        if not member or member.type != 'identifier' or not predicate_read:
            return None
        # A complete scalar extension group with no CLR instance or
        # imported CLI extension collision. Use the normal overload resolver.
        name = spelling(member)
        kind = predicate_read[1]
        if (kind != 'string' or 'System.String' in bindings.types or 'System.Object' in bindings.types or
                not bindings.external_extension_safe((owner,'external::System.String'), name) or
                not cli_extension_absent(name, bindings, namespaces)):
            return None
        rows = [row for row in extensions.methods.get(name, ()) if row[0] in namespaces]
        if len(rows) != 1:
            return None
        signature = rows[0][10]
        if (not signature or list(signature) not in (['object'], ['string']) or signature.generic_arity or
                signature.params or any(signature.modes) or any(signature.optional)):
            return None
        selected = extensions.resolve(name, kind, 0, namespaces, [], bindings=bindings, require_applicable=True)
        if selected != rows[0][1] or extensions.scalar_returns.get(selected) != 'bool':
            return None
        target = body, member, selected
    else:
        return None
    select, selector = second
    shape = bindings.grouped_linq_lambda(selector)
    if not shape or not framework_anonymous_enumerable_call(select, 'Select', method, bindings, namespaces):
        return None
    parameter, body = shape
    if body.type != 'interpolated_string_expression' or body.has_error:
        return None
    reads = [predicate_read]
    for part in body.named_children:
        if part.type in ('interpolation_start', 'string_content'):
            continue
        if part.type != 'interpolation':
            return None
        values = [c for c in part.named_children if c.type not in ('interpolation_brace','comment')]
        item = read(values[0], parameter) if len(values) == 1 else None
        if not item:
            return None
        reads.append(item)
    return (reads, target) if len(reads) > 1 else None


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
        static = static_reflection_string_scalar(expression, method, owner, raw, codec, bindings, aliases, extension_context)
        if static:
            return static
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
