"""Opt-in exact ordinary external property usage proof.

The caller must provide verified compiler-reference metadata and a catalog
validated against those same inputs. This module never changes V2/source edges.
"""
from csharp_receiver_binding import SCOPED_EXPRESSIONS, local_names, local_scope_ranges, scope_shadows
from csharp_external_catalog import NESTED_OWNER


INTRINSIC = {
    'bool': 'System.Boolean', 'char': 'System.Char', 'sbyte': 'System.SByte',
    'byte': 'System.Byte', 'short': 'System.Int16', 'ushort': 'System.UInt16',
    'int': 'System.Int32', 'uint': 'System.UInt32', 'long': 'System.Int64',
    'ulong': 'System.UInt64', 'float': 'System.Single', 'double': 'System.Double',
    'string': 'System.String', 'object': 'System.Object', 'nint': 'System.IntPtr',
    'nuint': 'System.UIntPtr', 'decimal': 'System.Decimal',
}
CATALOG_SCALAR = set(INTRINSIC.values()) - {'System.Decimal'}
METHOD_KINDS = ('method_declaration', 'constructor_declaration', 'property_declaration',
                'indexer_declaration')
SCOPE_BLOCKERS = SCOPED_EXPRESSIONS | {'switch_section', 'deconstruction_assignment', 'unsafe_statement'}


def spelling(node, raw, codec):
    return raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@') if node else None


def external_owner(value, bindings):
    if value in INTRINSIC:
        name = INTRINSIC[value]
    elif isinstance(value, str) and value.startswith('@external::'):
        name = value[11:]
    else:
        return None
    if not name or any(c in name for c in '<!~?[`+') or name in bindings.types:
        return None
    info = bindings.external_types.get(name)
    if not info or info[0] not in ('class', 'struct', 'interface'):
        return None
    return name


def ordinary_outer_loop_receiver(loop, node, raw, codec):
    """Permit existing lexical proofs through ordinary non-shadowing loop bodies.

    The loop itself never supplies a receiver. A loop-declared variable is
    delegated to its own exact proof, and unknown header scopes abstain.
    """
    if loop.type not in ('for_statement', 'foreach_statement') or loop.has_error:
        return False
    body = loop.child_by_field_name('body')
    if not body or not body.start_byte <= node.start_byte < body.end_byte:
        return False
    if node.type == 'identifier':
        name = spelling(node, raw, codec)
    elif node.type == 'member_access_expression':
        expression, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not expression or expression.type != 'this' or not member or member.type != 'identifier':
            return False
        name = spelling(member, raw, codec)
    else:
        return False
    if not name or not name.isidentifier() or scope_shadows(loop, name, raw, codec) is not False:
        return False
    pending = [child for child in loop.named_children if child != body]
    while pending:
        item = pending.pop()
        if item.type == 'identifier' and not spelling(item, raw, codec).isidentifier():
            return False
        pending.extend(item.named_children)
    if loop.type == 'foreach_statement':
        variable = loop.child_by_field_name('left')
        kind = loop.child_by_field_name('type')
        if (not variable or variable.type != 'identifier' or not kind or
                kind.type not in ('implicit_type','identifier','qualified_name','alias_qualified_name','predefined_type') or
                not spelling(variable, raw, codec).isidentifier() or
                any(c.type in ('await', 'ref', 'readonly') for c in loop.children) or
                spelling(variable, raw, codec) == name):
            return False
    return True


def ordinary_extension_parameter(parameter, method, owner, raw, codec, parameters, bindings):
    """The by-value `this` modifier does not alter its explicit lexical type."""
    modifiers = [spelling(c, raw, codec) for c in parameter.children if c.type == 'modifier']
    if modifiers != ['this'] or any(c.type in ('ref','out','in','params','this','scoped') for c in parameter.children):
        return False
    first = next((c for c in parameters.named_children if c.type == 'parameter'), None)
    container = method.parent.parent if method.parent and method.parent.type == 'declaration_list' else None
    if (first != parameter or method.type != 'method_declaration' or
            not any(c.type == 'modifier' and spelling(c,raw,codec) == 'static' for c in method.children) or
            not container or container.type != 'class_declaration' or container.has_error or
            owner not in bindings.classes or owner in bindings.external_types or '+' in owner or
            bindings.type_parameters.get(owner) or
            not any(c.type == 'modifier' and spelling(c,raw,codec) == 'static' for c in container.children)):
        return False
    return True


