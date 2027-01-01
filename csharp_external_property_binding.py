"""Opt-in exact ordinary external property usage proof.

The caller must provide verified compiler-reference metadata and a catalog
validated against those same inputs. This module never changes V2/source edges.
"""
from csharp_receiver_binding import SCOPED_EXPRESSIONS, local_names, local_scope_ranges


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


def declared_external_receiver(node, method, owner, raw, codec, bindings, aliases):
    """Exact compile-time CLI owner from explicit ordinary lexical declarations.

    Ref/var, constructed generic, inferred/cast, captured and opaque scopes
    abstain. An exact direct source value member may supply its declared type.
    """
    if (not node or node.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS):
        return None
    current, blocks = node.parent, []
    while current and current != method:
        if current.type in SCOPE_BLOCKERS:
            return None
        if current.type == 'block':
            blocks.append(current)
        current = current.parent
    if current != method:
        return None
    if node.type == 'member_access_expression':
        expression, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not expression or expression.type != 'this' or not name or name.type != 'identifier':
            return None
        return external_owner(bindings.linq_source_member_value(node, method, owner, raw, codec, aliases), bindings)
    if node.type != 'identifier':
        return None
    name = spelling(node, raw, codec)
    if method.type in ('property_declaration', 'indexer_declaration') and name == 'value':
        return None

    def explicit_type(kind):
        if not kind or kind.type not in ('identifier', 'qualified_name', 'alias_qualified_name', 'predefined_type'):
            return None
        return external_owner(bindings.value_type(kind, raw, codec, owner, method, aliases), bindings)

    # The nearest lexical local must itself be a complete, ordinary,
    # earlier declaration; no fallback to a shadowed parameter/member.
    for block in blocks:
        entry = bindings.local_declarations(block, raw, codec).get(name)
        if not entry:
            continue
        statement, declaration, variables, _ = entry
        ranges = local_scope_ranges(method, raw, codec)
        visible = [r for r in (ranges or {}).get(name) or () if r[0] <= node.start_byte < r[1]]
        if (statement.has_error or statement.end_byte > node.start_byte or len(variables) != 1 or
                any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children) or
                visible != [(block.start_byte, block.end_byte)]):
            return None
        return explicit_type(declaration.child_by_field_name('type'))

    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and
               spelling(p.child_by_field_name('name'), raw, codec) == name] if parameters else []
    if matches:
        if len(matches) != 1:
            return None
        parameter = matches[0]
        body = method.child_by_field_name('body')
        body_names = local_names(body, raw, codec) if body else set()
        if (body_names is None or name in body_names or
                any(c.type == 'modifier' or c.type in ('ref', 'out', 'in', 'params', 'this', 'scoped')
                    for c in parameter.children)):
            return None
        return explicit_type(parameter.child_by_field_name('type'))
    # Indexer and accessor implicit declarations, local functions, patterns,
    # and unsupported local declarations must not reinterpret a source field.
    names = local_names(method, raw, codec)
    if names is None or name in names:
        return None
    return external_owner(bindings.linq_source_member_value(node, method, owner, raw, codec, aliases), bindings)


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
            external_owner('@external::' + value, bindings) != value):
        return False
    if bindings.external_types[value][0] != target.get('TypeKind'):
        return False
    # The nested TypeDef assertion must refer to a cataloged exact binary,
    # not merely a matching type spelling in reference_types().
    return any(all(reference.get(key) == target.get(key) for key in
                   ('DefiningReference', 'AssemblyIdentity', 'ModuleMvid'))
               for reference in payload.get('References', ()))


def bind_external_property(access_node, method, owner, raw, codec, bindings, aliases, catalog):
    """Return (exact catalog row, Read/Write/ReadWrite) or abstain."""
    if not access_node or access_node.type != 'member_access_expression' or access_node.has_error:
        return None
    receiver, member = access_node.child_by_field_name('expression'), access_node.child_by_field_name('name')
    if not receiver or not member or member.type != 'identifier':
        return None
    actual = declared_external_receiver(receiver, method, owner, raw, codec, bindings, aliases)
    name = spelling(member, raw, codec)
    if (not actual and name and getattr(bindings, 'external_source_class_names', None) and
            name in (getattr(catalog, 'catalog', {}).get('Hierarchy') or {}).get('Names', ())):
        from csharp_external_source_property import source_external_property_owner
        actual = source_external_property_owner(receiver, method, owner, raw, codec, bindings, aliases, name)
    if not actual or not name:
        return None
    candidates = catalog.members(actual, name)
    inherited = False
    if not candidates:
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
            row.get('IsStatic') is not False or row.get('ParameterTypes') != [] or
            not exact_catalog_return_type(row, bindings, catalog) or
            type(row.get('MetadataToken')) is not int or row['MetadataToken'] >> 24 != 0x17 or
            type(row.get('GetterMetadataToken')) is not int or row['GetterMetadataToken'] >> 24 != 6):
        return None
    operation = external_property_operation(access_node, method, raw, codec)
    if not operation:
        return None
    if operation in ('Write', 'ReadWrite') and (
            row.get('SetterIsPublic') is not True or type(row.get('SetterMetadataToken')) is not int or
            row['SetterMetadataToken'] >> 24 != 6):
        return None
    return row, operation