def static_field_lambda_receiver(node, field, owner, raw, codec, bindings, aliases):
    """Exact lexical parameter of a proved static field's static delegate lambda.

    Reuse the declaration/Dictionary initializer/Action slot proof used by
    the source engine; only this lambda's own identifier parameters qualify.
    Captured expressions, nested callbacks and opaque local scopes abstain.
    """
    if (not node or node.type != 'identifier' or not field or field.type != 'variable_declarator' or
            field.has_error or not field.parent or field.parent.type != 'variable_declaration' or
            not field.parent.parent or field.parent.parent.type != 'field_declaration' or
            not any(c.type == 'modifier' and spelling(c,raw,codec) == 'static' for c in field.parent.parent.children)):
        return None
    name = spelling(node,raw,codec)
    if not name or not name.isidentifier() or name == '_':
        return None
    current = node.parent
    while current and current != field:
        if current.type == 'lambda_expression':
            body = current.child_by_field_name('body')
            if (current.has_error or not body or not body.start_byte <= node.start_byte < body.end_byte or
                    not any(c.type == 'modifier' and spelling(c,raw,codec) == 'static' for c in current.children)):
                return None
            shadows = local_names(body,raw,codec)
            if shadows is None or name in shadows:
                return None
            parameters = bindings.field_lambda_context(node,field,owner,raw,codec,aliases)
            reference = parameters.get(name) if parameters is not None else None
            if not reference or reference[0] != owner or not isinstance(reference[1],str):
                return None
            slot = reference[1]
            value = slot[1:] if slot.startswith('#') else '@'+slot if slot.startswith('external::') else None
            return external_owner(value,bindings)
        if current.type in SCOPE_BLOCKERS:
            if not ordinary_outer_loop_receiver(current,node,raw,codec):
                return None
        if current.type in ('initializer_expression','with_expression','anonymous_object_creation_expression'):
            return None
        current = current.parent
    return None


def declared_external_receiver(node, method, owner, raw, codec, bindings, aliases, allow_inferred=True,
                               allow_small_integral=False):
    """Exact compile-time CLI owner from explicit ordinary lexical declarations.

    Ref, constructed generic, arbitrary inferred/cast, captured and opaque scopes
    abstain. An exact direct source value member may supply its declared type.
    """
    if method and method.type == 'variable_declarator':
        return static_field_lambda_receiver(node,method,owner,raw,codec,bindings,aliases)
    local_function = bool(method and method.type == 'local_function_statement')
    if (not node or node.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS and not local_function):
        return None
    if local_function:
        # An ordinary local function owns its explicitly declared parameters
        # and block locals. Do not infer captured outer storage, this/source
        # member values or an unproved local function call result.
        if not method.parent or method.parent.type != 'block' or node.type != 'identifier':
            return None
        allow_inferred = False
    current, blocks = node.parent, []
    checked_using = False
    while current and current != method:
        if current.type in SCOPE_BLOCKERS:
            if not checked_using and node.type == 'identifier' and current.type in ('using_statement','foreach_statement','for_statement'):
                checked_using = True
                using = current
                while using and using != method and using.type != 'using_statement':
                    using = using.parent
                if using and using.type == 'using_statement':
                    from csharp_external_using_receiver import exact_using_resource
                    selected = exact_using_resource(node,method,owner,raw,codec,bindings,aliases)
                    if selected:
                        return selected
            if current.type == 'foreach_statement' and node.type == 'identifier':
                from csharp_external_foreach_receiver import exact_explicit_foreach_value, exact_foreach_value
                element=exact_explicit_foreach_value(node,method,owner,raw,codec,bindings,aliases)
                if not element and allow_inferred:
                    element=exact_foreach_value(node,method,owner,raw,codec,bindings,aliases)
                selected=external_owner(element,bindings)
                if selected:
                    return selected
            if not ordinary_outer_loop_receiver(current, node, raw, codec):
                if current.type != 'foreach_statement' or node.type != 'identifier':
                    return None
                # Collection expression precedes the iteration variable's
                # ordinary scope. Reuse the narrow non-shadowing proof.
                from csharp_external_using_receiver import ordinary_foreach_collection
                if not ordinary_foreach_collection(current,node,spelling(node,raw,codec),raw,codec):
                    return None
        if current.type == 'block':
            blocks.append(current)
        current = current.parent
    if current != method:
        return None
    if node.type == 'invocation_expression':
        from csharp_external_source_call import source_call_result
        return external_owner(source_call_result(node,method,owner,raw,codec,bindings,aliases),bindings)
    if node.type == 'member_access_expression':
        expression, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not expression or not name or name.type != 'identifier':
            return None
        if expression.type == 'this':
            return external_owner(bindings.linq_source_member_value(node, method, owner, raw, codec, aliases), bindings)
        declared_names = getattr(bindings, 'external_source_value_names', None)
        if (expression.type in ('identifier', 'member_access_expression') and
                (declared_names is None or spelling(name, raw, codec) in declared_names)):
            from csharp_external_source_property import source_external_property_owner
            return source_external_property_owner(expression, method, owner, raw, codec, bindings, aliases,
                                                   spelling(name, raw, codec), allow_inferred=False,
                                                   return_declared_value=True)
        return None
    if node.type != 'identifier':
        return None
    name = spelling(node, raw, codec)
    if method.type in ('property_declaration', 'indexer_declaration') and name == 'value':
        return None

    def explicit_type(kind):
        if not kind or kind.type not in ('identifier', 'qualified_name', 'alias_qualified_name', 'predefined_type'):
            return None
        if allow_small_integral and kind.type == 'predefined_type':
            keyword = spelling(kind, raw, codec)
            if keyword in ('byte','sbyte','short','ushort'):
                return external_owner(keyword, bindings)
        return external_owner(bindings.value_type(kind, raw, codec, owner, method, aliases), bindings)

    # The nearest lexical local must itself be a complete, ordinary,
    # earlier declaration; no fallback to a shadowed parameter/member.
    for block in blocks:
        entry = bindings.local_declarations(block, raw, codec).get(name)
        if not entry:
            continue
        statement, declaration, variables, variable = entry
        ranges = local_scope_ranges(method, raw, codec)
        visible = [r for r in (ranges or {}).get(name) or () if r[0] <= node.start_byte < r[1]]
        if (statement.has_error or statement.end_byte > node.start_byte or len(variables) != 1 or
                any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children) or
                visible != [(block.start_byte, block.end_byte)]):
            return None
        kind = declaration.child_by_field_name('type')
        if allow_inferred and kind and kind.type == 'implicit_type':
            from csharp_external_var_receiver import inferred_local_initializer, explicit_creation_type
            initializer = inferred_local_initializer(node, method, statement, declaration, variable,
                                                     raw, codec, bindings, aliases)
            creation = explicit_creation_type(initializer)
            if creation:
                return explicit_type(creation)
            if initializer and initializer.type in ('identifier', 'member_access_expression', 'invocation_expression'):
                # One hop only, through existing explicit lexical/source value
                # proof at the initializer's own location.
                return declared_external_receiver(initializer, method, owner, raw, codec,
                                                  bindings, aliases, allow_inferred=False)
            return None
        return explicit_type(kind)

    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and
               spelling(p.child_by_field_name('name'), raw, codec) == name] if parameters else []
    if matches:
        if len(matches) != 1:
            return None
        parameter = matches[0]
        body = method.child_by_field_name('body')
        body_names = local_names(body, raw, codec) if body else set()
        blocked_modifier = any(c.type == 'modifier' or c.type in ('ref', 'out', 'in', 'params', 'this', 'scoped')
                               for c in parameter.children)
        if (body_names is None or name in body_names or
                blocked_modifier and not ordinary_extension_parameter(parameter,method,owner,raw,codec,parameters,bindings)):
            return None
        return explicit_type(parameter.child_by_field_name('type'))
    # A local function may capture the containing method's names. Only its
    # own declaration proofs above are admitted; never guess a source field.
    if local_function:
        return None
    # Indexer and accessor implicit declarations, local functions, patterns,
    # and unsupported local declarations must not reinterpret a source field.
    names = local_names(method, raw, codec)
    if names is None:
        return None
    if name in names:
        # Reuse the existing definitely-positive declaration pattern proof.
        # The outer scope walk already rejects anonymous/captured scopes.
        # Do not guess an opaque local or alter the assigned-pattern state
        # of the source-reference engine.
        marker=(node.id,method.id)
        assigned=marker in bindings.assigned_pattern_receivers
        kind=bindings.positive_pattern_kind(node,method,raw,codec)
        if marker in bindings.assigned_pattern_receivers:
            if not assigned:
                bindings.assigned_pattern_receivers.discard(marker)
            return None
        return explicit_type(kind) if kind else None
    return external_owner(bindings.linq_source_member_value(node, method, owner, raw, codec, aliases), bindings)


def ordinary_index_key_path(node,left):
    """Prove a read-only direct getter path into one ordinary index key.

    Preserve the former receiver-chain rule. A by-value scalar key is read
    even when the indexer is the assignment target; never treat invocation
    arguments, ref/out, assignments, mutating unary or opaque paths as keys.
    """
    cursor=node
    keyed=False
    concat=False
    while cursor != left:
        outer=cursor.parent
        if not outer:
            return None
        if (outer.type in ('member_access_expression','element_access_expression') and
                outer.child_by_field_name('expression')==cursor):
            cursor=outer
            continue
        if not keyed and outer.type=='binary_expression':
            op=outer.child_by_field_name('operator')
            if (not op or op.type!='+' or cursor not in
                    (outer.child_by_field_name('left'),outer.child_by_field_name('right'))):
                return None
            concat=True
            cursor=outer
            continue
        if not keyed and outer.type=='argument':
            values=[c for c in outer.children if c.type!='comment']
            subscript=outer.parent
            indexer=subscript.parent if subscript else None
            if (values!=[cursor] or not subscript or subscript.type!='bracketed_argument_list' or
                    not indexer or indexer.type!='element_access_expression' or
                    indexer.child_by_field_name('subscript')!=subscript):
                return None
            keyed=True
            cursor=indexer
            continue
        return None
    return 'key' if keyed else None if concat else 'receiver'


def external_property_operation(node, method, raw, codec):
    """Classify a direct ordinary property occurrence, not a guessed lvalue."""
    parent = node.parent
    if not parent or node.has_error:
        return None
    current = parent
    while current and current != method:
        if current.type in ('conditional_access_expression', 'member_binding_expression',
                            'nameof_expression', 'typeof_expression', 'sizeof_expression',
                            'ref_expression', 'tuple_expression', 'declaration_expression',
                            'declaration_pattern', 'recursive_pattern'):
            return None
        if current.type == 'argument' and any(c.type in ('ref', 'out', 'in') for c in current.children):
            return None
        if current.type == 'invocation_expression':
            fn = current.child_by_field_name('function')
            if fn == node or fn and fn.type == 'identifier' and spelling(fn, raw, codec) == 'nameof':
                return None
        if current.type == 'assignment_expression':
            left = current.child_by_field_name('left')
            if left and left != node and left.start_byte <= node.start_byte < left.end_byte:
                # A property used solely as the receiver of an ordinary
                # member/indexer receiver chain on the left is a getter read.
                # A direct by-value index key is likewise a read. All
                # other argument/cast/opaque lvalue paths still abstain.
                if not ordinary_index_key_path(node,left):
                    return None
        current = current.parent
    if current != method:
        return None
    if parent.type == 'assignment_expression' and parent.child_by_field_name('left') == node:
        operator = next((c.type for c in parent.children if not c.is_named and c.type.endswith('=')), None)
        if operator == '=':
            return 'Write'
        if operator in ('+=', '-=', '*=', '/=', '%=', '&=', '|=', '^=', '<<=', '>>=', '>>>='):
            return 'ReadWrite'
        return None  # coalesce assignments and unsupported operator roles
    if parent.type in ('postfix_unary_expression', 'prefix_unary_expression') and any(
            c.type in ('++', '--') for c in parent.children):
        values = [c for c in parent.named_children if c.type != 'comment']
        return 'ReadWrite' if values == [node] else None
    if parent.type == 'parenthesized_expression':
        # The old structural classifier cannot distinguish a parenthesized
        # lvalue without following its parent expression.
        return None
    return 'Read'


def exact_catalog_return_type(row, bindings, catalog):
    """Accept intrinsic results or explicitly opted-in exact nominal catalog types."""
    value = row.get('ReturnType')
    if not isinstance(value, str):
        return False
    if value in CATALOG_SCALAR:
        return 'ReturnTypeIdentity' not in row
    target = row.get('ReturnTypeIdentity')
    payload = getattr(catalog, 'catalog', None)
    if (not isinstance(target, dict) or not isinstance(payload, dict) or
            payload.get('NominalProperties') is not True or target.get('MetadataOwner') != value or
            target.get('Attribution') != 'exact' or type(target.get('MetadataToken')) is not int or
            target['MetadataToken'] >> 24 != 2 or not target['MetadataToken'] & 0xffffff or
            (not NESTED_OWNER.fullmatch(value) and external_owner('@external::' + value, bindings) != value)):
        return False
    if NESTED_OWNER.fullmatch(value):
        parents = target.get('EnclosingTypeTokens')
        if (target.get('TypeKind') != 'class' or not isinstance(parents, list) or
                len(parents) != value.count('+') or
                any(type(token) is not int or token >> 24 != 2 or not token & 0xffffff for token in parents) or
                len(set(parents + [target['MetadataToken']])) != len(parents)+1 or
                any(name in bindings.types for name in (value, value.replace('+','.'),value.split('+')[0]))):
            return False
    else:
        info = bindings.external_types[value]
        if (info[0] != target.get('TypeKind') and
                not (target.get('TypeKind') == 'enum' and info[0] == 'struct' and info[1] == ('System.Enum',))):
            return False
    # The nested TypeDef assertion must refer to a cataloged exact binary,
    # not merely a matching type spelling in reference_types().
    return any(all(reference.get(key) == target.get(key) for key in
                   ('DefiningReference', 'AssemblyIdentity', 'ModuleMvid'))
               for reference in payload.get('References', ()))


def selected_external_receiver(node, method, owner, raw, codec, bindings, aliases, catalog, depth):
    """An exact nominal TypeDef from a proved ordinary getter or indexer read."""
    if depth >= 16 or not node:
        return None
    if node.type == 'identifier':
        from csharp_external_var_receiver import selected_initializer_receiver
        identity=selected_initializer_receiver(node,method,owner,raw,codec,bindings,aliases,catalog,depth)
        if identity:
            return identity
        from csharp_external_implicit_property import bind_implicit_external_property
        previous=bind_implicit_external_property(node,method,owner,raw,codec,bindings,aliases,catalog)
    elif node.type == 'member_access_expression':
        previous = bind_external_property(node, method, owner, raw, codec, bindings, aliases, catalog, depth)
    elif node.type == 'element_access_expression':
        from csharp_external_indexer_binding import bind_external_indexer
        previous = bind_external_indexer(node, method, owner, raw, codec, bindings, aliases, catalog, depth)
    else:
        return None
    if not previous or previous[1] != 'Read':
        return None
    identity = previous[0].get('ReturnTypeIdentity')
    if isinstance(identity, dict) and identity.get('TypeKind') in ('class', 'struct', 'interface'):
        return identity
    return None


def exact_receiver_reference(row, identity):
    """A direct selected property/indexer belongs to the preceding exact TypeDef."""
    return (all(row.get(key) == identity.get(key) for key in
                ('AssemblyIdentity', 'ModuleMvid', 'DefiningReference', 'MetadataOwner')) and
            (not NESTED_OWNER.fullmatch(identity['MetadataOwner']) or
             row.get('DeclaringNestedTypeToken') == identity['MetadataToken'] and
             row.get('EnclosingTypeTokens') == identity.get('EnclosingTypeTokens')))


def bind_external_property(access_node, method, owner, raw, codec, bindings, aliases, catalog, _depth=0):
    """Return (exact catalog row, Read/Write/ReadWrite) or abstain."""
    if _depth >= 16 or not access_node or access_node.has_error:
        return None
    if access_node.type == 'identifier':
        from csharp_external_implicit_property import bind_implicit_external_property
        return bind_implicit_external_property(access_node,method,owner,raw,codec,bindings,aliases,catalog)
    if access_node.type != 'member_access_expression':
        return None
    receiver, member = access_node.child_by_field_name('expression'), access_node.child_by_field_name('name')
    if not receiver or not member or member.type != 'identifier':
        return None
    actual = declared_external_receiver(receiver, method, owner, raw, codec, bindings, aliases)
    name = spelling(member, raw, codec)
    if not actual and name in ('Length','LongLength','Rank') and catalog.members('System.Array',name):
        from csharp_external_array_property import declared_array_receiver
        actual=declared_array_receiver(receiver,method,owner,raw,codec,bindings,aliases)
    if (not actual and name and getattr(bindings, 'external_source_class_names', None) and
            name in (getattr(catalog, 'catalog', {}).get('Hierarchy') or {}).get('Names', ())):
        from csharp_external_source_property import source_external_property_owner
        actual = source_external_property_owner(receiver, method, owner, raw, codec, bindings, aliases, name,
                                               allow_outer_loop=True, allow_foreach_header=True)
    receiver_identity = None
    if not actual:
        receiver_identity = selected_external_receiver(receiver, method, owner, raw, codec,
                                                       bindings, aliases, catalog, _depth+1)
        if receiver_identity:
            actual = receiver_identity['MetadataOwner']
    scalar_names=getattr(catalog,'scalar_receiver_names',None)
    if (not actual and (scalar_names is None or name in scalar_names['Property']) and
            receiver.type in ('invocation_expression','member_access_expression','element_access_expression',
                              'parenthesized_expression','string_literal','verbatim_string_literal','raw_string_literal')):
        from csharp_external_scalar_expression import scalar_expression_owner
        actual=scalar_expression_owner(receiver,method,owner,raw,codec,bindings,aliases,catalog,_depth+1)
    static = False
    static_names = getattr(catalog, 'static_property_names', None)
    if not actual and name and (static_names is None or name in static_names):
        # Reuse the invocation binder's exact type qualifier proof. Do not
        # interpret an instance/selected receiver as a static property owner.
        from csharp_external_method_binding import static_external_qualifier
        current = receiver.parent
        while current and current != method and current.type not in SCOPE_BLOCKERS:
            current = current.parent
        if current == method and method is not None:
            actual = static_external_qualifier(receiver, method, owner, raw, codec, bindings, aliases, catalog)
            static = actual is not None
    if not actual or not name:
        return None
    candidates = catalog.members(actual, name)
    inherited = False
    if not candidates:
        if static:
            return None  # No inferred inherited static declaration.
        # Only a separate opt-in exact assembly-scoped class hierarchy
        # can prove the absence of a nearer declaration. An unknown
        # direct group or unverified base path must never be guessed.
        resolver = getattr(catalog, 'inherited_property', None)
        row = resolver(actual, name, bindings.types) if resolver else None
        if row is None:
            return None
        inherited = True
    elif len(candidates) == 1:
        row = candidates[0]
    else:
        return None
    if (not inherited and row.get('MetadataOwner') != actual or row.get('MetadataName') != name or
            row.get('Kind') != 'Property' or row.get('Attribution') != 'exact' or
            row.get('IsStatic') is not static or row.get('ParameterTypes') != [] or
            not exact_catalog_return_type(row, bindings, catalog) or
            type(row.get('MetadataToken')) is not int or row['MetadataToken'] >> 24 != 0x17 or
            type(row.get('GetterMetadataToken')) is not int or row['GetterMetadataToken'] >> 24 != 6):
        return None
    if receiver_identity is not None:
        # A selected direct property must physically belong to the exact
        # TypeDef returned by the previous getter. Inherited chain edges
        # need an independently verified receiver-root identity as well.
        if inherited:
            root = (getattr(catalog, 'catalog', {}).get('Hierarchy') or {}).get('Owners', {}).get(actual)
            if (not root or root.get('AssemblyIdentity') != receiver_identity['AssemblyIdentity'] or
                    root.get('ModuleMvid') != receiver_identity['ModuleMvid'] or
                    root.get('ReferenceSha256') != receiver_identity['DefiningReference']['Sha256'] or
                    NESTED_OWNER.fullmatch(actual) and (
                        root.get('DeclaringNestedTypeToken') != receiver_identity['MetadataToken'] or
                        root.get('EnclosingTypeTokens') != receiver_identity.get('EnclosingTypeTokens'))):
                return None
        elif not exact_receiver_reference(row, receiver_identity):
            return None
    operation = external_property_operation(access_node, method, raw, codec)
    if operation is None and actual=='System.Array' and name in ('Length','LongLength','Rank') and row.get('SetterIsPublic') is None:
        from csharp_external_array_property import array_index_key_read
        if array_index_key_read(access_node,method,raw,codec):
            operation='Read'
    if not operation or static and operation != 'Read':
        return None
    if operation in ('Write', 'ReadWrite') and (
            receiver_identity is not None and receiver_identity['TypeKind'] not in ('class', 'interface') or
            row.get('SetterIsPublic') is not True or type(row.get('SetterMetadataToken')) is not int or
            row['SetterMetadataToken'] >> 24 != 6):
        return None
    return row, operation
