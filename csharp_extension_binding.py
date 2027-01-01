"""Restricted source extension candidates for string and object receivers."""
import re
from csharp_method_candidates import SCALAR_TYPES, scalar_best

# System.String public members, .NET 9 API surface. Static members are also excluded.
# https://learn.microsoft.com/en-us/dotnet/api/system.string?view=net-9.0
STRING_MEMBERS = set("""
Empty Chars Length Clone Compare CompareOrdinal CompareTo Concat Contains Copy CopyTo Create
EndsWith EnumerateRunes Equals Format GetEnumerator GetHashCode GetPinnableReference GetType
GetTypeCode IndexOf IndexOfAny Insert Intern IsInterned IsNormalized IsNullOrEmpty IsNullOrWhiteSpace
Join LastIndexOf LastIndexOfAny MemberwiseClone Normalize PadLeft PadRight Remove Replace
ReplaceLineEndings Split StartsWith Substring ToCharArray ToLower ToLowerInvariant ToLowerOrdinal
ToString ToUpper ToUpperInvariant ToUpperOrdinal Trim TrimEnd TrimStart TryCopyTo Finalize
""".split())
STRING_RESULT_ARGUMENTS = {
    'Trim': {()},
    'ToLower': {()}, 'ToLowerInvariant': {()},
    'ToUpper': {()}, 'ToUpperInvariant': {()},
    'Substring': {('int',), ('int', 'int')},
    'Replace': {('string', 'string'), ('char', 'char')},
}
ARRAY_MEMBERS = set('Length LongLength Rank IsReadOnly IsFixedSize IsSynchronized SyncRoot Clone CopyTo GetEnumerator GetLength GetLongLength GetLowerBound GetUpperBound GetValue SetValue Initialize'.split())
OBJECT_MEMBERS = set('Equals GetHashCode GetType ToString MemberwiseClone Finalize ReferenceEquals'.split())
SCALAR_MEMBERS = OBJECT_MEMBERS | set('CompareTo GetTypeCode TryFormat'.split())
PRIMITIVES = SCALAR_TYPES | {'object'}
EXTERNAL_PRIMITIVES = {
    '@external::System.Object': 'object', '@external::System.String': 'string',
    '@external::System.Boolean': 'bool', '@external::System.Char': 'char',
    '@external::System.Int32': 'int', '@external::System.Int64': 'long',
    '@external::System.Single': 'float', '@external::System.Double': 'double',
    '@external::System.Decimal': 'decimal',
}
STRING_SEQUENCE = '@external::System.Collections.Generic.IEnumerable`1<#string>'


def nullable_primitive_type(value):
    return bool(value and value.endswith('?') and value[:-1] in SCALAR_TYPES - {'string'})


def nullable_value_type(value, bindings):
    return nullable_primitive_type(value) or bool(bindings and bindings.external_nullable_underlying(value))


def nullable_receiver(node, method, owner, raw, codec, bindings, aliases):
    """Retain an exact nullable receiver rather than its underlying value."""
    if node.type == 'identifier':
        root = bindings.receiver(node, method, owner, raw, codec, aliases)
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if reference:
            value = reference[1][1:] if reference[1].startswith('#') else '@' + reference[1]
            return value if nullable_value_type(value, bindings) else None
    if node.type in ('identifier', 'member_access_expression'):
        value = bindings.linq_source_member_value(node, method, owner, raw, codec, aliases)
        return value if nullable_value_type(value, bindings) else None
    return None


def incompatible_string_sequence(source, target, bindings=None):
    # String implements IEnumerable<char>, which cannot vary to IEnumerable<string>.
    # A verified nominal HashSet<string> is also unrelated to sealed string.
    return ((source, target) in (('string', STRING_SEQUENCE), (STRING_SEQUENCE, 'string')) or
            target == 'string' and bindings and (bindings.string_collection_enumerable(source) or
                                                source == 'string[]' and bindings.string_vector_sequence_conversion()))


def namespace_import(spelling):
    match = re.fullmatch(r'(?:global\s+)?using\s+(?:global::)?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
    return match[1] if match else None


def nested_static_extension_import(spelling, namespace, bindings):
    """Prove a static import contributes no extension methods."""
    match = re.fullmatch(r'(?:global\s+)?using\s+static\s+((?:global::)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\s*;',
                         spelling)
    if not match:
        return False
    target = match[1]
    if namespace and not target.startswith('global::'):
        return False  # Relative type/alias lookup requires additional evidence.
    qualified = target.removeprefix('global::')
    source = bindings.qualified_types.get(qualified, set())
    if qualified in bindings.external_types or qualified in bindings.namespaces:
        return False
    parent, _, child = qualified.rpartition('.')
    info = bindings.external_types.get(parent)
    external = bool(info and len(info) > 15 and child in info[15] and parent not in bindings.qualified_types)
    if external:
        return not source
    if len(source) != 1:
        return False
    owner = next(iter(source))
    if '+' in owner:
        return True
    # A root/global-qualified static import of a uniquely resolved source
    # class contributes no extension candidates when its complete source-only
    # declaration ancestry proves there are none. Keep unknown, generic,
    # incomplete and external base types opaque.
    extensions = bindings.extension_bindings
    if (owner != qualified or not bindings.source_extension_inventory_complete or extensions is None):
        return False
    seen = set()
    while owner:
        if (owner in seen or owner not in bindings.classes or owner in bindings.external_types or
                owner in bindings.incomplete_type_bases or bindings.type_parameters.get(owner) or
                owner in extensions.extension_declaring_types):
            return False
        seen.add(owner)
        if owner not in bindings.base_types:
            return True
        reference = bindings.bases.get(owner)
        owner = bindings.resolve(reference, base=True) if reference else None
    return False


def lexical_extension_namespace(spelling, namespace, bindings):
    """Resolve a namespace-local using relative to the nearest visible namespace."""
    imported = namespace_import(spelling)
    if not imported:
        return None
    if not namespace or re.match(r'(?:global\s+)?using\s+global::', spelling):
        return imported
    first = imported.split('.', 1)[0]
    while True:
        prefix = namespace + '.' if namespace else ''
        head, full = prefix + first, prefix + imported
        if head in bindings.qualified_types or head in bindings.external_types:
            return None
        if head in bindings.namespaces:
            return full if full in bindings.namespaces else None
        if not namespace:
            return None
        namespace = namespace.rpartition('.')[0]


def scoped_visible_namespaces(owner, root, raw, codec, global_imports, bindings, context):
    """Collect imports from the actual containing namespace declarations only."""
    if owner.startswith('file:'):
        return None
    namespace = owner.split('+', 1)[0].rpartition('.')[0]
    visible = {''} | global_imports
    prefix = namespace
    while prefix:
        visible.add(prefix)
        prefix = prefix.rpartition('.')[0]
    scopes, current = [], context
    while current and current != root:
        if current.type in ('namespace_declaration', 'file_scoped_namespace_declaration'):
            scopes.append(current)
        current = current.parent
    prefix = ''
    lexical = [('', root)]
    for declaration in reversed(scopes):
        name = declaration.child_by_field_name('name')
        if not name:
            return None
        part = raw[name.start_byte:name.end_byte].decode(codec)
        prefix = prefix + '.' + part if prefix else part
        body = declaration.child_by_field_name('body') if declaration.type == 'namespace_declaration' else declaration
        if not body:
            return None
        lexical.append((prefix, body))
    if prefix != namespace:
        return None
    aliases = set(bindings.global_aliases)
    for namespace, scope in lexical:
        for node in scope.named_children:
            if node.type == 'using_directive' and (name := node.child_by_field_name('name')):
                aliases.add(raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))
        for node in scope.named_children:
            if node.type != 'using_directive' or node.child_by_field_name('name') is not None:
                continue
            spelling = raw[node.start_byte:node.end_byte].decode(codec)
            named = re.match(r'(?:global\s+)?using\s+(?:static\s+)?([A-Za-z_]\w*)[.;\s]', spelling)
            if named and named[1] in aliases:
                return None
            if re.match(r'(?:global\s+)?using\s+static\b', spelling):
                if not nested_static_extension_import(spelling, namespace, bindings):
                    return None
                continue
            imported = lexical_extension_namespace(spelling, namespace, bindings)
            if not imported:
                return None
            visible.add(imported)
    return visible


def visible_namespaces(owner, root, raw, codec, global_imports, bindings=None, context=None):
    if bindings is not None and context is not None:
        return scoped_visible_namespaces(owner, root, raw, codec, global_imports, bindings, context)
    if owner.startswith('file:'):
        return None
    # Nested/generic callers share the lexical namespace of their top-level
    # containing type. Their receiver's type and local shadow proof are
    # handled independently; neither changes extension import visibility.
    namespace = owner.split('+', 1)[0].rpartition('.')[0]
    visible = {''} | global_imports
    while namespace:
        visible.add(namespace)
        namespace = namespace.rpartition('.')[0]
    file_namespace = next((n.start_byte for n in root.named_children
                           if n.type == 'file_scoped_namespace_declaration'), None)
    pending = list(root.named_children)
    while pending:
        node = pending.pop()
        if node.type in ('namespace_declaration', 'declaration_list'):
            pending.extend(node.named_children)
        if node.type == 'using_directive':
            # A using alias introduces a type/namespace alias, not an
            # extension import. Its lexical type resolution is handled
            # separately; do not reject otherwise visible extension scopes.
            if node.child_by_field_name('name') is not None:
                continue
            spelling = raw[node.start_byte:node.end_byte].decode(codec)
            if (node.parent != root or file_namespace is not None and node.start_byte > file_namespace or
                    re.match(r'(?:global\s+)?using\s+static\b', spelling)):
                return None
            imported = namespace_import(spelling)
            if imported:
                visible.add(imported)
    return visible


def cli_extension_absent(name, bindings, namespaces=None):
    """Exclude external extension names globally or by complete lexical scope.

    Slot 22 is the original complete global name inventory. Slot 26 is
    optional and may be used only for a globally colliding name when every
    declaring namespace for that name and the current lexical import
    scope are known. Unrelated names may have an uncertain owner.
    """
    obj = bindings.external_types.get('System.Object')
    if not obj or len(obj) <= 22 or not isinstance(obj[22], (tuple, list, set, frozenset)):
        return False
    if name not in obj[22]:
        return True
    extensions = bindings.extension_bindings
    if (not isinstance(namespaces, (set, frozenset)) or '' not in namespaces or
            any(not isinstance(namespace, str) or namespace and
                not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', namespace) for namespace in namespaces) or
            not bindings.source_extension_inventory_complete or len(obj) <= 26 or
            extensions and (extensions.static_import or not extensions.global_scope_complete or
                any(imported.split('.')[0] in bindings.global_aliases for imported in extensions.imports))):
        return False
    from csharp_assembly_types import valid_extension_namespace
    inventory = obj[26]
    if (not isinstance(inventory, dict) or set(inventory) != set(obj[22]) or
            any(origins is not None and (not isinstance(origins, (tuple, list)) or not origins or
                any(not valid_extension_namespace(namespace) for namespace in origins) or
                len(set(origins)) != len(origins)) for origins in inventory.values())):
        return False
    # A known extension name with an uncertain owner is a blocker only
    # for that name. Global structural uncertainty remains slot26=None.
    origins = inventory[name]
    return origins is not None and namespaces.isdisjoint(origins)


class ExtensionBindings:
    def __init__(self):
        self.imports = set()
        self.static_import = False
        self.global_scope_complete = True
        self.methods = {}
        self.extension_declaring_types = set()
        self.array_shapes = {}
        self.enumerable_actions = set()
        self.hashset_actions = set()
        self.dictionary_projection_actions = {}
        self.closed_dictionary_signatures = {}
        self.open_dictionary_pair_receivers = set()
        self.concurrent_bag_sequence_shapes = {}
        self.scalar_returns = {}
        self.nominal_returns = {}
        self.array_returns = {}
        self.array_zero_receivers = {}
        self.byte_vector_returns = set()
        self.object_byte_vector_returns = set()
        self.private_byte_vector_zero = set()
        self.private_float_range = set()
        self.func_selector_shapes = {}
        self.list_enum_selector_shapes = set()
        self.closed_positional_arities = {}
        self.zero_input_func_shapes = {}
        self.zero_input_func_result_shapes = {}
        self.enum_object_signatures = {}
        self.enum_receiver_signatures = {}
        self.source_enum_zero_signatures = {}
        self.extension_generic_arities = {}
        self.implicit_zero_inapplicable = set()
        self.return_only_generic = set()
        self.anonymous_generic_zero_shapes = set()
        self.explicit_nominal_zero_shapes = {}
        self.constrained_sequence_enum_shapes = {}
        self.open_sequence_scalar_shapes = {}
        self.open_sequence_list_return_shapes = set()

    def global_import(self, spelling):
        if not re.match(r'global\b', spelling):
            return
        imported = namespace_import(spelling) if re.match(r'global\s+using\b', spelling) else None
        if imported:
            self.imports.add(imported)
        elif re.match(r'global\s+using\s+static\b', spelling):
            self.static_import = True
        elif not re.match(r'global\s+using\s+(?:unsafe\s+)?@?[A-Za-z_]\w*\s*=', spelling):
            # Comments, escapes or a newer import syntax can hide a global
            # namespace from the ordinary import extraction. Do not use
            # such an incomplete scope to refine a global CLI collision.
            self.global_scope_complete = False

    def add_method(self, owner, name, location, method, raw, codec, bindings=None, aliases=None):
        parameters = method.child_by_field_name('parameters')
        rows = [c for c in parameters.named_children if c.type == 'parameter'] if parameters else []
        if not rows or rows[0].type != 'parameter' or not any(c.type == 'modifier' and
                raw[c.start_byte:c.end_byte].decode(codec) == 'this' for c in rows[0].named_children):
            return
        self.extension_declaring_types.add(owner)
        receiver_node = rows[0].child_by_field_name('type')
        receiver = primitive_type(receiver_node, raw, codec)
        type_parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
        if receiver_node and receiver_node.type == 'identifier' and type_parameters:
            name_text = raw[receiver_node.start_byte:receiver_node.end_byte].decode(codec).removeprefix('@')
            if any((n := parameter.child_by_field_name('name')) and
                   raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == name_text
                   for parameter in type_parameters.named_children):
                receiver = 'generic'
        known_other = bool(receiver_node and receiver_node.type == 'array_type')
        receiver_type = '[]' if known_other else None
        if not receiver and bindings and receiver_node:
            value = bindings.value_type(receiver_node, raw, codec, owner, method, aliases or {})
            if value in EXTERNAL_PRIMITIVES:
                receiver = EXTERNAL_PRIMITIVES[value]
            elif value and (value.startswith('@') or value.endswith('[]') or nullable_primitive_type(value)):
                known_other = True
                receiver_type = value
        # Record a signature for restricted external class receivers without
        # changing their classification in the legacy boxed/scalar resolver.
        nominal = (receiver_type if bindings and receiver_type and receiver_type.startswith('@external::') and
                   bindings.external_types.get(receiver_type[11:], (None,))[0] in ('class', 'interface', 'struct') else None)
        sequence = (receiver_type if bindings and receiver_type == STRING_SEQUENCE and
                    bindings.external_types.get('System.Collections.Generic.IEnumerable' + chr(96) + '1', (None,))[0] == 'interface'
                    else None)
        nullable = receiver_type if nullable_value_type(receiver_type, bindings) else None
        signature_receiver = receiver or nominal or sequence or nullable or (receiver_type if receiver_type == 'byte[]' else None)
        modifiers = {raw[c.start_byte:c.end_byte].decode(codec) for c in method.named_children if c.type == 'modifier'}
        base_simple = (signature_receiver and 'static' in modifiers and bool(modifiers & {'public', 'internal'}) and
                     [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children
                      if c.type == 'modifier'] == ['this'] and
                     not any(c.type in ('type_parameter_constraints_clause', 'explicit_interface_specifier') for c in method.named_children)
                     and all([raw[x.start_byte:x.end_byte].decode(codec) for x in c.named_children
                              if x.type == 'modifier'] in ([], ['ref'], ['out'], ['in'])
                             for c in rows[1:]) and
                     '+' not in owner and '\x60' not in owner)
        generic = any(c.type == 'type_parameter_list' for c in method.named_children)
        self.extension_generic_arities[location] = sum(c.type == 'type_parameter' for c in type_parameters.named_children) if type_parameters else 0
        params = any(c.type == 'params' for c in parameters.children)
        by_reference = any(c.type == 'modifier' for row in rows[1:] for c in row.named_children)
        simple = base_simple and not generic and not params and not by_reference
        optional = [any(c.type == '=' for c in row.children) for row in rows[1:]]
        if (bindings and not method.has_error and not params and not by_reference and not any(optional) and
                'static' in modifiers and modifiers & {'public', 'internal'} and
                '+' not in owner and chr(96) not in owner and
                [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children
                 if c.type == 'modifier'] == ['this']):
            self.closed_positional_arities[location] = len(rows) - 1
            if len(rows) == 2 and generic and not any(
                    c.type in ('type_parameter_constraints_clause', 'explicit_interface_specifier')
                    for c in method.named_children):
                from csharp_scalar_binding import open_external_parameter
                names = [raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@')
                         for p in type_parameters.named_children if (n := p.child_by_field_name('name'))]
                if len(names) == 2:
                    list_type = 'System.Collections.Generic.List' + chr(96) + '1'
                    func_type = 'System.Func' + chr(96) + '2'
                    func_info = bindings.external_types.get(func_type)
                    receiver_shape = open_external_parameter(receiver_node, raw, codec, bindings, owner, method,
                                                             aliases or {}, names)
                    selector_shape = open_external_parameter(rows[1].child_by_field_name('type'), raw, codec,
                                                             bindings, owner, method, aliases or {}, names)
                    # A closed Dictionary<K,V> receiver can never be
                    # the implicit reference/boxing conversion of a byte
                    # vector. Preserve this exact open two-slot declaration
                    # solely for excluding an otherwise opaque overload.
                    dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
                    dictionary_shape = '@external::' + dictionary + '<#~0,#~1>'
                    if receiver_shape == selector_shape == dictionary_shape:
                        info = bindings.external_types.get(dictionary)
                        obj = bindings.external_types.get('System.Object')
                        kinds = [row.child_by_field_name('type') for row in rows]
                        def unaliased_dictionary(kind):
                            generic_name = kind if kind and kind.type == 'generic_name' else (
                                kind.child_by_field_name('name') if kind else None)
                            identifier = next((c for c in generic_name.named_children if c.type == 'identifier'), None) if (
                                generic_name and generic_name.type == 'generic_name') else None
                            if not identifier:
                                return False
                            prefix = raw[kind.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
                            if prefix == 'global::System.Collections.Generic.Dictionary':
                                return True
                            root = prefix.split('.')[0]
                            return (prefix in ('Dictionary', 'System.Collections.Generic.Dictionary') and
                                    root not in bindings.global_aliases and
                                    not any(root in scope for scope in (aliases or {}).values()))
                        declaring_node = method.parent.parent if method.parent else None
                        if (len(set(names)) == 2 and not any(c.type == '=' for c in rows[0].children) and
                                not modifiers & {'private', 'protected'} and declaring_node and
                                declaring_node.type == 'class_declaration' and any(
                                    c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                                    for c in declaring_node.named_children) and
                                info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                                len(info) > 14 and info[14] is False and obj and obj[0] == 'class' and
                                not obj[1] and len(obj) > 14 and obj[14] is False and
                                dictionary not in bindings.types and 'System.Object' not in bindings.types and
                                'Dictionary' not in bindings.simple_type_names and
                                all(unaliased_dictionary(kind) for kind in kinds)):
                            self.open_dictionary_pair_receivers.add(location)
                    for item, result in ((0, 1), (1, 0)):
                        if (receiver_shape == '@external::' + list_type + '<#~' + str(item) + '>' and
                                selector_shape == '@external::' + func_type + '<#~' + str(item) + ',#~' + str(result) + '>' and
                                func_info and func_info[0] == 'class' and
                                func_info[1][:1] == ('System.MulticastDelegate',) and func_type not in bindings.types):
                            self.list_enum_selector_shapes.add(location)
        if not method.has_error and 'static' in modifiers:
            from csharp_scalar_binding import method_has_return_only_type_parameter
            # Return types and constraints never participate in implicit
            # method type inference. A required ordinary argument also
            # excludes an argument-free call; leave params shapes opaque.
            return_only = method_has_return_only_type_parameter(method, raw, codec)
            if return_only:
                self.return_only_generic.add(location)
            params_opaque = params or any(c.type == 'params' or raw[c.start_byte:c.end_byte].decode(codec) == 'params'
                                          for row in rows for c in row.children if c.type != 'comment')
            if return_only or (not params_opaque and any(not item for item in optional)):
                self.implicit_zero_inapplicable.add(location)
        supported = simple and not any(optional)
        # Keep private declarations out of every namespace-wide resolver.
        # Their exact zero-argument byte[] signature is usable only when
        # the caller belongs to the very same source declaring type.
        declaring = method.parent.parent if method.parent else None
        if (bindings and receiver_type == 'byte[]' and modifiers == {'private', 'static'} and
                len(rows) == 1 and not generic and not params and not by_reference and
                not method.has_error and '+' not in owner and chr(96) not in owner and
                [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children
                 if c.type == 'modifier'] == ['this'] and
                not any(c.type == '=' for c in rows[0].children) and
                declaring and declaring.type == 'class_declaration' and any(
                    c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                    for c in declaring.named_children)):
            self.private_byte_vector_zero.add(location)
        # A private scalar extension is callable only from its own static
        # declaring class. Keep its exact range signature outside the usual
        # namespace-wide candidate map.
        if (bindings and receiver == 'float' and modifiers == {'private', 'static'} and
                not generic and not params and not by_reference and not any(optional) and
                not method.has_error and '+' not in owner and chr(96) not in owner and
                declaring and declaring.type == 'class_declaration' and any(
                    c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                    for c in declaring.named_children)):
            from csharp_scalar_binding import scalar_signature
            sig = scalar_signature(method, raw, codec, allow_static=True, extension=True,
                                   bindings=bindings, owner=owner, aliases=aliases)
            if sig and list(sig) == ['float', 'float', 'float'] and not any(sig.modes):
                self.private_float_range.add(location)
        # Exact source enum extension receivers are not scalar/boxed
        # receivers. Keep their zero-argument identity in a dedicated map.
        enum_type = (bindings.resolve((owner, receiver_type[1:])) if bindings and receiver_type and
                     receiver_type.startswith('@global::') else None)
        if bindings and enum_type in bindings.enum_members and (
                len(rows) == 1 and not generic and not params and not by_reference and
                not method.has_error and 'static' in modifiers and modifiers & {'public', 'internal'} and
                not modifiers & {'private', 'protected'} and '+' not in owner and chr(96) not in owner and
                [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children
                 if c.type == 'modifier'] == ['this'] and not any(c.type == '=' for c in rows[0].children) and
                declaring and declaring.type == 'class_declaration' and any(
                    c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                    for c in declaring.named_children)):
            self.source_enum_zero_signatures[location] = enum_type
        namespace = owner.rpartition('.')[0]
        signature = []
        for parameter in rows[1:]:
            kind = parameter.child_by_field_name('type')
            spelling = raw[kind.start_byte:kind.end_byte].decode(codec) if kind else None
            if not kind or kind.type != 'predefined_type' or spelling not in SCALAR_TYPES:
                signature = None
                break
            signature.append(spelling)
        full_signature = None
        if simple:
            types = [primitive_type(row.child_by_field_name('type'), raw, codec) or
                     (bindings.value_type(row.child_by_field_name('type'), raw, codec, owner, method, aliases or {})
                      if bindings else None) for row in rows[1:]]
            names = [raw[row.child_by_field_name('name').start_byte:row.child_by_field_name('name').end_byte].decode(codec).removeprefix('@')
                     for row in rows]
            if all(types):
                from csharp_scalar_binding import ScalarSignature
                full_signature = ScalarSignature([signature_receiver, *types], names, [False, *optional])
        elif base_simple and receiver and (generic or params or by_reference):
            from csharp_scalar_binding import scalar_signature
            full_signature = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                                              bindings=bindings, owner=owner, aliases=aliases, extension=True)
            if full_signature and receiver != 'generic':
                full_signature[0] = receiver
        if (receiver == 'generic' and base_simple and full_signature and list(full_signature) == ['~0'] and
                full_signature.generic_arity == 1 and not full_signature.constraints and not full_signature.params and
                not any(full_signature.modes) and not any(full_signature.optional) and not method.has_error and
                declaring and declaring.type == 'class_declaration' and any(
                    c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                    for c in declaring.named_children)):
            # The only method slot is inferred directly from the receiver.
            # An anonymous type has an exact compile-time reference identity
            # even when some property value types are not indexed.
            self.anonymous_generic_zero_shapes.add(location)
        # Keep closed Dictionary identity separate from legacy scalar/boxed
        # resolution: the latter loses the CLR generic receiver slots.
        if (bindings and receiver_type and receiver_type.startswith('@external::') and
                not method.has_error and 'static' in modifiers and modifiers & {'public', 'internal'} and
                '+' not in owner and chr(96) not in owner and not generic and not by_reference and
                not params and not any(optional)):
            from csharp_receiver_binding import generic_parts
            from csharp_scalar_binding import scalar_signature
            slots = generic_parts(receiver_type)
            definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
            if (slots and slots[0] == '@external::' + definition and len(slots[1]) == 2 and
                    bindings.external_types.get(definition, (None,))[0] == 'class' and
                    definition not in bindings.types):
                exact = scalar_signature(method, raw, codec, allow_static=True, extension=True,
                                         bindings=bindings, owner=owner, aliases=aliases)
                if (exact and not exact.params and not any(exact.optional) and not any(exact.modes) and
                        all(value == receiver_type for value in exact)):
                    self.closed_dictionary_signatures[location] = tuple(exact)
        # Exact one-slot ConcurrentBag<T> receiver overloads. The
        # IEnumerable<T> and T argument alternatives must share the same
        # method slot; do not infer from textual collection names.
        if (bindings and generic and len(rows) == 2 and not params and not by_reference and
                not method.has_error and 'static' in modifiers and modifiers & {'public', 'internal'} and
                '+' not in owner and chr(96) not in owner and not any(optional) and
                [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children
                 if c.type == 'modifier'] == ['this'] and
                not any(c.type in ('type_parameter_constraints_clause', 'explicit_interface_specifier')
                        for c in method.named_children)):
            slots = [p.child_by_field_name('name') for p in type_parameters.named_children if p.type == 'type_parameter']
            bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
            sequence = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
            if len(slots) == 1 and slots[0] and bindings.external_types.get(bag, (None,))[0] == 'class':
                slot = raw[slots[0].start_byte:slots[0].end_byte].decode(codec).removeprefix('@')
                argument = rows[1].child_by_field_name('type')
                if exact_generic_slot(receiver_node, slot, bag, method, owner, raw, codec, bindings):
                    if (argument and argument.type == 'identifier' and
                            raw[argument.start_byte:argument.end_byte].decode(codec).removeprefix('@') == slot):
                        self.concurrent_bag_sequence_shapes[location] = 'item'
                    elif (bindings.external_types.get(sequence, (None,))[0] == 'interface' and
                          exact_generic_slot(argument, slot, sequence, method, owner, raw, codec, bindings)):
                        self.concurrent_bag_sequence_shapes[location] = 'sequence'
        # A constrained object extension is a real competitor for an
        # inherited nominal receiver and an exact enum argument.
        if (bindings and receiver in ('object', 'generic') and generic and not params and not by_reference and
                modifiers & {'public', 'internal'} and 'static' in modifiers and '+' not in owner and chr(96) not in owner):
            from csharp_scalar_binding import scalar_signature
            constrained = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                                           bindings=bindings, owner=owner, aliases=aliases, extension=True,
                                           allow_constraints=True)
            if (constrained and constrained.generic_arity == 1 and not any(constrained.optional) and
                    constrained.constraints == [(0, '@external::System.Enum', False)]):
                if list(constrained) == ['object', '~0']:
                    self.enum_object_signatures[location] = constrained
                elif list(constrained) == ['~0', '~0']:
                    self.enum_receiver_signatures[location] = constrained
        if (bindings and nominal and generic and len(rows) == 1 and not params and not by_reference and
                (bindings.external_types[nominal[11:]][0] == 'class' or nominal == '@external::System.Collections.IEnumerable') and 'static' in modifiers and
                modifiers & {'public', 'internal'} and '+' not in owner and chr(96) not in owner):
            from csharp_scalar_binding import scalar_signature
            exact = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                                     bindings=bindings, owner=owner, aliases=aliases, extension=True,
                                     allow_constraints=True)
            if exact is not None and list(exact) == [nominal] and exact.generic_arity and not any(exact.modes):
                self.explicit_nominal_zero_shapes[location] = exact
        if (bindings and generic and len(rows) == 2 and not params and not by_reference and
                [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children if c.type == 'modifier'] == ['this'] and
                'static' in modifiers and modifiers & {'public', 'internal'} and '+' not in owner and chr(96) not in owner):
            bound = single_source_class_constraint(method, owner, raw, codec, bindings, aliases)
            enum = bindings.value_type(rows[1].child_by_field_name('type'), raw, codec, owner, method, aliases or {})
            if (bound and enum and enum.startswith('@global::') and bindings.resolve(('', enum[1:])) in bindings.enum_members and
                    not any(c.type == '=' for c in rows[1].children) and
                    exact_generic_slot(receiver_node, bound[0], 'System.Collections.Generic.IEnumerable' + chr(96) + '1',
                                       method, owner, raw, codec, bindings)):
                self.constrained_sequence_enum_shapes[location] = bound[1], enum
        # Exact one-slot unconstrained generic sequence extension with one
        # ordinary scalar argument. No inference from a method's name.
        if (bindings and generic and len(rows) == 2 and not params and not by_reference and
                not method.has_error and 'static' in modifiers and modifiers & {'public', 'internal'} and
                '+' not in owner and chr(96) not in owner and not any(optional) and
                [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children
                 if c.type == 'modifier'] == ['this'] and
                not any(c.type in ('type_parameter_constraints_clause', 'explicit_interface_specifier')
                        for c in method.named_children)):
            slots = [p.child_by_field_name('name') for p in type_parameters.named_children if p.type == 'type_parameter']
            formal = primitive_type(rows[1].child_by_field_name('type'), raw, codec)
            enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
            if (len(slots) == 1 and slots[0] and formal in SCALAR_TYPES and
                    bindings.external_types.get(enumerable, (None,))[0] == 'interface'):
                slot = raw[slots[0].start_byte:slots[0].end_byte].decode(codec).removeprefix('@')
                if exact_generic_slot(receiver_node, slot, enumerable, method, owner, raw, codec, bindings):
                    self.open_sequence_scalar_shapes[location] = formal
                    if exact_nested_list_sequence_return(method.child_by_field_name('returns'), slot,
                                                         method, owner, raw, codec, bindings):
                        self.open_sequence_list_return_shapes.add(location)
        arity = len(full_signature) - 1 if params and full_signature else len(rows) - 1
        required = (sum(not item for item in full_signature.optional[1:]) if params and full_signature
                    else sum(not item for item in optional))
        shape = generic_array_shape(method, rows, raw, codec, bindings, owner, aliases)
        if shape:
            self.array_shapes[location] = shape
            if shape == ('interface', 1) and generic_enumerable_action_shape(method, rows, raw, codec, bindings, owner):
                self.enumerable_actions.add(location)
            elif shape == ('concrete_collection', 1) and generic_enumerable_action_shape(
                    method, rows, raw, codec, bindings, owner, receiver_kind='HashSet'):
                self.hashset_actions.add(location)
            elif shape == ('concrete_collection', 1):
                # generic_array_shape already verified exact Dictionary<K,V>
                # and matching Action<K/V>, including generic slots and scope.
                receiver_spelling = re.sub(r'\s+', '', raw[receiver_node.start_byte:receiver_node.end_byte].decode(codec))
                action = bindings.external_types.get('System.Action' + chr(96) + '1')
                if (action and action[0] == 'class' and action[1][:1] == ('System.MulticastDelegate',) and
                        'System.Action' + chr(96) + '1' not in bindings.types):
                    for title, suffix in (('Keys', '.KeyCollection'), ('Values', '.ValueCollection')):
                        if receiver_spelling.endswith(suffix):
                            self.dictionary_projection_actions[location] = title
        if (base_simple and nominal and bindings.external_types[nominal[11:]][0] == 'class' and
                generic and not params and not by_reference and not any(optional)):
            shape = generic_func_selector_shape(method, raw, codec, bindings, owner, aliases, nominal)
            if shape:
                self.func_selector_shapes[location] = shape
            if zero_input_func_shape(method, raw, codec, bindings, owner, aliases, nominal):
                self.zero_input_func_shapes[location] = nominal
                if zero_input_func_returns_type_parameter(method, raw, codec):
                    self.zero_input_func_result_shapes[location] = nominal
        def exact_vector(kind):
            if not bindings or not kind or kind.type != 'array_type' or kind.has_error:
                return None
            rank, element = kind.child_by_field_name('rank'), kind.child_by_field_name('type')
            if (not rank or not element or element.type == 'array_type' or
                    raw[rank.start_byte:rank.end_byte].decode(codec) != '[]'):
                return None
            value = bindings.value_type(element, raw, codec, owner, method, aliases or {})
            return value if value in PRIMITIVES or (value and value.startswith('@') and
                         bindings.exact_pair_slot(owner, value[1:])) else None

        if simple and full_signature and not method.has_error:
            vector = exact_vector(method.child_by_field_name('returns'))
            if vector:
                self.array_returns[location] = vector
        if (not generic and len(rows) == 1 and 'static' in modifiers and
                modifiers & {'public','internal'} and not modifiers & {'private','protected'} and
                '+' not in owner and chr(96) not in owner and not method.has_error and
                [raw[c.start_byte:c.end_byte].decode(codec) for c in rows[0].named_children
                 if c.type == 'modifier'] == ['this'] and
                not any(c.type == '=' for c in rows[0].children) and not params and
                not any(c.type in ('type_parameter_constraints_clause','explicit_interface_specifier')
                        for c in method.named_children)):
            vector = exact_vector(receiver_node)
            if vector:
                self.array_zero_receivers[location] = vector
        result = primitive_type(method.child_by_field_name('returns'), raw, codec)
        if simple and full_signature and result:
            self.scalar_returns[location] = result
        elif simple and full_signature and bindings:
            value = bindings.value_type(method.child_by_field_name('returns'), raw, codec, owner, method, aliases or {})
            if value and value.startswith('@external::') and bindings.external_types.get(value[11:], (None,))[0] in ('class', 'interface', 'struct'):
                self.nominal_returns[location] = value
            if value == 'byte[]' and nominal:
                self.byte_vector_returns.add(location)
            if value == 'byte[]' and receiver == 'object' and list(full_signature) == ['object']:
                # A zero-argument source extension with a declared vector
                # return, on the exact Object receiver (not guessed boxing).
                self.object_byte_vector_returns.add(location)
        self.methods.setdefault(name, []).append((namespace, location, receiver, arity,
                                                  bool(supported), signature, known_other, receiver_type,
                                                  bool(simple or full_signature), required, full_signature))

    def result_array_scope_safe(self, name, namespaces, owner, bindings):
        from csharp_assembly_types import valid_extension_namespace
        array, obj = bindings.external_types.get('System.Array'), bindings.external_types.get('System.Object')
        return bool(array and array[0] == 'class' and array[1][:1] == ('System.Object',) and
                    obj and obj[0] == 'class' and not obj[1] and namespaces and '' in namespaces and
                    self.global_scope_complete and not self.static_import and
                    bindings.source_extension_inventory_complete and
                    all(valid_extension_namespace(scope) for scope in namespaces) and
                    not any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) and
                    name not in ARRAY_MEMBERS | OBJECT_MEMBERS and
                    'System.Array' not in bindings.types and 'System.Object' not in bindings.types and
                    (bindings.external_extension_safe((owner,'external::System.Array'), name) or
                     name == 'ForEach' and len(array) > 52 and isinstance(array[52], dict) and
                     array[52].get(name) is True and
                     name in array[2] and name not in array[15] and
                     bindings.external_extension_safe((owner,'external::System.Object'), name)) and
                    cli_extension_absent(name, bindings, namespaces))

    def resolve_exact_array_zero(self, name, element, owner, namespaces, bindings):
        """A unique ordinary concrete vector receiver with zero arguments."""
        if not element or not self.result_array_scope_safe(name,namespaces,owner,bindings):
            return None
        rows = [row for row in self.methods.get(name,()) if row[0] in namespaces and
                not (row[8] and row[9] > 0)]
        return (rows[0][1] if len(rows)==1 and
                self.array_zero_receivers.get(rows[0][1]) == element else None)

    def exact_array_zero_call(self, node, receiver, method, owner, raw, codec, bindings, aliases, namespaces):
        if not self.array_zero_receivers or not namespaces or not receiver or node.has_error:
            return None
        fn, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        member = fn.child_by_field_name('name') if fn and fn.type == 'member_access_expression' else None
        if not member or member.type != 'identifier' or not args or any(c.type != 'comment' for c in args.named_children):
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if not any(row[0] in namespaces and row[1] in self.array_zero_receivers for row in self.methods.get(name,())):
            return None
        element = declared_array_element(receiver, method, owner, raw, codec, bindings, aliases)
        return self.resolve_exact_array_zero(name,element,owner,namespaces,bindings) if element else None

    def private_float_range_call(self, node, receiver, method, owner, raw, codec, bindings, aliases, namespaces):
        """An exact private float range extension on nonconstant arithmetic."""
        from csharp_scalar_binding import numeric_literal_type
        if (not self.private_float_range or not namespaces or '' not in namespaces or
                self.static_import or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or node.has_error or
                receiver.type != 'parenthesized_expression'):
            return None
        fn, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        member = fn.child_by_field_name('name') if fn and fn.type == 'member_access_expression' else None
        if not member or member.type != 'identifier' or not args:
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        candidates = [row for row in self.methods.get(name, ()) if row[0] in namespaces]
        from csharp_assembly_types import valid_extension_namespace
        single = bindings.external_types.get('System.Single', ())
        value_type = bindings.external_types.get('System.ValueType', ())
        if (len(candidates) != 1 or candidates[0][1] not in self.private_float_range or
                candidates[0][1][0] != owner or name in SCALAR_MEMBERS or
                any(not valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) or
                any(t in bindings.types for t in ('System.Single', 'System.ValueType', 'System.Object')) or
                not single or single[0] != 'struct' or single[1][:1] != ('System.ValueType',) or
                not value_type or value_type[0] != 'class' or value_type[1][:1] != ('System.Object',) or
                not self.cli_extension_absent(name, bindings, namespaces) or
                not bindings.external_extension_safe((owner, 'external::System.Single'), name, 2)):
            return None
        parts = [c for c in receiver.named_children if c.type != 'comment']
        if (len(parts) != 1 or parts[0].type != 'binary_expression' or
                primitive_receiver(receiver, method, owner, raw, codec, bindings, aliases) != 'float'):
            return None
        rows = [row for row in args.named_children if row.type != 'comment']
        if len(rows) != 2:
            return None
        for row in rows:
            values = [c for c in row.children if c.type != 'comment']
            if (row.type != 'argument' or row.child_by_field_name('name') or len(values) != 1 or
                    values[0].type != 'integer_literal' or numeric_literal_type(
                        'integer_literal', raw[values[0].start_byte:values[0].end_byte].decode(codec)) != 'int'):
                return None
        return candidates[0][1]

    def typeof_object_zero_call(self, node, receiver, method, owner, raw, codec, bindings, aliases, namespaces):
        """A resolved typeof operand has exactly the CLI System.Type receiver."""
        from csharp_assembly_types import valid_extension_namespace
        if (receiver.type != 'typeof_expression' or node.has_error or not namespaces or
                '' not in namespaces or self.static_import or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or
                not all(valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports)):
            return None
        fn, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        member = fn.child_by_field_name('name') if fn and fn.type == 'member_access_expression' else None
        if not member or member.type != 'identifier' or not args or any(c.type != 'comment' for c in args.named_children):
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(name, ()) if row[0] in namespaces]
        if len(rows) != 1:
            return None
        signature = rows[0][10]
        if (not signature or signature.generic_arity or signature.params or signature.constraints or
                any(signature.optional) or any(signature.modes) or list(signature) != ['object']):
            return None
        operand = receiver.child_by_field_name('type')
        if not operand or operand.type not in ('identifier', 'qualified_name', 'predefined_type'):
            return None
        reference = bindings.reference(operand, owner, method, raw, codec, aliases or {})
        if not reference:
            return None
        if reference[1].startswith('external::'):
            target = reference[1][10:]
            if target in bindings.types or bindings.external_types.get(target, (None,))[0] not in ('class','struct','interface','enum'):
                return None
        elif not reference[1].startswith('#') and not bindings.resolve(reference):
            return None
        # The runtime expression is a System.Type, not the operand's type.
        # Walk the full CLI class chain; no source type may replace it.
        current, visited = 'System.Type', set()
        while current:
            info = bindings.external_types.get(current, ())
            if (current in visited or current in bindings.types or not info or info[0] != 'class' or
                    bindings.external_invocation_member_blocks(info, name, 0)):
                return None
            visited.add(current)
            if current == 'System.Object':
                if info[1]:
                    return None
                break
            current = info[1][0] if info[1] else None
        if 'System.Object' not in visited or not self.cli_extension_absent(name, bindings, namespaces):
            return None
        return rows[0][1]

    def exact_external_byte_pair_call(self, node, receiver, method, owner, raw, codec, bindings, aliases, namespaces):
        """Two proved external byte vectors and the exact complete source extension group."""
        from csharp_scalar_binding import select_overload
        if not receiver or receiver.type != 'invocation_expression' or node.has_error:
            return None
        fn, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        member = fn.child_by_field_name('name') if fn and fn.type == 'member_access_expression' else None
        rows = [row for row in args.named_children if row.type != 'comment'] if args else []
        if (not member or member.type != 'identifier' or len(rows) != 1 or
                rows[0].type != 'argument' or rows[0].child_by_field_name('name')):
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if name not in self.methods:
            return None
        candidates = [row for row in self.methods.get(name, ()) if row[0] in namespaces and not (
            row[8] and (row[9] > 1 or row[3] < 1 and not (row[10] and row[10].params)))]
        # The complete declaration prepass can exclude an exact open
        # Dictionary<K,V> pair: even before inferring K/V, an array cannot
        # convert to any constructed instance of that unrelated CLR class.
        # Every other unsupported or generic signature remains a blocker.
        candidates = [row for row in candidates if row[1] not in self.open_dictionary_pair_receivers]
        if (not candidates or any(
                not row[10] or row[10].generic_arity or row[10].params or any(row[10].modes) or
                any(row[10].optional) for row in candidates)):
            return None
        # A nearer namespace may declare only an unrelated CLR class
        # extension (e.g. Image), so it does not stop extension lookup for
        # an array.  Exclude only fully decoded, operator-free class chains
        # before checking the remaining namespace tier; an interface,
        # unknown conversion or applicable competitor still blocks us.
        candidates = [row for row in candidates if not row[10] or not
                      bindings.impossible_external_array_conversion('byte[]', row[10][0])]
        if (len({row[0] for row in candidates}) != 1 or not any(
                list(row[10]) == ['byte[]', 'byte[]'] for row in candidates)):
            return None
        if not self.result_array_scope_safe(name, namespaces, owner, bindings):
            return None
        values = [child for child in rows[0].children if child.type != 'comment']
        if len(values) != 1 or not all(exact_external_byte_producer(
                value, method, owner, raw, codec, bindings, aliases) for value in (receiver, values[0])):
            return None
        signatures = {i: row[10] for i, row in enumerate(candidates)}
        selected = select_overload(['byte[]', 'byte[]'], list(signatures), signatures,
                                   require_scalar=True, bindings=bindings)
        return candidates[selected][1] if selected is not None and list(signatures[selected]) == ['byte[]', 'byte[]'] else None

    def deferred_source_array_consumer(self, node, receiver, method, owner, raw, codec, bindings, aliases, namespaces):
        """Prepare a consumer, but never infer or rank the producer overload.

        The collector may know a uniform closed return element for every
        possible visible source extension declaration. Only the exact
        producer edge selected by ordinary deferred binding can authorize
        the consumer edge; do not install speculative callback context.
        """
        if (not self.array_returns or not namespaces or not receiver or receiver.type != 'invocation_expression' or
                node.has_error or receiver.has_error or method.type not in ('method_declaration','constructor_declaration')):
            return None
        fn, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        member = fn.child_by_field_name('name') if fn and fn.type == 'member_access_expression' else None
        if not member or member.type != 'identifier' or not args:
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if name not in self.methods or not self.result_array_scope_safe(name,namespaces,owner,bindings):
            return None
        count = sum(c.type == 'argument' for c in args.named_children)
        if count not in (0,1):
            return None
        producer, producer_args = receiver.child_by_field_name('function'), receiver.child_by_field_name('arguments')
        called = producer.child_by_field_name('name') if producer and producer.type == 'member_access_expression' else None
        if not called or called.type != 'identifier' or not producer_args:
            return None
        producer_name = raw[called.start_byte:called.end_byte].decode(codec).removeprefix('@')
        producer_count = sum(c.type == 'argument' for c in producer_args.named_children)
        possible = [row for row in self.methods.get(producer_name,()) if row[0] in namespaces and
                    not (row[8] and (producer_count < row[9] or
                         producer_count > row[3] and not (row[10] and row[10].params)))]
        if not possible or any(row[1] not in self.array_returns for row in possible):
            return None
        elements = {self.array_returns[row[1]] for row in possible}
        if len(elements) != 1:
            return None
        element = next(iter(elements))
        if count == 0:
            location = self.resolve_exact_array_zero(name,element,owner,namespaces,bindings)
        else:
            shape = lambda_action_shape(node,element,method,owner,raw,codec,bindings,aliases,namespaces)
            if not shape or shape[0] != 1:
                return None
            non_generic_safe = shape[2] or array_action_object_key_or_unused(
                node,method,owner,raw,codec,bindings,aliases,namespaces,element)
            location = self.resolve_array(name,count,namespaces,non_generic_safe)
        if not location:
            return None
        return called, frozenset(row[1] for row in possible), element, location

    def resolve_string_sequence(self, name, actual, count, namespaces, arguments, bindings):
        """Resolve a proven string collection sequence vs object extension overloads."""
        from csharp_scalar_binding import select_overload, external_enum

        if (self.static_import or not namespaces or not bindings.string_collection_enumerable(actual, name) or
                arguments is None or any(getattr(arguments, 'names', ())) or
                any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
            return None
        rows = []
        for row in self.methods.get(name, ()):
            if row[0] not in namespaces or row[8] and (
                    count < row[9] or count > row[3] and not (row[10] and row[10].params)):
                continue
            formal = row[2] if row[2] in PRIMITIVES else row[7]
            if formal in PRIMITIVES - {'object'} or formal == '[]':
                continue
            if formal not in (STRING_SEQUENCE, 'object'):
                return None
            signature = row[10]
            if (not signature or signature.generic_arity or signature.params or any(signature.modes) or
                    not all(t in PRIMITIVES or t == STRING_SEQUENCE or external_enum(t, bindings) for t in signature)):
                return None
            if any(incompatible_string_sequence(a, t, bindings) for a, t in zip(arguments, signature[1:])):
                continue
            rows.append(row)
        if len({row[0] for row in rows}) != 1:
            return None
        signatures = {i: row[10] for i, row in enumerate(rows)}
        winner = select_overload([actual, *arguments], list(signatures), signatures,
                                 require_scalar=True, bindings=bindings)
        return rows[winner][1] if winner is not None else None

    def resolve_array(self, name, count, namespaces, non_generic_safe=False):
        """Prefer identity array conversion over known generic collection conversions."""
        if self.static_import or not namespaces or name in ARRAY_MEMBERS | OBJECT_MEMBERS:
            return None
        rows = [row for row in self.methods.get(name, ()) if row[0] in namespaces
                and not (row[8] and (count < row[9] or
                         count > row[3] and not (row[10] and row[10].params)))]
        possible = []
        for row in rows:
            if row[2] in PRIMITIVES - {'object'}:
                continue  # Arrays cannot convert to scalar receivers.
            shape = self.array_shapes.get(row[1])
            if not shape:
                return None  # An unverified overload may compete.
            receiver, arguments = shape
            if arguments != count:
                continue
            if receiver == 'concrete_collection':
                continue  # No array conversion to List<T>, Stack<T>, dictionary keys/values.
            if receiver == 'object_sequence' and not non_generic_safe:
                return None  # Distinct Action<object> may affect contextual overload selection.
            possible.append((row, receiver))
        if len({row[0] for row, _ in possible}) != 1:
            return None
        exact = [row[1] for row, receiver in possible if receiver == 'array']
        return exact[0] if len(exact) == 1 else None


    @staticmethod
    def cli_extension_absent(name, bindings, namespaces=None):
        return cli_extension_absent(name, bindings, namespaces)

    def data_row_where_object_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Exact object extension predicate on a DataRow string-key source getter chain."""
        if not namespaces or self.static_import or invocation.has_error:
            return None
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        receiver, name = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if function and function.type == 'member_access_expression' else (None, None)
        if (not receiver or receiver.type != 'element_access_expression' or not name or name.type != 'identifier' or
                not args or any(c.type != 'comment' for c in args.named_children)):
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if (not any(row[0] in namespaces and row[2] == 'object' for row in self.methods.get(spelling, ())) or
                not cli_extension_absent(spelling, bindings, namespaces)):
            return None
        selector = invocation.parent
        argument = selector.parent if selector and selector.type == 'lambda_expression' and selector.child_by_field_name('body') == invocation else None
        arguments = argument.parent if argument and argument.type == 'argument' else None
        outer = arguments.parent if arguments and arguments.type == 'argument_list' else None
        if not outer or outer.type != 'invocation_expression':
            return None
        parameter = selector.child_by_field_name('parameters')
        shape = indexer_key_expression(receiver)
        if not parameter or parameter.type != 'implicit_parameter' or not shape:
            return None
        row, key = shape
        if (row.type != 'identifier' or raw[row.start_byte:row.end_byte] != raw[parameter.start_byte:parameter.end_byte] or
                key.type != 'member_access_expression' or
                bindings.linq_source_member_value(key, method, owner, raw, codec, aliases) != 'string'):
            return None
        reference = bindings.framework_data_row_where_parameter(outer, method, owner, raw, codec, aliases, namespaces)
        if not reference or bindings.external_indexer(reference, 'string') != 'object':
            return None
        # DataRow.Item[string] returns a statically typed object; no cast or
        # dynamic inference is needed. The selected predicate must return bool.
        target = self.resolve(spelling, 'object', 0, namespaces, [], bindings=bindings, require_applicable=True)
        if self.scalar_returns.get(target) != 'bool':
            return None
        return [(invocation, name, target)]

    def inherited_image_getter_extension_call(self, node, receiver, method, owner, raw, codec, bindings, aliases, namespaces):
        """Exact inherited Image property despite its same-name CLR type qualifier."""
        from csharp_scalar_binding import scalar_arguments
        if (not receiver or receiver.type != 'identifier' or node.has_error or
                not namespaces or self.static_import or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete):
            return None
        spelling = raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
        if spelling != 'Image':
            return None
        function = node.child_by_field_name('function')
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        if not member or member.type != 'identifier':
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if name not in self.methods or not self.cli_extension_absent(name, bindings, namespaces):
            return None
        actual = 'System.Drawing.Image'
        reference = bindings.inherited_external_getter_reference(receiver, method, owner, raw, codec)
        declared = bindings.reference(receiver, owner, method, raw, codec, aliases)
        if (reference != (owner, 'external::' + actual) or not declared or
                declared[1] not in ('external::' + actual, 'global::' + actual) or
                not bindings.source_class_external_nominal_getter_exists(owner, spelling) or
                actual in bindings.types or bindings.external_types.get(actual, (None,))[0] != 'class'):
            return None
        values = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
        if values is None:
            values = contextual_scalar_arguments(node, method, owner, raw, codec, bindings, aliases)
        if (values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or
                getattr(values, 'type_arguments', ()) or list(values) not in ([], ['int'])):
            return None
        return self.resolve_external_class(name, '@external::' + actual, len(values), namespaces, values, bindings)

    def contextual_byte_vector_call(self, node, method, owner, raw, codec, bindings, aliases, namespaces):
        """A byte[] source extension on a captured CLI getter, with a proved callback member argument."""
        if (not self.byte_vector_returns or not namespaces or self.static_import or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or node.has_error):
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'member_access_expression' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if (not any(row[0] in namespaces and row[1] in self.byte_vector_returns for row in self.methods.get(spelling, ())) or
                not self.cli_extension_absent(spelling, bindings, namespaces)):
            return None
        rows = [c for c in args.named_children if c.type != 'comment']
        if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
            return None
        operands = [c for c in rows[0].children if c.type != 'comment']
        if len(operands) != 1 or operands[0].type != 'member_access_expression':
            return None
        qualifier, member = operands[0].child_by_field_name('expression'), operands[0].child_by_field_name('name')
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
            return None
        current = node.parent
        while current and current != method and current.type not in (
                'lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression'):
            current = current.parent
        context = bindings.contextual_parameters.get(current.id) if current and current.type == 'lambda_expression' else None
        if (not context or current.has_error or any(c.type in ('async', 'static') for c in current.children) or
                raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@') != context[0]):
            return None
        parameter = current.child_by_field_name('parameters')
        if (not parameter or parameter.type != 'implicit_parameter' or
                raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@') != context[0]):
            return None
        scope = qualifier.parent
        while scope and scope != current:
            if (scope.type in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause',
                               'switch_statement', 'switch_expression', 'query_expression') or
                    scope.type == 'block' and context[0] in bindings.local_declarations(scope, raw, codec)):
                return None
            scope = scope.parent
        if scope != current:
            return None
        root = bindings.receiver(qualifier, method, owner, raw, codec, aliases)
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        target = bindings.resolve(reference)
        if (reference != context[1] or target not in bindings.classes or
                bindings.scalar_member(target, raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@'),
                                       owner, False, reference) != 'string'):
            return None
        captured, getter = receiver.child_by_field_name('expression'), receiver.child_by_field_name('name')
        if not captured or captured.type != 'identifier' or not getter or getter.type != 'identifier':
            return None
        from csharp_receiver_binding import anonymous_shadows
        shadows = anonymous_shadows(captured, method, raw, codec)
        captured_name = raw[captured.start_byte:captured.end_byte].decode(codec).removeprefix('@')
        if shadows is None or captured_name in shadows:
            return None
        reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases)
        if (not reference or not reference[1].startswith('external::') or
                reference[1][10:] in bindings.types or bindings.external_types.get(reference[1][10:], (None,))[0] != 'class'):
            return None
        location = self.resolve_external_class(spelling, '@' + reference[1], 1, namespaces, ['string'], bindings)
        return location if location in self.byte_vector_returns else None

    def contextual_byte_nominal_local_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Bind a zero-arg object extension through a proved byte[]->nominal local in that same callback."""
        if (not self.byte_vector_returns or not self.nominal_returns or not namespaces or self.static_import or
                invocation.has_error or not self.global_scope_complete or not bindings.source_extension_inventory_complete):
            return None
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or any(c.type != 'comment' for c in args.named_children):
            return None
        receiver, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier':
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if (not any(row[0] in namespaces and row[2] == 'object' for row in self.methods.get(name, ())) or
                not self.cli_extension_absent(name, bindings, namespaces)):
            return None
        spelling = raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
        current, entry = receiver.parent, None
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression'):
                break
            if current.type == 'block':
                found = bindings.local_declarations(current, raw, codec).get(spelling)
                if found:
                    if entry is not None:
                        return None
                    entry = found
            current = current.parent
        context = bindings.contextual_parameters.get(current.id) if current and current.type == 'lambda_expression' else None
        from csharp_receiver_binding import disjoint_local_shadow, local_names
        outer_names = local_names(method, raw, codec)
        if (not context or not entry or spelling == context[0] or current.has_error or
                outer_names is None or spelling in outer_names and
                not disjoint_local_shadow(method, receiver, spelling, raw, codec)):
            return None
        statement, declaration, variables, variable = entry
        kind = declaration.child_by_field_name('type')
        if (statement.end_byte > receiver.start_byte or not kind or kind.type != 'implicit_type' or
                len(variables) != 1 or bindings.global_var_alias or 'var' in bindings.simple_type_names or
                any('var' in scope for scope in aliases.values()) or
                any(c.type not in ('variable_declaration', ';') for c in statement.children)):
            return None
        initializer = next((c for c in variable.named_children if c.type not in ('identifier', 'comment')), None)
        if not initializer or initializer.type != 'invocation_expression':
            return None
        producer = initializer.child_by_field_name('function')
        vector = producer.child_by_field_name('expression') if producer and producer.type == 'member_access_expression' else None
        if not vector or vector.type != 'invocation_expression' or not self.contextual_byte_vector_call(
                vector, method, owner, raw, codec, bindings, aliases, namespaces):
            return None
        result = self.nominal_returns.get(self.exact_byte_vector_zero_call(
            initializer, vector, method, owner, raw, codec, bindings, aliases, namespaces))
        if (not result or not result.startswith('@external::') or result[11:] in bindings.types or
                bindings.external_types.get(result[11:], (None,))[0] != 'class'):
            return None
        location = self.resolve_external_class(name, result, 0, namespaces, [], bindings)
        return location if any(row[1] == location and row[2] == 'object' and row[10] and
                               list(row[10]) == ['object'] for row in self.methods.get(name, ())) else None

    def exact_byte_vector(self, node, method, owner, raw, codec, bindings, aliases, namespaces, depth=0):
        """A concrete byte[] cast, source getter, declaration or verified extension return."""
        if not node or node.has_error or depth > 10:
            return False
        if node.type == 'parenthesized_expression':
            values = [c for c in node.named_children if c.type != 'comment']
            return len(values) == 1 and self.exact_byte_vector(values[0], method, owner, raw, codec,
                                                               bindings, aliases, namespaces, depth + 1)
        if node.type == 'cast_expression':
            kind, value = node.child_by_field_name('type'), node.child_by_field_name('value')
            return bool(kind and value and bindings.value_type(kind, raw, codec, owner, method, aliases) == 'byte[]' and
                        (primitive_receiver(value, method, owner, raw, codec, bindings, aliases,
                                            (self, namespaces)) == 'object' or
                         self.exact_byte_vector(value, method, owner, raw, codec, bindings, aliases,
                                                namespaces, depth + 1)))
        if node.type in ('identifier', 'member_access_expression') and bindings.linq_source_member_value(
                node, method, owner, raw, codec, aliases) == 'byte[]':
            return True
        if node.type == 'identifier':
            # A definitely-positive declaration pattern records the actual
            # array syntax, rather than the legacy List<T> array encoding.
            pattern = bindings.positive_pattern_kind(node, method, raw, codec)
            if pattern and pattern.type == 'array_type' and bindings.value_type(
                    pattern, raw, codec, owner, method, aliases) == 'byte[]':
                return True
        if node.type == 'invocation_expression':
            if self.contextual_byte_vector_call(node, method, owner, raw, codec, bindings, aliases, namespaces):
                return True
            from csharp_scalar_binding import scalar_arguments
            function = node.child_by_field_name('function')
            if function and function.type == 'member_access_expression':
                receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
                if receiver and name and name.type == 'identifier':
                    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    if any(row[1] in self.object_byte_vector_returns for row in self.methods.get(spelling, ())):
                        from csharp_assembly_types import valid_extension_namespace
                        args = node.child_by_field_name('arguments')
                        if (args and not any(c.type != 'comment' for c in args.named_children) and
                                not self.static_import and self.global_scope_complete and
                                bindings.source_extension_inventory_complete and namespaces and '' in namespaces and
                                all(valid_extension_namespace(scope) for scope in namespaces) and
                                not any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) and
                                self.cli_extension_absent(spelling, bindings, namespaces) and
                                primitive_receiver(receiver, method, owner, raw, codec, bindings, aliases,
                                                   (self, namespaces)) == 'object'):
                            location = self.resolve(spelling, 'object', 0, namespaces, [], bindings=bindings,
                                                    require_applicable=True)
                            if location in self.object_byte_vector_returns:
                                return True
                    if any(row[1] in self.byte_vector_returns for row in self.methods.get(spelling, ())) and self.cli_extension_absent(spelling, bindings, namespaces):
                        reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases)
                        values = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
                        if reference and reference[1].startswith('external::') and values is not None:
                            location = self.resolve_external_nominal(spelling, '@' + reference[1], len(values),
                                                                      namespaces, values, bindings)
                            if location in self.byte_vector_returns:
                                return True
        return declared_array_element(node, method, owner, raw, codec, bindings, aliases, allow_using=True) == 'byte'

    def source_string_byte_vector_arguments(self, node, method, owner, raw, codec, bindings, aliases, namespaces):
        """Exact two positional arguments, with a scoped source extension vector result."""
        from csharp_scalar_binding import ScalarArguments, scalar_arguments

        if (not namespaces or self.static_import or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or node.has_error):
            return None
        args = node.child_by_field_name('arguments')
        rows = [row for row in args.named_children if row.type != 'comment'] if args else []
        if len(rows) != 2:
            return None
        operands = []
        for row in rows:
            children = [child for child in row.children if child.type != 'comment']
            if row.type != 'argument' or row.child_by_field_name('name') or len(children) != 1:
                return None
            operands.append(children[0])
        first, second = operands
        if second.type != 'invocation_expression':
            return None
        function = second.child_by_field_name('function')
        name = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        if not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if (not any(row[0] in namespaces and (row[1] in self.byte_vector_returns or
                    row[1] in self.object_byte_vector_returns) for row in self.methods.get(spelling, ())) or
                not self.cli_extension_absent(spelling, bindings, namespaces) or
                not self.exact_byte_vector(second, method, owner, raw, codec, bindings, aliases, namespaces)):
            return None
        if first.type == 'member_access_expression':
            string_value = bindings.linq_source_member_value(first, method, owner, raw, codec, aliases)
        elif first.type == 'invocation_expression':
            inner = first.child_by_field_name('function')
            receiver = inner.child_by_field_name('expression') if inner and inner.type == 'member_access_expression' else None
            member = inner.child_by_field_name('name') if receiver else None
            if not member or member.type != 'identifier':
                return None
            name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
            if (not any(row[0] in namespaces and self.scalar_returns.get(row[1]) == 'string'
                        for row in self.methods.get(name, ())) or not self.cli_extension_absent(name, bindings, namespaces)):
                return None
            reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases)
            values = scalar_arguments(first, method, raw, codec, bindings, owner, aliases)
            if not reference or not reference[1].startswith('external::') or values is None:
                return None
            location = self.resolve_external_nominal(name, '@' + reference[1], len(values), namespaces, values, bindings)
            string_value = self.scalar_returns.get(location)
        else:
            return None
        return ScalarArguments(['string', 'byte[]'], [None, None]) if string_value == 'string' else None

    def exact_byte_vector_zero_call(self, invocation, receiver, method, owner, raw, codec, bindings, aliases, namespaces):
        """Select an exact byte[] extension or a proved sole object fallback."""
        if self.static_import or not namespaces or invocation.has_error:
            return None
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        name = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        if not name or name.type != 'identifier' or not args or any(c.type != 'comment' for c in args.named_children):
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = self.methods.get(spelling, ())
        has_exact = any(row[7] == 'byte[]' for row in rows)
        has_object = any(row[2] == 'object' and row[10] and list(row[10]) == ['object'] for row in rows)
        if (spelling in ARRAY_MEMBERS | OBJECT_MEMBERS or not (has_exact or has_object) or
                not self.cli_extension_absent(spelling, bindings, namespaces)):
            return None
        if not has_exact:
            # The missing family is a declared identifier (including a
            # definitely-positive pattern). Filter out non-array roots before
            # doing additional scope and metadata checks for object extensions.
            if receiver.type == 'identifier':
                root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
                if not root or root[0] != 'type' or root[1][1] != '#byte[]':
                    return None
            elif receiver.type == 'invocation_expression':
                # Only exact zero-object source vector producers enter
                # the nested proof. Unknown invocation returns stay opaque.
                f = receiver.child_by_field_name('function')
                n = f.child_by_field_name('name') if f and f.type == 'member_access_expression' else None
                if not n or n.type != 'identifier' or not any(
                        row[1] in self.object_byte_vector_returns for row in
                        self.methods.get(raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@'), ())):
                    return None
            else:
                return None
            from csharp_assembly_types import valid_extension_namespace
            array = bindings.external_types.get('System.Array')
            # The fallback uses the genuine CLR reference conversion
            # array -> Object, never a guessed List<T> or an unknown receiver.
            if (not self.global_scope_complete or not bindings.source_extension_inventory_complete or
                    '' not in namespaces or any(not valid_extension_namespace(scope) for scope in namespaces) or
                    any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) or
                    not array or not array[1] or array[1][0] != 'System.Object'):
                return None
        for typename in ('System.Array', 'System.Object'):
            info = bindings.external_types.get(typename)
            if not info or info[0] != 'class' or typename in bindings.types or spelling in info[2]:
                return None
        exact, fallback, visible = [], [], set()
        for row in rows:
            if row[0] not in namespaces or row[8] and row[9] > 0:
                continue
            if row[2] in PRIMITIVES - {'object'}:
                continue
            signature = row[10]
            if (not signature and row[1] in self.private_byte_vector_zero and
                    row[1][0] == owner and bindings.source_extension_inventory_complete):
                from csharp_scalar_binding import ScalarSignature
                signature = ScalarSignature(['byte[]'], ['receiver'], [False])
            if (not signature or signature.params or signature.generic_arity or any(signature.modes) or
                    len(signature) != 1 or signature[0] not in ('byte[]', 'object')):
                return None
            visible.add(row[0])
            if signature[0] == 'byte[]':
                exact.append(row[1])
            else:
                fallback.append(row[1])
        selected = exact if exact else fallback if not has_exact else []
        if (len(selected) == 1 and len(visible) == 1 and
                self.exact_byte_vector(receiver, method, owner, raw, codec, bindings, aliases, namespaces)):
            return selected[0]
        return None

    def enumerable_action_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Match exact IEnumerable<T> or proved source keyed collection with Action<T>."""
        from csharp_receiver_binding import generic_parts

        if (not (self.enumerable_actions or self.hashset_actions) or self.static_import or not namespaces or invocation.has_error):
            return None
        function = invocation.child_by_field_name('function')
        if not function or function.type != 'member_access_expression':
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if spelling in OBJECT_MEMBERS:
            return None
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if not any(row[1] in self.enumerable_actions or row[1] in self.hashset_actions for row in rows):
            return None
        definition = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        if (method.type == 'method_declaration' and receiver.type == 'identifier' and
                bindings.external_types.get(definition, (None,))[0] == 'interface' and
                definition not in bindings.types and bindings.external_extension_safe(
                    (owner, 'external::' + definition), spelling)):
            opened = open_enumerable_action(invocation, receiver, method, owner, raw, codec, bindings, aliases)
            if opened:
                # The same open method slot T was proved on the receiver
                # and callback. Never substitute its constraint as actual T.
                candidates = []
                for row in rows:
                    if row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)):
                        continue
                    shape = self.array_shapes.get(row[1])
                    if not shape or shape[1] != 1:
                        return None
                    if shape[0] in ('array', 'concrete_collection', 'object_sequence'):
                        continue
                    if row[1] not in self.enumerable_actions:
                        return None
                    candidates.append(row)
                if len(candidates) != 1:
                    return None
                expression, parameter, effective, proved_calls = opened
                if effective:
                    bindings.contextual_parameters[expression.id] = parameter, effective
                    # Commit the inner argument proofs only after selecting
                    # the outer Action<T> extension and validating all uses
                    # of its constrained contextual parameter.
                    bindings.proven_constrained_action_calls.update(
                        (call_id, (effective, values)) for call_id, values in proved_calls.items())
                return [(invocation, name, candidates[0][1])]
        interfaces = frozenset('System.Collections.Generic.' + name + chr(96) + '1' for name in
                               ('IEnumerable', 'IList', 'ICollection', 'IReadOnlyList', 'IReadOnlyCollection'))
        hashset = 'System.Collections.Generic.HashSet' + chr(96) + '1'
        reference = (bindings.declared_nominal_collection_reference(receiver, method, owner, raw, codec,
                                                                     aliases, interfaces | {hashset}, allow_nominal=True) or
                     bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases))
        if not reference and receiver.type == 'invocation_expression':
            reference = bindings.linq_cast_sequence_reference(receiver, method, owner, raw, codec, aliases, namespaces)
        if not reference:
            reference = bindings.framework_external_array_where_reference(receiver, method, owner, raw, codec, aliases, namespaces)
        if not reference and receiver.type in ('identifier', 'member_access_expression'):
            value = bindings.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            value_parts = generic_parts(value) if value else None
            if value_parts and value_parts[0] == '@external::' + hashset:
                reference = owner, value[1:]
        parts = generic_parts(reference[1]) if reference else None
        hashset_slot = (bindings.nominal_sequence_element('@' + reference[1], spelling)
                        if parts and parts[0] == 'external::' + hashset else None)
        if parts and parts[0] == 'external::' + hashset and (
                not hashset_slot or not bindings.exact_pair_slot(owner, hashset_slot)):
            return None
        interface_slot = bindings.external_interface_sequence_element(reference, spelling)
        if hashset_slot:
            slot = hashset_slot
        elif interface_slot:
            slot = interface_slot
        elif parts and parts[0] == 'external::' + definition and len(parts[1]) == 1:
            slot = parts[1][0]
        else:
            # The custom source class must have a complete closed
            # KeyedCollection<TKey,TItem> path and no same-named instance
            # member. Both the declaration and generic CLI interface slots
            # determine its element type, not the legacy collection suffix.
            root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
            source = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if not source or not source[1].startswith('global::'):
                value = bindings.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
                source = (owner, value[1:]) if value and value.startswith('@global::') else None
            slot = bindings.keyed_collection_element(source, spelling) if source else None
            if not slot or slot == '#object':
                return None
        if (bindings.external_types.get(definition, (None,))[0] != 'interface' or
                definition in bindings.types or not bindings.external_extension_safe(
                    (owner, 'external::' + definition), spelling)):
            return None
        element = slot[1:] if slot.startswith('#') else '@' + slot
        if element not in PRIMITIVES and not (slot.startswith('global::') and bindings.resolve((owner, slot)) or
                (interface_slot or hashset_slot) and slot.startswith('external::') and bindings.external_types.get(slot[10:], (None,))[0] == 'class'):
            return None
        shape = lambda_action_shape(invocation, element, method, owner, raw, codec, bindings, aliases, namespaces)
        if not shape or shape[0] != 1:
            return None
        pattern_only = (not shape[2] and (interface_slot or hashset_slot) and
                        pattern_only_action_parameter(invocation, element, method, owner, raw, codec, bindings, aliases, namespaces))
        if not shape[2] and not pattern_only:
            return None
        candidates, possible_namespaces, exact = [], set(), []
        for row in rows:
            if row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)):
                continue
            candidate = self.array_shapes.get(row[1])
            if not candidate or candidate[1] != 1:
                return None
            if candidate[0] in ('array', 'concrete_collection'):
                if hashset_slot and row[1] in self.hashset_actions:
                    exact.append(row)
                    possible_namespaces.add(row[0])
                # Neither this interface nor the verified KeyedCollection
                # ancestry has a reference conversion to these concrete types.
                continue
            if candidate[0] == 'object_sequence':
                # For T=object this competitor is applicable, but the
                # generic interface has identity receiver conversion.
                if element == 'object' or pattern_only:
                    possible_namespaces.add(row[0])
                continue
            if row[1] not in self.enumerable_actions:
                return None
            candidates.append(row)
            possible_namespaces.add(row[0])
        if hashset_slot and exact:
            # Identity conversion beats IEnumerable<T> and IEnumerable.
            candidates = exact
        if len(candidates) != 1 or len(possible_namespaces) != 1:
            return None
        if slot.startswith('global::') or slot == 'external::System.Reflection.PropertyInfo':
            arguments = invocation.child_by_field_name('arguments')
            argument = next(c for c in arguments.named_children if c.type == 'argument')
            expression = next(c for c in argument.named_children if c.type == 'lambda_expression')
            parameter = expression.child_by_field_name('parameters')
            parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
            proved = (parameter_name, (owner, slot))
            if slot.startswith('global::'):
                bindings.contextual_parameters[expression.id] = proved
            else:
                bindings.attribute_action_parameters[expression.id] = proved
        return [(invocation, name, candidates[0][1])]

    def concurrent_bag_sequence_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Exact closed bag + List<T> overload, with identity method-slot inference."""
        from csharp_receiver_binding import generic_parts
        from csharp_assembly_types import valid_extension_namespace
        if (not self.concurrent_bag_sequence_shapes or self.static_import or invocation.has_error or
                not namespaces or '' not in namespaces or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or
                any(not valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports)):
            return None
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        candidates = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if (not any(row[1] in self.concurrent_bag_sequence_shapes for row in candidates) or
                spelling in OBJECT_MEMBERS or not cli_extension_absent(spelling, bindings, namespaces)):
            return None
        bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
        root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        slots = generic_parts(reference[1]) if reference else None
        if (not slots or slots[0] != 'external::' + bag or len(slots[1]) != 1 or
                bag in bindings.types or not bindings.external_extension_safe((owner, slots[0]), spelling)):
            return None
        slot = slots[1][0]
        # A nominal source class cannot be a base class of genuine CLR
        # List<T>. The ordinary argument conversion may nevertheless use
        # user-defined operators, so exclude them on both complete class
        # paths before ruling out the competing plain T overload.
        source = bindings.resolve((owner, slot)) if slot.startswith('global::') else None
        hierarchy = bindings.source_hierarchy(source) if source in bindings.classes else None
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        list_info = bindings.external_types.get(list_name)
        obj = bindings.external_types.get('System.Object')
        if (not hierarchy or hierarchy & bindings.user_conversions or not list_info or
                len(list_info) <= 14 or list_info[14] is not False or
                not obj or len(obj) <= 14 or obj[14] is not False):
            return None
        arguments = [c for c in args.named_children if c.type != 'comment']
        children = [c for c in arguments[0].children if c.type != 'comment'] if len(arguments) == 1 else []
        if (len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name') or
                len(children) != 1 or children[0].type not in ('identifier', 'invocation_expression')):
            return None
        actual = bindings.source_same_owner_list_argument(children[0], method, owner, raw, codec, aliases)
        if not actual or bindings.nominal_sequence_element('@' + actual[1]) != slot:
            return None
        parts = generic_parts(actual[1])
        if not parts or parts[0] != 'external::' + list_name or parts[1] != [slot]:
            return None
        possible = []
        for row in candidates:
            shape = self.concurrent_bag_sequence_shapes.get(row[1])
            if shape == 'item':
                continue
            if shape != 'sequence':
                return None
            possible.append(row)
        return [(invocation, name, possible[0][1])] if len(possible) == 1 else None

    def closed_dictionary_identity_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Bind a closed CLR Dictionary extension only with identity arguments."""
        from csharp_receiver_binding import generic_parts
        from csharp_assembly_types import valid_extension_namespace
        if (not self.closed_dictionary_signatures or self.static_import or invocation.has_error or
                not namespaces or '' not in namespaces or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or
                any(not valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports)):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type not in ('identifier', 'member_access_expression', 'invocation_expression') or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        candidates = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if (not any(row[1] in self.closed_dictionary_signatures for row in candidates) or
                spelling in OBJECT_MEMBERS or not cli_extension_absent(spelling, bindings, namespaces)):
            return None
        definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        def exact_dictionary(node):
            if node.type == 'invocation_expression':
                value = bindings.source_instance_dictionary_result(node, method, owner, raw, codec, aliases)
                return (owner, value[1:]) if value else None
            return bindings.declared_dictionary_reference(node, method, owner, raw, codec, aliases)

        reference = exact_dictionary(receiver)
        slots = generic_parts(reference[1]) if reference else None
        if (not slots or slots[0] != 'external::' + definition or len(slots[1]) != 2 or
                definition in bindings.types or
                not bindings.external_extension_safe((owner, slots[0]), spelling)):
            return None
        values = ['@' + reference[1]]
        for argument in arguments.named_children:
            if argument.type == 'comment':
                continue
            children = [c for c in argument.children if c.type != 'comment']
            if (argument.type != 'argument' or argument.child_by_field_name('name') or
                    len(children) != 1 or children[0].type not in ('identifier', 'member_access_expression', 'invocation_expression')):
                return None
            ref = exact_dictionary(children[0])
            if not ref or ref[1] != reference[1]:
                return None
            values.append('@' + ref[1])
        count = len(values) - 1
        possible = []
        for row in candidates:
            if row[8] and (count < row[9] or count > row[3] and not (row[10] and row[10].params)):
                continue
            # Extension receiver conversions do not use user-defined
            # operators. A proven non-object primitive receiver (including
            # CLR string) cannot accept a closed CLR Dictionary reference.
            signature = row[10]
            if (row[2] in PRIMITIVES - {'object'} and signature and signature[0] == row[2] and
                    not signature.generic_arity and not signature.params and not any(signature.modes)):
                continue
            shape = self.closed_dictionary_signatures.get(row[1])
            # An unknown visible declaration could have nearer lexical
            # precedence, infer generic arguments, or supply a conversion.
            if shape is None:
                return None
            if tuple(values) != shape:
                return None  # Do not infer a generic conversion between distinct closed types.
            possible.append(row)
        return [(invocation, name, possible[0][1])] if len(possible) == 1 else None

    def dictionary_projection_action_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Choose exact Dictionary nested collection extension over interface conversions."""
        if (not self.dictionary_projection_actions or self.static_import or not namespaces or
                not self.global_scope_complete or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        function = invocation.child_by_field_name('function')
        if not function or function.type != 'member_access_expression':
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'member_access_expression' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if not any(row[1] in self.dictionary_projection_actions for row in rows):
            return None
        from csharp_assembly_types import valid_extension_namespace
        if (spelling in OBJECT_MEMBERS or not bindings.source_extension_inventory_complete or
                '' not in namespaces or any(not valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) or
                not cli_extension_absent(spelling, bindings, namespaces)):
            return None
        projection = bindings.concrete_dictionary_projection_element(receiver, spelling, method, owner, raw, codec, aliases)
        if not projection:
            return None
        title, slot = projection
        element = slot[1:] if slot.startswith('#') else '@' + slot
        source_element = slot.startswith('global::') and bindings.resolve((owner, slot))
        struct_assignment = False
        if not source_element:
            # A concrete struct key can participate only in an exact
            # assignment to a captured writable source property/field.
            args = invocation.child_by_field_name('arguments')
            arg_rows = [c for c in args.named_children if c.type != 'comment'] if args else []
            values = [c for c in arg_rows[0].children if c.type != 'comment'] if len(arg_rows) == 1 and arg_rows[0].type == 'argument' and not arg_rows[0].child_by_field_name('name') else []
            selector = values[0] if len(values) == 1 and values[0].type == 'lambda_expression' else None
            parameter, body = (selector.child_by_field_name('parameters'), selector.child_by_field_name('body')) if selector else (None,None)
            if (slot.startswith('external::') and parameter and parameter.type == 'implicit_parameter' and body and
                    body.type == 'assignment_expression' and not selector.has_error):
                lhs, rhs = body.child_by_field_name('left'), body.child_by_field_name('right')
                struct_assignment = bool(lhs and rhs and rhs.type == 'identifier' and
                    any(c.type == '=' for c in body.children) and
                    raw[rhs.start_byte:rhs.end_byte] == raw[parameter.start_byte:parameter.end_byte] and
                    bindings.exact_source_struct_assignment_target(lhs, method, owner, raw, codec, aliases, element))
            if not struct_assignment:
                return None
        # Direct source getters/writes or a proved source copy constructor
        # exclude Action<object>. External element methods remain separate.
        shape = lambda_action_shape(invocation, element, method, owner, raw, codec, bindings, aliases)
        if not shape or shape[0] != 1:
            return None
        copy_arguments = source_copy_callback_shape(invocation, element, method, owner, raw, codec, bindings, aliases)
        if not shape[2] and copy_arguments is None and not struct_assignment:
            return None
        exact, visible = [], set()
        for row in rows:
            if row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)):
                continue
            candidate = self.array_shapes.get(row[1])
            if not candidate or candidate[1] != 1:
                return None
            if candidate[0] == 'array':
                continue
            if candidate[0] == 'concrete_collection':
                if self.dictionary_projection_actions.get(row[1]) == title:
                    exact.append(row)
                    visible.add(row[0])
                continue
            if candidate[0] == 'object_sequence':
                # Retain the namespace even if Action<object> cannot bind.
                visible.add(row[0])
                continue
            if candidate[0] != 'interface':
                return None
            visible.add(row[0])
        if len(exact) != 1 or len(visible) != 1:
            return None
        arguments = invocation.child_by_field_name('arguments')
        argument = next(c for c in arguments.named_children if c.type == 'argument')
        expression = next(c for c in argument.named_children if c.type == 'lambda_expression')
        parameter = expression.child_by_field_name('parameters')
        parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        bindings.contextual_parameters[expression.id] = parameter_name, (owner, slot)
        if copy_arguments:
            bindings.proven_nominal_arguments.update(copy_arguments)
        return [(invocation, name, exact[0][1])]

    def dictionary_action_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Bind a proved dictionary Action<T> and retain any proved contextual call."""
        from csharp_scalar_binding import scalar_arguments

        projection = self.dictionary_projection_action_call(invocation, method, owner, raw, codec, bindings, aliases, namespaces)
        if projection:
            return projection
        if (not self.enumerable_actions or self.static_import or not namespaces or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if not any(row[1] in self.enumerable_actions for row in rows):
            return None
        reference = bindings.declared_dictionary_reference(receiver, method, owner, raw, codec, aliases)
        if reference:
            # A newly admitted direct switch-section dictionary callback
            # requires complete lexical and CLI extension-name exclusion.
            # Ordinary block/parameter/property contexts keep their existing
            # proof; do not add a new global gate to unrelated cases.
            from csharp_assembly_types import valid_extension_namespace
            receiver_name = raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
            current = receiver.parent
            while current and current != method:
                if current.type == 'block' and bindings.local_declarations(current, raw, codec).get(receiver_name):
                    break
                if current.type == 'switch_section':
                    if bindings.local_declarations(current, raw, codec).get(receiver_name) and (
                            not self.global_scope_complete or not bindings.source_extension_inventory_complete or
                            '' not in namespaces or any(not valid_extension_namespace(scope) for scope in namespaces) or
                            any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) or
                            not cli_extension_absent(spelling, bindings, namespaces)):
                        return None
                    break
                current = current.parent
        element = bindings.dictionary_linq_element(reference, spelling, allow_nominal_slots=True)
        if not element:
            return None
        args = [c for c in arguments.named_children if c.type != 'comment']
        if len(args) != 1 or args[0].type != 'argument' or args[0].child_by_field_name('name'):
            return None
        children = [c for c in args[0].children if c.type != 'comment']
        if len(children) != 1 or children[0].type != 'lambda_expression':
            return None
        expression = children[0]
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if not parameter or parameter.type != 'implicit_parameter' or not body:
            return None
        parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        pair_ref = owner, element
        # A statement-shaped lambda with a proved Key/Value getter excludes
        # Action<object>. The outer call need not have an indexable inner call.
        shape = lambda_action_shape(invocation, '@' + element, method, owner, raw, codec, bindings, aliases)
        if not shape or shape[0] != 1 or not shape[2]:
            return None
        candidates = []
        for row in rows:
            if row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)):
                continue
            shape = self.array_shapes.get(row[1])
            if not shape or shape[1] != 1:
                return None
            if shape[0] in ('array', 'concrete_collection', 'object_sequence'):
                continue
            if row[1] not in self.enumerable_actions:
                return None
            candidates.append(row)
        if len(candidates) != 1:
            return None
        # The unique source extension and nominal pair parameter are proved.
        # Preserve the old stricter inner source-extension proof if present.
        def outer_result(extra=()):
            bindings.contextual_parameters[expression.id] = parameter_name, pair_ref
            return [(invocation, name, candidates[0][1]), *extra]

        if body.type != 'invocation_expression':
            return outer_result()
        selector, inner_args = body.child_by_field_name('function'), body.child_by_field_name('arguments')
        if not selector or selector.type != 'member_access_expression' or not inner_args:
            return outer_result()
        captured, inner_name = selector.child_by_field_name('expression'), selector.child_by_field_name('name')
        if not inner_name or inner_name.type != 'identifier':
            return None
        inner = raw[inner_name.start_byte:inner_name.end_byte].decode(codec).removeprefix('@')
        if not any(row[0] in namespaces for row in self.methods.get(inner, ())):
            return outer_result()
        if (not captured or captured.type != 'identifier' or
                raw[captured.start_byte:captured.end_byte].decode(codec).removeprefix('@') == parameter_name):
            return None
        captured_ref = bindings.external_expression_reference(captured, method, owner, raw, codec, aliases)
        if not captured_ref:
            value = bindings.linq_source_member_value(captured, method, owner, raw, codec, aliases)
            captured_ref = (owner, value[1:]) if value and value.startswith('@external::') else None
        if not captured_ref or not captured_ref[1].startswith('external::'):
            return None
        values = scalar_arguments(body, method, raw, codec, bindings, owner, aliases,
                                  contextual_pair=(expression, parameter_name, pair_ref))
        if values is None:
            return None
        target = self.resolve_external_nominal(inner, '@' + captured_ref[1], len(values), namespaces, values, bindings)
        return outer_result(((body, inner_name, target),)) if target else None

    def typed_lambda_local_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Exact scalar extension or one return hop from an explicit lambda local."""
        if (self.static_import or not namespaces or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if spelling not in self.methods:
            return None
        current = invocation.parent
        while current and current != method and current.type not in (
                'lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression'):
            current = current.parent
        if not current or current == method or current.type not in ('lambda_expression', 'anonymous_method_expression'):
            return None
        if receiver.type == 'identifier':
            primitive = lambda_local_primitive_type(receiver, method, raw, codec, bindings)
            # An explicit local's static type is independent of its
            # delegate; ordinary literal arguments can be proved exactly
            # without inferring that delegate or captured values.
            from csharp_scalar_binding import positional_literal_arguments
            values = positional_literal_arguments(invocation, raw, codec)
            if values is None or any(value not in PRIMITIVES | {'null'} for value in values):
                return None
        elif receiver.type == 'invocation_expression':
            inner, inner_args = receiver.child_by_field_name('function'), receiver.child_by_field_name('arguments')
            root = inner.child_by_field_name('expression') if inner and inner.type == 'member_access_expression' else None
            # One zero-argument scalar-return hop from the same explicit
            # local. The outer arguments must be independently exact
            # positional literals, not invented callback captures.
            if (not root or root.type != 'identifier' or not inner_args or
                    any(c.type != 'comment' for c in inner_args.named_children)):
                return None
            selected = self.typed_lambda_local_call(receiver, method, owner, raw, codec, bindings, aliases, namespaces)
            primitive = self.scalar_returns.get(selected[0][2]) if selected else None
            from csharp_scalar_binding import positional_literal_arguments
            values = positional_literal_arguments(invocation, raw, codec)
            if values is None or any(value not in PRIMITIVES | {'null'} for value in values):
                return None
        else:
            return None
        if not primitive:
            return None
        target = self.resolve(spelling, primitive, len(values), namespaces, values, bindings=bindings, require_applicable=True)
        return [(invocation, name, target)] if target else None

    def anonymous_object_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Bind object-only extensions on an exact anonymous value, without a member-type guess."""
        from csharp_anonymous_binding import anonymous_local_initializer, anonymous_properties_syntax

        if (self.static_import or not namespaces or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if (not receiver or not name or name.type != 'identifier' or
                any(c.type != 'comment' for c in arguments.named_children)):
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        visible = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        generic = [row for row in visible if row[1] in self.anonymous_generic_zero_shapes]
        if not generic and not any(row[2] == 'object' for row in visible):
            return None
        initializer = anonymous_local_initializer(receiver, method, raw, codec, bindings, aliases)
        entries = anonymous_properties_syntax(initializer, raw, codec)
        if entries is None or any(property[0] == spelling for property in entries):
            return None
        # A sole visible unconstrained this T method infers the anonymous
        # type by identity. No other overload, instance member, alias or
        # assembly extension may compete for this new proof.
        if (len(generic) == len(visible) == 1 and self.global_scope_complete and
                bindings.source_extension_inventory_complete and
                self.cli_extension_absent(spelling, bindings, namespaces) and
                bindings.external_extension_safe((owner, 'external::System.Object'), spelling)):
            if receiver.type != 'identifier' or (not bindings.positive_pattern_kind(receiver, method, raw, codec) and
                    not bindings.visible_out_declaration(receiver, method, raw, codec)):
                return [(invocation,name,generic[0][1])]
        # Anonymous types are sealed reference types with Object ancestry.
        # Their exact property types are irrelevant to zero-argument object
        # extension applicability. Unknown/generic overloads still block it.
        target = self.resolve(spelling, 'object', 0, namespaces, [], bindings=bindings, require_applicable=True)
        return [(invocation, name, target)] if target else None

    def source_this_external_zero_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Zero-argument extension on source this with an exact CLR class upcast."""
        from csharp_receiver_binding import static_scope
        if (self.static_import or not namespaces or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration') or
                owner not in bindings.classes or owner in bindings.incomplete_type_bases or
                '+' in owner or chr(96) in owner or static_scope(method, raw, codec)):
            return None
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or any(
                c.type != 'comment' for c in args.named_children):
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'this' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if (not rows or not bindings.unshadowed_qualifier(owner, spelling, require_type_name=False) or
                not cli_extension_absent(spelling, bindings, namespaces) or
                not bindings.source_extension_inventory_complete):
            return None
        current = invocation.parent
        while current != method:
            if not current or current.type == 'local_function_statement' or current.type in (
                    'lambda_expression', 'anonymous_method_expression') and any(c.type == 'modifier' and
                    raw[c.start_byte:c.end_byte].decode(codec) == 'static' for c in current.children):
                return None
            current = current.parent
        actual = '@global::' + owner
        candidates = []
        for row in rows:
            signature = row[10]
            if not signature or signature.generic_arity or signature.params or signature.constraints or any(signature.modes):
                return None
            if len(signature) != 1:
                # Required explicit argument excludes this ordinary
                # candidate; an optional competing shape needs proof.
                if not any(signature.optional[1:]) and len(signature) > 1:
                    continue
                return None
            formal = signature[0]
            if (not formal.startswith('@external::') or formal[11:] in bindings.types or
                    bindings.external_types.get(formal[11:], (None,))[0] != 'class' or
                    any(c in formal for c in ('<', '!', '~', '?', '['))):
                return None
            applicable = bindings.implicit_conversion(actual, formal)
            if applicable is True:
                candidates.append(row)
            elif applicable is not False:
                return None
        if len(candidates) != 1 or not bindings.conversion_safe((actual, candidates[0][10][0])):
            return None
        return [(invocation, name, candidates[0][1])]

    def source_this_action_block_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Select an Action block on source this, excluding proved non-inferable Func<T>."""
        from csharp_receiver_binding import static_scope
        if (self.static_import or not namespaces or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration') or
                owner not in bindings.classes or owner in bindings.incomplete_type_bases or
                '+' in owner or chr(96) in owner or static_scope(method, raw, codec)):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'this' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces and
                not (row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)))]
        if not rows or not bindings.unshadowed_qualifier(owner, spelling, require_type_name=False):
            return None
        delegate = bindings.external_types.get('System.Action')
        if (not delegate or delegate[0] != 'class' or tuple(delegate[1][:1]) != ('System.MulticastDelegate',) or
                'System.Action' in bindings.types or len(delegate) <= 19 or delegate[19] is None or tuple(delegate[19]) != ()):
            return None
        args = [c for c in arguments.named_children if c.type != 'comment']
        if len(args) != 1 or args[0].type != 'argument' or args[0].child_by_field_name('name'):
            return None
        values = [c for c in args[0].children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'lambda_expression':
            return None
        expression = values[0]
        parameters, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if (not parameters or parameters.type != 'parameter_list' or
                any(c.type != 'comment' for c in parameters.named_children) or
                not body or body.type != 'block' or any(c.type in ('modifier', 'async') for c in expression.children)):
            return None
        # Nested function results are independent of the outer block's
        # return inference. A void block cannot infer T in Func<T>.
        pending = [body]
        while pending:
            child = pending.pop()
            if child.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement'):
                continue
            if child.type == 'yield_statement' or child.type == 'return_statement' and any(
                    c.type != 'comment' for c in child.named_children):
                return None
            pending.extend(child.named_children)
        current = invocation.parent
        while current != method:
            if not current or current.type == 'local_function_statement':
                return None
            if current.type in ('lambda_expression', 'anonymous_method_expression') and any(
                    c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                    for c in current.children):
                return None
            current = current.parent
        actual = '@global::' + owner
        candidates = []
        for row in rows:
            if row[1] in self.zero_input_func_shapes:
                continue
            signature = row[10]
            if (not signature or len(signature) < 2 or signature.params or signature.generic_arity or
                    any(signature.modes) or signature[1] != '@external::System.Action' or
                    not all(signature.optional[2:]) or not signature[0].startswith('@external::') or
                    bindings.external_types.get(signature[0][11:], (None,))[0] != 'class' or
                    signature[0][11:] in bindings.types or not bindings.implicit_conversion(actual, signature[0])):
                return None
            candidates.append(row)
        if len(candidates) != 1 or not bindings.conversion_safe((actual, candidates[0][10][0])):
            return None
        return [(invocation, name, candidates[0][1])]

    def source_this_named_action_assignment_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """A complete named string/Action/int/bool extension group on CLR-derived this."""
        from csharp_assembly_types import valid_extension_namespace
        from csharp_receiver_binding import static_scope
        from csharp_scalar_binding import numeric_literal_type

        if (self.static_import or not self.global_scope_complete or not namespaces or '' not in namespaces or
                not bindings.source_extension_inventory_complete or invocation.has_error or method.has_error or
                method.type != 'method_declaration' or owner not in bindings.classes or
                '+' in owner or chr(96) in owner or static_scope(method, raw, codec) or
                any(not valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports)):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        member = function.child_by_field_name('name') if receiver else None
        if not receiver or receiver.type != 'this' or not member or member.type != 'identifier' or not arguments:
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(name, ()) if row[0] in namespaces]
        if len(rows) != 1 or name in OBJECT_MEMBERS or not self.cli_extension_absent(name, bindings, namespaces):
            return None
        signature = rows[0][10]
        if (not signature or signature.params or signature.generic_arity or signature.constraints or any(signature.modes) or
                list(signature[1:]) != ['string', '@external::System.Action', 'int', 'bool'] or
                not signature[0].startswith('@external::') or not all(signature.names) or
                len(set(signature.names)) != len(signature) or
                any(c in signature[0] for c in ('<', '!', '~', '?', '['))):
            return None
        formal = signature[0][11:]
        delegate = bindings.external_types.get('System.Action')
        if (not delegate or delegate[0] != 'class' or delegate[1][:1] != ('System.MulticastDelegate',) or
                'System.Action' in bindings.types or len(delegate) <= 19 or delegate[19] is None or tuple(delegate[19]) != ()):
            return None
        # Prove a real class upcast, never an interface/implicit user
        # conversion or a missing/hidden source or CLR instance method.
        current, seen = owner, set()
        while current in bindings.classes:
            key = current, name
            if (current in seen or current in bindings.incomplete_type_bases or key in bindings.scalar_members or
                    key in bindings.scalar_result_methods or key in bindings.method_returns or
                    key in bindings.members or key in bindings.nested_names):
                return None
            seen.add(current)
            base = bindings.bases.get(current)
            if not base:
                return None
            if base[1].startswith('external::'):
                current = base[1][10:]
                break
            current = bindings.resolve(base, base=True)
        else:
            return None
        reached = False
        while current:
            info = bindings.external_types.get(current)
            if (current in seen or current in bindings.types or not info or info[0] != 'class' or name in info[2]):
                return None
            seen.add(current)
            reached |= current == formal
            if current == 'System.Object':
                break
            current = info[1][0] if info[1] else None
        if not reached or current != 'System.Object':
            return None

        # This call occurs in the actual instance method, not an anonymous
        # or local-function capture with another implicit target or scope.
        current = invocation.parent
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                'query_expression', 'for_statement', 'foreach_statement', 'catch_clause'):
                return None
            current = current.parent
        if current != method:
            return None

        def exact_parameter(node, expected):
            if not node or node.type != 'identifier':
                return False
            spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            parameters = method.child_by_field_name('parameters')
            matches = [p for p in parameters.named_children if p.type == 'parameter' and
                       (n := p.child_by_field_name('name')) and raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == spelling] if parameters else []
            if (len(matches) != 1 or any(c.type == 'modifier' for c in matches[0].named_children) or
                    bindings.value_type(matches[0].child_by_field_name('type'), raw, codec, owner, method, aliases) != expected):
                return False
            root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
            reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
            return bool(reference and reference[1] == '#' + expected)

        arguments_by_name = {}
        for argument in arguments.named_children:
            if argument.type == 'comment':
                continue
            identifier = argument.child_by_field_name('name') if argument.type == 'argument' else None
            parts = [c for c in argument.children if c.type != 'comment']
            if (not identifier or identifier.type != 'identifier' or len(parts) != 3 or
                    parts[0] != identifier or parts[1].type != ':'):
                return None
            label = raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
            if label in arguments_by_name:
                return None
            arguments_by_name[label] = parts[2]
        if set(arguments_by_name) != set(signature.names[1:]):
            return None
        key, action, interval, force = (arguments_by_name[label] for label in signature.names[1:])
        if (key.type != 'interpolated_string_expression' or interval.type != 'integer_literal' or
                numeric_literal_type('integer_literal', raw[interval.start_byte:interval.end_byte].decode(codec)) != 'int' or
                not exact_parameter(force, 'bool') or action.type != 'lambda_expression' or
                any(c.type in ('modifier', 'async') for c in action.children)):
            return None
        holes = [c for c in key.named_children if c.type == 'interpolation']
        if len(holes) != 1:
            return None
        capture = [c for c in holes[0].named_children if c.type not in ('interpolation_brace', 'comment')]
        if len(capture) != 1 or not exact_parameter(capture[0], 'string'):
            return None
        parameters, body = action.child_by_field_name('parameters'), action.child_by_field_name('body')
        if (not parameters or parameters.type != 'parameter_list' or any(c.type != 'comment' for c in parameters.named_children) or
                not body or body.type != 'assignment_expression'):
            return None
        operator = body.child_by_field_name('operator')
        lhs, rhs = body.child_by_field_name('left'), body.child_by_field_name('right')
        if (not operator or operator.type != '=' or not lhs or lhs.type != 'member_access_expression' or
                not exact_parameter(rhs, 'string')):
            return None
        index, prop = lhs.child_by_field_name('expression'), lhs.child_by_field_name('name')
        if not index or index.type != 'element_access_expression' or not prop or prop.type != 'identifier':
            return None
        collection, subscript = index.child_by_field_name('expression'), index.child_by_field_name('subscript')
        items = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
        values = [c for c in items[0].children if c.type != 'comment'] if len(items) == 1 and items[0].type == 'argument' else []
        if (not collection or collection.type != 'identifier' or len(values) != 1 or
                not exact_parameter(values[0], 'string') or
                raw[values[0].start_byte:values[0].end_byte] != raw[capture[0].start_byte:capture[0].end_byte]):
            return None
        # C# assignment is a statement expression, so the lambda is
        # void-compatible independently of the assignment's value type.
        # The sole exact Action formal and captured parameters establish
        # the outer invocation; never infer an inner indexer/property edge
        # or its type from this proof.
        return [(invocation, member, rows[0][1])]

    def source_this_func_getter_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Select a zero-input Func<T> on source this in an exact value getter."""
        from csharp_receiver_binding import static_scope
        if (not self.zero_input_func_result_shapes or self.static_import or not namespaces or invocation.has_error or
                method.type != 'property_declaration' or owner not in bindings.classes or
                owner in bindings.incomplete_type_bases or '+' in owner or chr(96) in owner or
                static_scope(method, raw, codec)):
            return None
        arrow = invocation.parent
        accessor = arrow.parent if arrow and arrow.type == 'arrow_expression_clause' else None
        if (not accessor or accessor.type != 'accessor_declaration' or not accessor.parent or
                accessor.parent.parent != method or not any(c.type == 'get' for c in accessor.children)):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'this' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces and
                not (row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)))]
        candidates = [row for row in rows if row[1] in self.zero_input_func_result_shapes]
        if len(candidates) != 1 or not bindings.unshadowed_qualifier(owner, spelling, require_type_name=False):
            return None
        candidate = candidates[0]
        formal = self.zero_input_func_result_shapes[candidate[1]]
        actual = '@global::' + owner
        if (not bindings.implicit_conversion(actual, formal) or not bindings.conversion_safe((actual, formal))):
            return None
        args = [c for c in arguments.named_children if c.type != 'comment']
        if len(args) != 1 or args[0].type != 'argument' or args[0].child_by_field_name('name'):
            return None
        values = [c for c in args[0].children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'lambda_expression':
            return None
        expression = values[0]
        parameters, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if (not parameters or parameters.type != 'parameter_list' or
                any(c.type != 'comment' for c in parameters.named_children) or
                not body or any(c.type in ('modifier', 'async') for c in expression.children)):
            return None
        if body.type == 'block':
            statements = [c for c in body.named_children if c.type != 'comment']
            final = statements[-1] if statements else None
            if not final or final.type != 'return_statement' or final.has_error:
                return None
            # Require a single outer value return in the final statement.
            # Nested function returns are not part of this lambda's result.
            pending = [body]
            while pending:
                child = pending.pop()
                if child.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement'):
                    continue
                if child.type in ('yield_statement', 'goto_statement', 'labeled_statement') or (
                        child.type == 'return_statement' and child != final):
                    return None
                pending.extend(child.named_children)
            children = [c for c in final.named_children if c.type != 'comment']
            body = children[0] if len(children) == 1 else None
        if not body or body.type not in ('identifier', 'member_access_expression') or body.has_error:
            return None
        expected = bindings.value_type(method.child_by_field_name('type'), raw, codec, owner, method, aliases)
        # These exact scalar/reference/vector getter types carry no uncertain
        # conversions or generic result slots.
        if expected not in PRIMITIVES | {'byte[]'}:
            return None
        if body.type == 'member_access_expression':
            receiver, member = body.child_by_field_name('expression'), body.child_by_field_name('name')
            if not receiver or not member or member.type != 'identifier':
                return None
            if receiver.type == 'base':
                # Start at the immediate base, not the hiding property on
                # the owner. Complete external/source ancestry is required.
                base = bindings.bases.get(owner)
                name_value = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                if not base:
                    return None
                if base[1].startswith('external::'):
                    info = bindings.external_types.get(base[1][10:])
                    value = bindings.external_member(base, name_value) if (
                        info and info[0] == 'class' and base[1][10:] not in bindings.types) else None
                else:
                    target = bindings.resolve(base, base=True)
                    value = bindings.scalar_member(target, name_value, owner, False, base, base_access=True) if target else None
                    if value is None and target:
                        found = bindings.source_class_external_getter(target, name_value, owner)
                        value = found[1][1:] if found and found[1].startswith('#') else None
            elif receiver.type == 'this':
                value = bindings.linq_source_member_value(body, method, owner, raw, codec, aliases)
            else:
                return None
        else:
            value = bindings.linq_source_member_value(body, method, owner, raw, codec, aliases)
        if value != expected:
            return None
        # A member-value expression is not a void statement expression,
        # and a single value return cannot convert to Action. Exclude only
        # exact zero-input Action competitors with the same receiver and
        # optional trailing arguments. Every other candidate is a blocker.
        for row in rows:
            if row is candidate:
                continue
            signature = row[10]
            delegate = bindings.external_types.get('System.Action')
            if (not signature or len(signature) < 2 or signature.params or signature.generic_arity or
                    any(signature.modes) or signature[0] != formal or signature[1] != '@external::System.Action' or
                    not all(signature.optional[2:]) or not delegate or delegate[0] != 'class' or
                    tuple(delegate[1][:1]) != ('System.MulticastDelegate',) or 'System.Action' in bindings.types or
                    len(delegate) <= 19 or delegate[19] is None or tuple(delegate[19]) != ()):
                return None
        return [(invocation, name, candidate[1])]

    def zero_action_this_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Prove a unique external-receiver extension with Action block and source this."""
        from csharp_receiver_binding import static_scope

        if (self.static_import or not namespaces or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration') or
                owner not in bindings.classes or owner in bindings.incomplete_type_bases or
                '+' in owner or chr(96) in owner or static_scope(method, raw, codec)):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces and
                not (row[8] and (2 < row[9] or 2 > row[3] and not (row[10] and row[10].params)))]
        # Do not treat a lambda as a normal already-typed argument when an
        # overload could instead target another delegate or expression tree.
        if len(rows) != 1:
            return None
        signature = rows[0][10]
        if (not signature or len(signature) != 3 or signature.generic_arity or signature.params or
                any(signature.modes) or signature[1] != '@external::System.Action' or
                not signature[2].startswith('@external::')):
            return None
        delegate = bindings.external_types.get('System.Action')
        expected = bindings.external_types.get(signature[2][11:])
        if (not delegate or delegate[0] != 'class' or tuple(delegate[1][:1]) != ('System.MulticastDelegate',) or
                'System.Action' in bindings.types or len(delegate) <= 19 or delegate[19] is None or
                tuple(delegate[19]) != () or not expected or expected[0] != 'class' or signature[2][11:] in bindings.types):
            return None
        args = [c for c in arguments.named_children if c.type != 'comment']
        if len(args) != 2:
            return None
        values = []
        for argument in args:
            children = [c for c in argument.children if c.type != 'comment']
            if argument.type != 'argument' or argument.child_by_field_name('name') or len(children) != 1:
                return None
            values.append(children[0])
        expression, instance = values
        if expression.type != 'lambda_expression' or instance.type != 'this':
            return None
        parameters, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if (not parameters or parameters.type != 'parameter_list' or
                any(c.type != 'comment' for c in parameters.named_children) or
                not body or body.type != 'block' or any(c.type in ('modifier', 'async') for c in expression.children)):
            return None
        current = invocation.parent
        while current != method:
            if not current or current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement'):
                return None
            current = current.parent
        pending = [body]
        while pending:
            child = pending.pop()
            if child.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'yield_statement'):
                return None
            if child.type == 'return_statement' and any(c.type != 'comment' for c in child.named_children):
                return None
            pending.extend(child.named_children)
        reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases)
        actual = '@' + reference[1] if reference and reference[1].startswith('external::') else None
        if not actual or signature[0] != actual:
            return None
        owner_type = '@global::' + owner
        if not bindings.implicit_conversion(owner_type, signature[2]):
            return None
        target = self.resolve_external_class(spelling, actual, 2, namespaces,
                                             ['@external::System.Action', owner_type], bindings)
        return [(invocation, name, target)] if target == rows[0][1] else None

    def list_enum_selector_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Prove List<T> and a direct source integral member explicitly cast to a source enum."""
        from csharp_receiver_binding import generic_parts
        from csharp_assembly_types import valid_extension_namespace

        if (not self.list_enum_selector_shapes or invocation.has_error or self.static_import or
                not namespaces or '' not in namespaces or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or
                any(not valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports)):
            return None
        function = invocation.child_by_field_name('function')
        receiver, name = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if (
            function and function.type == 'member_access_expression') else (None, None)
        if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if (not any(row[1] in self.list_enum_selector_shapes for row in rows) or
                spelling in OBJECT_MEMBERS or not cli_extension_absent(spelling, bindings, namespaces)):
            return None
        definition = 'System.Collections.Generic.List' + chr(96) + '1'
        reference = bindings.declared_nominal_collection_reference(receiver, method, owner, raw, codec, aliases,
                                                                    {definition}, allow_nominal=True)
        slots = generic_parts(reference[1]) if reference else None
        if (not slots or slots[0] != 'external::' + definition or len(slots[1]) != 1 or
                definition in bindings.types or
                not bindings.external_extension_safe((owner, slots[0]), spelling)):
            return None
        slot = slots[1][0]
        target = bindings.resolve((owner, slot)) if slot.startswith('global::') else None
        if target not in bindings.classes or bindings.type_parameters.get(target) or target in bindings.incomplete_type_bases:
            return None
        args = invocation.child_by_field_name('arguments')
        rows_args = [c for c in args.named_children if c.type != 'comment'] if args else []
        operands = [c for c in rows_args[0].children if c.type != 'comment'] if (
            len(rows_args) == 1 and rows_args[0].type == 'argument' and not rows_args[0].child_by_field_name('name')) else []
        expression = operands[0] if len(operands) == 1 and operands[0].type == 'lambda_expression' else None
        parameter = expression.child_by_field_name('parameters') if expression else None
        body = expression.child_by_field_name('body') if expression else None
        if (not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'cast_expression' or
                any(c.type in ('async', 'static') for c in expression.children)):
            return None
        kind, value = body.child_by_field_name('type'), body.child_by_field_name('value')
        if not kind or not value or value.type != 'member_access_expression':
            return None
        root, member = value.child_by_field_name('expression'), value.child_by_field_name('name')
        if not root or root.type != 'identifier' or not member or member.type != 'identifier':
            return None
        param_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        if raw[root.start_byte:root.end_byte].decode(codec).removeprefix('@') != param_name:
            return None
        enum = bindings.value_type(kind, raw, codec, owner, method, aliases)
        if not enum or not enum.startswith('@global::') or bindings.resolve((owner, enum[1:])) not in bindings.enum_members:
            return None
        member_name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if ((target, member_name) not in bindings.scalar_members or
                bindings.scalar_member(target, member_name, owner, False, (owner, slot)) not in
                ('sbyte', 'byte', 'short', 'ushort', 'int', 'uint', 'long', 'ulong')):
            return None
        candidates = []
        for row in rows:
            count = self.closed_positional_arities.get(row[1])
            if count is not None and count != 1:
                continue
            if row[1] not in self.list_enum_selector_shapes:
                return None
            candidates.append(row)
        if len(candidates) != 1:
            return None
        bindings.contextual_parameters[expression.id] = param_name, (owner, slot)
        return [(invocation, name, candidates[0][1])]

    def func_selector_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Prove every generic Func selector before emitting either outer or inner calls."""
        if (not self.func_selector_shapes or self.static_import or not namespaces or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if not any(row[1] in self.func_selector_shapes for row in rows):
            return None
        reference = (self.nominal_result_reference(receiver, method, owner, raw, codec, bindings, aliases, namespaces) or
                     bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases))
        if not reference or not reference[1].startswith('external::'):
            return None
        actual = '@' + reference[1]
        chain, current = set(), actual
        while current not in chain:
            info = bindings.external_types.get(current[11:])
            if not info or info[0] != 'class' or spelling in info[2] or current[11:] in bindings.types:
                return None
            chain.add(current)
            if current == '@external::System.Object':
                break
            if not info[1] or not info[1][0]:
                return None
            current = '@external::' + info[1][0]
        else:
            return None
        candidates = []
        for row in rows:
            formal = row[7]
            if (not formal or not formal.startswith('@external::') or
                    bindings.external_types.get(formal[11:], (None,))[0] != 'class'):
                return None
            if formal not in chain:
                continue
            shape = self.func_selector_shapes.get(row[1])
            if not shape or formal != actual:
                return None
            candidates.append((row[1], shape))
        if len(candidates) != 1:
            return None
        location, inputs = candidates[0]
        args = [c for c in arguments.named_children if c.type != 'comment']
        if len(args) != len(inputs):
            return None
        inner_calls = []
        for argument, input_type in zip(args, inputs):
            if argument.type != 'argument' or argument.child_by_field_name('name'):
                return None
            children = [c for c in argument.children if c.type != 'comment']
            if len(children) != 1:
                return None
            expression = children[0]
            if expression.type == 'identifier':
                if not declared_func_selector(expression, invocation, input_type, method, owner, raw, codec,
                                              bindings, aliases):
                    return None
                continue
            if expression.type != 'lambda_expression':
                return None
            parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
            if (not parameter or parameter.type != 'implicit_parameter' or not body or
                    any(c.type in ('async', 'static') for c in expression.children)):
                return None
            parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec)
            selected = self.func_selector_result_calls(body, parameter_name, input_type, method, owner,
                                                       raw, codec, bindings, aliases, namespaces)
            if selected is None:
                return None
            inner_calls.extend(selected)
        return [(invocation, name, location), *inner_calls]

    def func_selector_result_calls(self, body, parameter_name, input_type, method, owner, raw, codec,
                                   bindings, aliases, namespaces, tuple_item=False):
        """Prove each scalar selector leaf; a closed unnamed tuple can be an independent TResult."""
        if body.type == 'parenthesized_expression':
            children = [c for c in body.named_children if c.type != 'comment']
            return (self.func_selector_result_calls(children[0], parameter_name, input_type, method, owner,
                                                    raw, codec, bindings, aliases, namespaces, tuple_item)
                    if len(children) == 1 else None)
        if body.type == 'tuple_expression' and not tuple_item:
            entries = [c for c in body.named_children if c.type != 'comment']
            definition = 'System.ValueTuple' + chr(96) + str(len(entries))
            if (not 2 <= len(entries) <= 7 or bindings.external_types.get(definition, (None,))[0] != 'struct' or
                    definition in bindings.types):
                return None
            result = []
            for entry in entries:
                children = [c for c in entry.children if c.type != 'comment']
                if entry.type != 'argument' or entry.child_by_field_name('name') or len(children) != 1:
                    return None
                selected = self.func_selector_result_calls(children[0], parameter_name, input_type, method, owner,
                                                           raw, codec, bindings, aliases, namespaces, True)
                if selected is None:
                    return None
                result.extend(selected)
            return result
        if body.type != 'invocation_expression':
            return None
        selector = body.child_by_field_name('function')
        if not selector or selector.type != 'member_access_expression':
            return None
        value, inner_name = selector.child_by_field_name('expression'), selector.child_by_field_name('name')
        if not value or not inner_name or inner_name.type != 'identifier':
            return None
        bound = bindings.external_expression_reference(value, method, owner, raw, codec, aliases,
                                                       root=(parameter_name, (owner, input_type)))
        primitive = bound[1][1:] if bound and bound[1].startswith('#') else None
        if primitive not in PRIMITIVES:
            return None
        values = contextual_scalar_arguments(body, method, owner, raw, codec, bindings, aliases)
        if values is None:
            return None
        inner = raw[inner_name.start_byte:inner_name.end_byte].decode(codec).removeprefix('@')
        if inner == 'ToString' and not values and primitive in ('object', 'string'):
            nominal = 'external::System.Object' if primitive == 'object' else 'external::System.String'
            if bindings.external_scalar_method_result((owner, nominal), inner, values) != 'string':
                return None
            return [(body, inner_name, None)]
        target = self.resolve(inner, primitive, len(values), namespaces, values, bindings=bindings,
                              require_applicable=True)
        return [(body, inner_name, target)] if self.scalar_returns.get(target) in PRIMITIVES else None

    def nominal_result_reference(self, node, method, owner, raw, codec, bindings, aliases, namespaces, depth=0):
        """Preserve a verified nominal source extension result, directly or through var."""
        from csharp_receiver_binding import SCOPED_EXPRESSIONS
        from csharp_scalar_binding import scalar_arguments

        if (not node or depth > 12 or not self.nominal_returns or not namespaces or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        if node.type == 'identifier':
            spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            current = node.parent
            while current != method:
                if not current or current.type in SCOPED_EXPRESSIONS:
                    return None
                if current.type == 'block':
                    entry = bindings.local_declarations(current, raw, codec).get(spelling)
                    if entry:
                        statement, declaration, variables, variable = entry
                        kind = declaration.child_by_field_name('type')
                        if (statement.end_byte > node.start_byte or not kind or kind.type != 'implicit_type' or
                                len(variables) != 1 or bindings.global_var_alias or 'var' in bindings.simple_type_names or
                                any('var' in scope for scope in aliases.values()) or
                                any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                            return None
                        initializer = next((c for c in variable.named_children if c.type not in ('identifier', 'comment')), None)
                        return self.nominal_result_reference(initializer, method, owner, raw, codec, bindings, aliases,
                                                             namespaces, depth + 1)
                current = current.parent
            return None
        if node.type != 'invocation_expression' or node.has_error:
            return None
        function = node.child_by_field_name('function')
        if not function or function.type != 'member_access_expression':
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if not any(row[1] in self.nominal_returns for row in self.methods.get(spelling, ())):
            return None
        ref = (self.nominal_result_reference(receiver, method, owner, raw, codec, bindings, aliases, namespaces, depth + 1) or
               bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases) or
               bindings.explicit_external_cast_reference(receiver, method, owner, raw, codec, aliases))
        if not ref or not ref[1].startswith('external::'):
            return None
        arguments = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
        if arguments is None:
            return None
        location = self.resolve_external_nominal(spelling, '@' + ref[1], len(arguments), namespaces, arguments, bindings)
        value = self.nominal_returns.get(location)
        return (owner, value[1:]) if value else None

    def resolve_nullable(self, name, actual, count, namespaces, arguments, bindings):
        """A nullable extension receiver permits exact identity or boxing, not unwrapping."""
        from csharp_scalar_binding import ScalarArguments, select_overload

        if (not nullable_value_type(actual, bindings) or self.static_import or not namespaces or arguments is None or
                name in OBJECT_MEMBERS | {'Value', 'HasValue', 'GetValueOrDefault'} or
                any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
            return None
        candidates = []
        for row in self.methods.get(name, ()):
            if row[0] not in namespaces:
                continue
            if row[8] and (count < row[9] or count > row[3] and not (row[10] and row[10].params)):
                continue
            kind, formal = row[2], row[7]
            if (kind in PRIMITIVES - {'object'} or formal and formal.endswith('[]') or
                    nullable_value_type(formal, bindings) and formal != actual):
                continue
            if (formal != actual and formal and formal.startswith('@external::') and
                    bindings.external_types.get(formal[11:], (None,))[0] == 'struct'):
                continue
            if kind != 'object' and formal != actual:
                return None
            signature = row[10]
            if not signature or signature.generic_arity or signature.params or any(signature.modes):
                return None
            candidates.append(row)
        if len({row[0] for row in candidates}) != 1:
            return None
        signatures = {i: row[10] for i, row in enumerate(candidates)}
        values = (ScalarArguments([actual, *arguments], [None, *arguments.names], modes=['', *arguments.modes])
                  if isinstance(arguments, ScalarArguments) else [actual, *arguments])
        winner = select_overload(values, list(signatures), signatures, require_scalar=True, bindings=bindings)
        return candidates[winner][1] if winner is not None else None

    def exact_source_enum_zero_call(self, invocation, receiver, name, method, owner, raw, codec, bindings, aliases, namespaces):
        """Exact enum identity, with no nearer or unproved extension candidate."""
        from csharp_assembly_types import valid_extension_namespace
        rows = [row for row in self.methods.get(name, ()) if namespaces and row[0] in namespaces]
        if (not any(row[1] in self.source_enum_zero_signatures for row in rows) or
                self.static_import or not namespaces or '' not in namespaces or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete or invocation.has_error or
                any(not valid_extension_namespace(scope) for scope in namespaces) or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) or
                not cli_extension_absent(name, bindings, namespaces)):
            return None
        args = invocation.child_by_field_name('arguments')
        if not args or any(c.type != 'comment' for c in args.named_children):
            return None
        reference = bindings.source_enum_key_reference(receiver, method, owner, raw, codec, aliases)
        target = bindings.resolve((owner, reference)) if reference else None
        qualifier = receiver.child_by_field_name('expression')
        if not qualifier or qualifier.type != 'identifier':
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        pending, seen = [owner], set()
        while pending:
            item = pending.pop()
            if item in seen:
                continue
            seen.add(item)
            if (item, spelling) in bindings.method_returns:
                return None
            pending.extend(base for ref in bindings.type_bases.get(item, ())
                           if (base := bindings.resolve(ref, base=True)))
        enum_info = bindings.external_types.get('System.Enum')
        if (target not in bindings.enum_members or not enum_info or enum_info[0] != 'class' or
                enum_info[1][:1] != ('System.ValueType',) or 'System.Enum' in bindings.types or
                name in bindings.enum_members[target] or
                not bindings.external_extension_safe((owner, 'external::System.Enum'), name)):
            return None
        exact, possible_scopes = [], set()
        for row in rows:
            location = row[1]
            if location in self.implicit_zero_inapplicable:
                continue
            enum = self.source_enum_zero_signatures.get(location)
            if enum is not None:
                if enum == target:
                    exact.append(location)
                    possible_scopes.add(row[0])
                continue
            if row[2] in PRIMITIVES - {'object'} or row[7] and row[7].endswith('[]'):
                continue
            signature = row[10]
            if (signature and not signature.generic_arity and not signature.params and not any(signature.modes) and
                    row[7] and signature[0] == row[7] and
                    bindings.impossible_external_class_conversion('@external::System.Enum', row[7])):
                continue
            # Identity beats the standard boxing conversion in one
            # extension namespace. Other interfaces, generic methods,
            # unrecognized receivers and lexical tiers remain blockers.
            if (not signature or signature.generic_arity or signature.params or any(signature.modes) or
                    signature[0] not in ('@external::System.Enum', 'object') or
                    len(signature) != 1):
                return None
            possible_scopes.add(row[0])
        return exact[0] if len(exact) == 1 and len(possible_scopes) == 1 else None

    def source_enum_constant_call(self, invocation, receiver, name, method, owner, raw, codec, bindings, aliases, namespaces):
        """Resolve Enum/object extensions on an exact source enum constant."""
        from csharp_scalar_binding import scalar_arguments, select_overload

        exact = self.exact_source_enum_zero_call(invocation, receiver, name, method, owner, raw, codec, bindings, aliases, namespaces)
        if exact is not None:
            return exact
        # A visible exact enum receiver may beat the legacy boxing path.
        # If the new proof abstained, do not choose a boxing overload.
        if namespaces and any(row[0] in namespaces and row[1] in self.source_enum_zero_signatures
                              for row in self.methods.get(name, ())):
            return None
        enum = '@external::System.Enum'
        if not namespaces or self.static_import or not any(
                row[0] in namespaces and row[7] == enum for row in self.methods.get(name, ())):
            return None
        reference = bindings.source_enum_key_reference(receiver, method, owner, raw, codec, aliases)
        target = bindings.resolve((owner, reference)) if reference else None
        info = bindings.external_types.get('System.Enum')
        if (target not in bindings.enum_members or not info or info[0] != 'class' or
                info[1][:1] != ('System.ValueType',) or 'System.Enum' in bindings.types or
                name in bindings.enum_members[target] or
                not bindings.external_extension_safe((owner, 'external::System.Enum'), name)):
            return None
        values = scalar_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or getattr(
                values, 'type_arguments', ()):
            return None
        count, candidates = len(values), []
        for row in self.methods[name]:
            if row[0] not in namespaces:
                continue
            if row[2] in PRIMITIVES - {'object'} or row[7] and row[7].endswith('[]'):
                # Enum values do not have an identity/reference/boxing
                # conversion to primitive or array extension receivers.
                continue
            signature = row[10]
            if row[8] and (count < row[9] or count > row[3] and not (signature and signature.params)):
                continue
            # Enum constants can box only to Enum, its class ancestry or
            # an implemented interface. Exclude a competing nominal CLR
            # class receiver only with complete operator-free class chains.
            # This does not decide generic/interface or unknown formals.
            if (signature and not signature.generic_arity and not signature.params and
                    not any(signature.modes) and row[7] and signature[0] == row[7] and
                    bindings.impossible_external_class_conversion(enum, row[7])):
                continue
            if (not signature or signature[0] not in (enum, 'object') or signature.generic_arity or
                    signature.params or any(signature.modes)):
                return None
            candidates.append(row)
        if not candidates or len({row[0] for row in candidates}) != 1:
            return None
        # The constant has the built-in enum boxing conversion. For the
        # supported receiver formals, compare Enum versus object only; all
        # other possible formals and generic candidates were excluded.
        signatures = {i: row[10] for i, row in enumerate(candidates)}
        selected = select_overload([enum, *values], list(signatures), signatures,
                                   require_scalar=True, bindings=bindings)
        return candidates[selected][1] if selected is not None else None

    def open_sequence_scalar_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Infer an extension's generic slot from the exact caller sequence formal."""
        from csharp_scalar_binding import scalar_arguments
        function = invocation.child_by_field_name('function')
        if not function or function.type != 'member_access_expression' or not self.open_sequence_scalar_shapes:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if namespaces and row[0] in namespaces]
        if not any(row[1] in self.open_sequence_scalar_shapes for row in rows):
            return None
        if not exact_open_sequence_receiver(invocation, receiver, method, owner, raw, codec, bindings, aliases, namespaces, spelling):
            return None
        values = scalar_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if values is None:
            # A declared const or other exact primitive local can supply
            # the scalar argument even when the ordinary binder abstains.
            values = positional_primitive_arguments(invocation, lambda operand: primitive_receiver(
                operand, method, owner, raw, codec, bindings, aliases))
        if (values is None or len(values) != 1 or values[0] not in SCALAR_TYPES or
                any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or getattr(values, 'type_arguments', ())):
            return None
        candidates = []
        for row in rows:
            shape = self.open_sequence_scalar_shapes.get(row[1])
            if shape != values[0]:
                return None  # An unproved visible overload may participate.
            candidates.append(row[1])
        return candidates[0] if len(candidates) == 1 else None

    def open_nested_list_action_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """Bind a proved IEnumerable<List<T>> source result and its open-T list callback."""
        if (not self.open_sequence_list_return_shapes or not self.enumerable_actions or
                invocation.has_error or self.static_import or not namespaces or not self.global_scope_complete or
                not bindings.source_extension_inventory_complete):
            return None
        function = invocation.child_by_field_name('function')
        receiver, name = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if (
            function and function.type == 'member_access_expression') else (None, None)
        if not receiver or receiver.type != 'invocation_expression' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if not any(row[1] in self.enumerable_actions for row in rows):
            return None
        producer = self.open_sequence_scalar_call(receiver, method, owner, raw, codec, bindings, aliases, namespaces)
        if producer not in self.open_sequence_list_return_shapes:
            return None
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        action = 'System.Action' + chr(96) + '1'
        list_type = 'System.Collections.Generic.List' + chr(96) + '1'
        action_info = bindings.external_types.get(action)
        if (not action_info or action_info[0] != 'class' or action_info[1][:1] != ('System.MulticastDelegate',) or
                action in bindings.types or not bindings.external_extension_safe((owner, 'external::' + enumerable), spelling) or
                not cli_extension_absent(spelling, bindings, namespaces)):
            return None
        bound = single_source_class_constraint(method, owner, raw, codec, bindings, aliases)
        if not bound:
            return None
        base = bindings.resolve(('', bound[1][1:]))
        if base not in bindings.classes:
            return None
        args = invocation.child_by_field_name('arguments')
        arguments = [c for c in args.named_children if c.type != 'comment'] if args else []
        if len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name'):
            return None
        values = [c for c in arguments[0].children if c.type != 'comment']
        expression = values[0] if len(values) == 1 and values[0].type == 'lambda_expression' else None
        parameter = expression.child_by_field_name('parameters') if expression else None
        body = expression.child_by_field_name('body') if expression else None
        if (not parameter or parameter.type != 'implicit_parameter' or not body or
                body.type not in ('block', 'invocation_expression', 'assignment_expression') or
                any(c.type == 'async' for c in expression.children)):
            return None
        param_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        uses, proved, inner = set(), set(), []
        pending = [body]
        while pending:
            node = pending.pop()
            if node.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                             'query_expression', 'yield_statement') or (node.type == 'return_statement' and node.named_children):
                return None
            if node.type == 'identifier' and raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@') == param_name:
                uses.add(node.id)
            if node.type == 'invocation_expression':
                f = node.child_by_field_name('function')
                r, n = (f.child_by_field_name('expression'), f.child_by_field_name('name')) if (
                    f and f.type == 'member_access_expression') else (None, None)
                if r and r.type == 'identifier' and raw[r.start_byte:r.end_byte].decode(codec).removeprefix('@') == param_name:
                    if not n or n.type != 'identifier':
                        return None
                    called = raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@')
                    # Prove the generic List<VAR> -> IEnumerable<VAR> slot
                    # projection (the base is only a representative for the
                    # open slot, never substituted as the actual T).
                    representative = '@external::' + list_type + '<' + bound[1][1:] + '>'
                    if (bindings.nominal_sequence_element(representative, called) != bound[1][1:] or
                            not cli_extension_absent(called, bindings, namespaces)):
                        return None
                    actual_args = node.child_by_field_name('arguments')
                    items = [c for c in actual_args.named_children if c.type != 'comment'] if actual_args else []
                    operands = [c for c in items[0].children if c.type != 'comment'] if (
                        len(items) == 1 and items[0].type == 'argument' and not items[0].child_by_field_name('name')) else []
                    if len(operands) != 1 or operands[0].type != 'identifier':
                        return None
                    operand = operands[0]
                    if raw[operand.start_byte:operand.end_byte].decode(codec).removeprefix('@') == param_name:
                        return None
                    root = bindings.receiver(operand, method, owner, raw, codec, aliases)
                    ref = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
                    enum = bindings.resolve(ref)
                    if enum not in bindings.enum_members:
                        return None
                    enum_value = '@global::' + enum.replace('+', '.')
                    matches = []
                    for row in self.methods.get(called, ()):
                        if row[0] not in namespaces:
                            continue
                        if row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)):
                            continue
                        shape = self.constrained_sequence_enum_shapes.get(row[1])
                        if not shape:
                            return None
                        constraint, formal = shape
                        target = bindings.resolve(('', constraint[1:]))
                        if formal == enum_value and target and bindings.source_derives_from(base, target):
                            matches.append(row[1])
                    if len(matches) != 1:
                        return None
                    proved.add(r.id)
                    inner.append((node, n, matches[0]))
            pending.extend(node.named_children)
        if not inner or uses != proved:
            return None
        candidates = []
        for row in rows:
            if row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)):
                continue
            shape = self.array_shapes.get(row[1])
            if not shape or shape[1] != 1:
                return None
            # The receiver's static interface cannot convert to a concrete
            # collection or array. Action<object> cannot bind the proved
            # inner calls on the nested list parameter.
            if shape[0] in ('array', 'concrete_collection', 'object_sequence'):
                continue
            if row[1] not in self.enumerable_actions:
                return None
            candidates.append(row[1])
        if len(candidates) != 1:
            return None
        producer_function = receiver.child_by_field_name('function')
        producer_name = producer_function.child_by_field_name('name')
        return [(invocation, name, candidates[0]), (receiver, producer_name, producer), *inner]

    def constrained_sequence_enum_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """A proven List<T> element satisfying the source class constraint and exact enum argument."""
        from csharp_scalar_binding import scalar_arguments
        if self.static_import or not namespaces or invocation.has_error:
            return None
        function = invocation.child_by_field_name('function')
        if not function or function.type != 'member_access_expression':
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [row for row in self.methods.get(spelling, ()) if row[0] in namespaces]
        if not any(row[1] in self.constrained_sequence_enum_shapes for row in rows):
            return None
        values = scalar_arguments(invocation, method, raw, codec, bindings, owner, aliases)
        if (values is None or len(values) != 1 or any(getattr(values, 'names', ())) or
                any(getattr(values, 'modes', ())) or getattr(values, 'type_arguments', ()) or
                not values[0].startswith('@global::') or bindings.resolve(('', values[0][1:])) not in bindings.enum_members):
            return None
        list_type = 'System.Collections.Generic.List' + chr(96) + '1'
        reference = bindings.declared_nominal_collection_reference(
            receiver, method, owner, raw, codec, aliases, frozenset({list_type}), allow_nominal=True)
        if not reference:
            root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
            inferred = root[1] if root and root[0] == 'type' else None
            from csharp_receiver_binding import generic_parts
            parts = generic_parts(inferred[1]) if inferred else None
            if (parts and parts[0] == 'external::' + list_type and len(parts[1]) == 1 and
                    bindings.exact_closed_nominal_slot(owner, inferred[1]) and
                    cli_extension_absent(spelling, bindings, namespaces)):
                reference = inferred
        value = '@' + reference[1] if reference else (bindings.linq_source_member_value(
            receiver, method, owner, raw, codec, aliases) or bindings.source_zero_sequence_result(
                bindings.receiver(receiver, method, owner, raw, codec, aliases), owner))
        element = bindings.nominal_sequence_element(value, spelling) if value else None
        if not element and receiver.type == 'identifier':
            # A positive declaration pattern List<T> inside a generic
            # caller proves the nominal list. Its source class constraint
            # entails the extension constraint, not a concrete runtime T.
            kind = bindings.positive_pattern_kind(receiver, method, raw, codec)
            bound = single_source_class_constraint(method, owner, raw, codec, bindings, aliases)
            if kind and bound and exact_generic_slot(kind, bound[0], list_type, method, owner, raw, codec, bindings):
                representative = '@external::' + list_type + '<' + bound[1][1:] + '>'
                element = bindings.nominal_sequence_element(representative, spelling)
        actual = bindings.resolve((owner, element)) if element and element.startswith('global::') else None
        if not actual and exact_open_sequence_receiver(invocation, receiver, method, owner, raw, codec,
                                                      bindings, aliases, namespaces, spelling):
            bound = single_source_class_constraint(method, owner, raw, codec, bindings, aliases)
            # Keep the caller's open slot; its exact class constraint entails
            # the callee constraint without closing T to the class.
            actual = bindings.resolve(('', bound[1][1:])) if bound else None
        if actual not in bindings.classes:
            return None
        candidates = []
        for row in rows:
            if row[8] and (1 < row[9] or 1 > row[3] and not (row[10] and row[10].params)):
                continue
            shape = self.constrained_sequence_enum_shapes.get(row[1])
            if not shape:
                return None
            base, enum = shape
            if enum != values[0]:
                continue
            target = bindings.resolve(('', base[1:]))
            if target and bindings.source_derives_from(actual, target):
                candidates.append(row)
        return candidates[0][1] if len(candidates) == 1 else None

    def explicit_datatable_list_scope_safe(self, reference, name, namespaces, bindings):
        """Exclude every visible CLI ToList candidate for an exact DataTable."""
        from csharp_assembly_types import valid_extension_namespace
        if (name != 'ToList' or reference[1] != 'external::System.Data.DataTable' or
                not namespaces or '' not in namespaces or not self.global_scope_complete or self.static_import or
                not bindings.source_extension_inventory_complete or
                any(imported.split('.')[0] in bindings.global_aliases for imported in self.imports) or
                any(not valid_extension_namespace(ns) for ns in namespaces)):
            return False
        ancestry = bindings.framework_receiver_definitions(reference, name)
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        parallel = 'System.Linq.ParallelQuery' + chr(96) + '1'
        if not ancestry or enumerable in ancestry or parallel in ancestry:
            return False
        if cli_extension_absent(name, bindings, namespaces):
            return True
        obj = bindings.external_types.get('System.Object', ())
        if (len(obj) <= 29 or not isinstance(obj[22], (tuple, list, set, frozenset)) or
                not isinstance(obj[26], dict) or set(obj[26]) != set(obj[22]) or not isinstance(obj[29], dict)):
            return False
        origins, shapes = obj[26].get(name), obj[29].get(name)
        if (not isinstance(origins, (tuple, list)) or not origins or
                not isinstance(shapes, (tuple, list)) or not shapes or
                any(not isinstance(row, str) or row.count('|') != 2 for row in shapes)):
            return False
        rows = [row.split('|') for row in shapes]
        standard = {'System.Linq.Enumerable', 'System.Linq.ParallelEnumerable'}
        if (set(origins) != {ns for ns, _, _ in rows} or
                any(not valid_extension_namespace(ns) or tag not in ('standard', '?') or
                    tag == 'standard' and (ns != 'System.Linq' or declaring not in standard)
                    for ns, declaring, tag in rows)):
            return False
        visible = [(declaring, tag) for ns, declaring, tag in rows if ns in namespaces]
        owners = [declaring for declaring, _ in visible]
        return bool(visible and all(tag == 'standard' for _, tag in visible) and
                    len(owners) == len(set(owners)) and set(owners) <= standard and
                    ('System.Linq.ParallelEnumerable' not in owners or
                     parallel not in bindings.types and bindings.external_types.get(parallel, (None,))[0] == 'class'))

    def explicit_nominal_zero_call(self, invocation, method, owner, raw, codec, bindings, aliases, namespaces):
        """An explicit generic zero-argument extension on an exact CLI class."""
        from csharp_scalar_binding import constraints_satisfied, scalar_signature, value_type
        if self.static_import or not namespaces or invocation.has_error:
            return None
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or any(
                c.type != 'comment' for c in args.named_children):
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'generic_name':
            return None
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        types = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        if not identifier or not types:
            return None
        spelling = raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
        if not any(row[1] in self.explicit_nominal_zero_shapes for row in self.methods.get(spelling, ())):
            return None
        slots = [c for c in types.named_children if c.type != 'comment']
        inferred, open_class = {}, {}
        caller_generic = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
        caller_names = [raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@')
                        for p in caller_generic.named_children if (n := p.child_by_field_name('name'))] if caller_generic else []
        for index, slot in enumerate(slots):
            value = value_type(slot, raw, codec, bindings, owner, method, aliases)
            if value:
                inferred[index] = value
                continue
            # Open caller T is not a concrete type. An identical proved
            # nongeneric CLR class constraint entails the candidate's
            # nominal constraint without guessing a concrete type.
            text = raw[slot.start_byte:slot.end_byte].decode(codec).removeprefix('@')
            if slot.type != 'identifier' or text not in caller_names:
                return None
            signature = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                                         bindings=bindings, owner=owner, aliases=aliases, allow_constraints=True)
            if signature is None:
                return None
            caller_index = caller_names.index(text)
            supported = {base for slot_index, base, constructor in signature.constraints
                         if slot_index == caller_index and not constructor and (base == 'class' or
                             base and base.startswith('@external::') and base[11:] not in bindings.types and
                             not any(c in base for c in ('<', '[', chr(96), '?')) and
                             bindings.external_types.get(base[11:], (None,))[0] == 'class')}
            if not supported:
                return None
            open_class[index] = supported
        root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference:
            value = bindings.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            reference = (owner, value[1:]) if value and value.startswith('@external::') else None
        if not reference and receiver.type == 'member_access_expression':
            reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases)
        if (not reference and spelling == 'ToList' and len(slots) == 1 and not open_class and
                receiver.type == 'member_access_expression'):
            # Preserve an exact closed Dictionary<TKey,TValue> indexer
            # result and independently read its direct source DataTable
            # property. Scope and competing CLI methods remain guarded.
            instance, member = receiver.child_by_field_name('expression'), receiver.child_by_field_name('name')
            if instance and instance.type == 'element_access_expression' and member and member.type == 'identifier':
                item = dictionary_element_reference(instance, method, owner, raw, codec, bindings, aliases)
                target = bindings.resolve(item)
                prop = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                if (target in bindings.classes and target not in bindings.incomplete_type_bases and
                        (target, prop) in bindings.scalar_members and
                        bindings.scalar_member(target, prop, owner, False, item) == '@external::System.Data.DataTable'):
                    trial = owner, 'external::System.Data.DataTable'
                    if (not bindings.static_imports(invocation) and self.explicit_datatable_list_scope_safe(
                            trial, spelling, namespaces, bindings)):
                        reference = trial
        query_receiver = False
        if (not reference and receiver.type == 'identifier' and len(slots) == 1 and not open_class and
                any(row[0] in namespaces and row[1] in self.explicit_nominal_zero_shapes and
                    list(self.explicit_nominal_zero_shapes[row[1]]) == ['@external::System.Collections.IEnumerable']
                    for row in self.methods.get(spelling, ()))):
            sequence = bindings.typed_datarow_query_reference(receiver, method, owner, raw, codec, aliases, namespaces)
            ancestry = bindings.framework_receiver_definitions(sequence, spelling) if sequence else None
            if (ancestry and not bindings.static_imports(invocation) and
                    cli_extension_absent(spelling, bindings, namespaces) and
                    'System.Collections.IEnumerable' in ancestry):
                reference = owner,'external::System.Collections.IEnumerable'
                query_receiver = True
        if not reference or not reference[1].startswith('external::') or not bindings.external_extension_safe(reference, spelling):
            return None
        actual = '@' + reference[1]
        if ((bindings.external_types.get(actual[11:], (None,))[0] != 'class' and not query_receiver) or actual[11:] in bindings.types):
            return None
        candidates = []
        for row in self.methods.get(spelling, ()):
            if row[0] not in namespaces or self.extension_generic_arities.get(row[1]) != len(slots):
                continue
            # A known required argument excludes a nonzero signature.
            if row[9] > 0:
                continue
            signature = self.explicit_nominal_zero_shapes.get(row[1])
            formal = row[7]
            if not signature or list(signature) != [actual]:
                # Only proved incompatible receiver kinds can be omitted.
                if row[2] in PRIMITIVES - {'object'} or formal and formal.endswith('[]'):
                    continue
                if formal and formal.startswith('@global::'):
                    source = bindings.resolve(('', formal[1:]))
                    if source and source.replace('+', '.') not in bindings.external_types:
                        continue
                return None
            closed_constraints = []
            for constraint in signature.constraints:
                if constraint[0] in open_class:
                    if (constraint[2] or constraint[1] not in open_class[constraint[0]] or
                            constraint[1] != 'class' and not cli_extension_absent(spelling, bindings, namespaces)):
                        return None
                else:
                    closed_constraints.append(constraint)
            from csharp_scalar_binding import ScalarSignature
            proof = ScalarSignature(list(signature), signature.names, signature.optional,
                                    signature.generic_arity, constraints=closed_constraints)
            if not constraints_satisfied(proof, inferred, bindings):
                return None
            candidates.append(row)
        return candidates[0][1] if len(candidates) == 1 else None

    def resolve_external_nominal(self, name, actual, count, namespaces, arguments, bindings):
        kind = bindings.external_types.get(actual[11:], (None,))[0]
        resolver = (self.resolve_external_interface if kind == 'interface' else
                    self.resolve_external_struct if kind == 'struct' else self.resolve_external_class)
        return resolver(name, actual, count, namespaces, arguments, bindings)

    def resolve_external_struct(self, name, actual, count, namespaces, arguments, bindings):
        """Select exact external struct identity or verified boxing to its class base."""
        from csharp_scalar_binding import ScalarArguments, select_overload

        if (self.static_import or name in OBJECT_MEMBERS or not namespaces or arguments is None or
                any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
            return None
        chain, current = set(), actual
        while current not in chain:
            info = bindings.external_types.get(current[11:])
            if (not info or info[0] != ('struct' if current == actual else 'class') or
                    current[11:] in bindings.types or bindings.external_invocation_member_blocks(info, name, count)):
                return None
            chain.add(current)
            if current == '@external::System.Object':
                break
            if not info[1] or not info[1][0]:
                return None
            if current == actual and info[1][0] not in ('System.ValueType', 'System.Enum'):
                return None
            current = '@external::' + info[1][0]
        else:
            return None
        candidates = []
        for row in self.methods.get(name, ()):
            if row[0] not in namespaces:
                continue
            if row[8] and (count < row[9] or count > row[3] and not (row[10] and row[10].params)):
                continue
            kind, formal = row[2], row[7]
            if kind in PRIMITIVES - {'object'} or formal and formal.endswith('[]') or nullable_value_type(formal, bindings):
                continue
            if kind != 'object':
                if not formal or not formal.startswith('@external::'):
                    return None
                info = bindings.external_types.get(formal[11:])
                if not info or info[0] not in ('struct', 'class'):
                    return None  # Unproved interface boxing may compete.
                if formal not in chain:
                    continue
            signature = row[10]
            if not signature or signature.params or signature.generic_arity or any(signature.modes):
                return None
            candidates.append(row)
        if len({row[0] for row in candidates}) != 1:
            return None
        signatures = {i: row[10] for i, row in enumerate(candidates)}
        values = (ScalarArguments([actual, *arguments], [None, *arguments.names], modes=['', *arguments.modes])
                  if isinstance(arguments, ScalarArguments) else [actual, *arguments])
        winner = select_overload(values, list(signatures), signatures, require_scalar=True, bindings=bindings)
        return candidates[winner][1] if winner is not None else None

    def resolve_external_interface(self, name, actual, count, namespaces, arguments, bindings):
        """Select exact/base-interface or object extensions, including named optional arguments."""
        from csharp_scalar_binding import ScalarArguments, select_overload

        if (self.static_import or name in OBJECT_MEMBERS or not namespaces or arguments is None or
                any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
            return None
        obj = bindings.external_types.get('System.Object')
        if not obj or obj[0] != 'class' or bindings.external_invocation_member_blocks(obj, name, count):
            return None
        pending, chain = [actual], set()
        while pending:
            current = pending.pop()
            if current in chain:
                continue
            info = bindings.external_types.get(current[11:])
            if (not info or info[0] != 'interface' or current[11:] in bindings.types or bindings.external_invocation_member_blocks(info, name, count) or
                    any(base is None for base in info[1])):
                return None
            chain.add(current)
            pending.extend('@external::' + base for base in info[1])
        candidates = []
        for row in self.methods.get(name, ()):
            if row[0] not in namespaces:
                continue
            if row[8] and (count < row[9] or count > row[3] and not (row[10] and row[10].params)):
                continue
            kind, formal = row[2], row[7]
            if kind in PRIMITIVES - {'object'} or formal and formal.endswith('[]') or nullable_value_type(formal, bindings):
                continue
            if kind != 'object':
                if not formal or not formal.startswith('@external::'):
                    return None
                info = bindings.external_types.get(formal[11:])
                if not info or info[0] not in ('class', 'interface'):
                    return None
                if formal not in chain:
                    continue
            signature = row[10]
            if (not signature or signature.params or signature.generic_arity or any(signature.modes)):
                return None
            candidates.append(row)
        if len({row[0] for row in candidates}) != 1:
            return None
        signatures = {i: row[10] for i, row in enumerate(candidates)}
        values = (ScalarArguments([actual, *arguments], [None, *arguments.names], modes=['', *arguments.modes])
                  if isinstance(arguments, ScalarArguments) else [actual, *arguments])
        winner = select_overload(values, list(signatures), signatures, require_scalar=True, bindings=bindings)
        return candidates[winner][1] if winner is not None else None

    def resolve_external_class(self, name, actual, count, namespaces, arguments, bindings):
        """Resolve known nominal class and object extensions using a complete class chain."""
        from csharp_scalar_binding import ScalarArguments, known_enum, select_overload

        if (self.static_import or name in OBJECT_MEMBERS or not namespaces or arguments is None or
                any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
            return None
        chain, current = set(), actual
        while current and current not in chain:
            info = bindings.external_types.get(current[11:])
            if not info or info[0] != 'class' or bindings.external_invocation_member_blocks(info, name, count):
                return None
            chain.add(current)
            if current == '@external::System.Object':
                break
            if not info[1] or not info[1][0]:
                return None
            current = '@external::' + info[1][0]
        else:
            return None

        candidates = []
        for row in self.methods.get(name, ()):
            if row[0] not in namespaces:
                continue
            # This resolver handles only calls without explicit type arguments.
            # A method parameter absent from every formal cannot be inferred,
            # even when the receiver is a valid nominal class.
            if row[1] in self.return_only_generic:
                continue
            if row[1] in self.zero_input_func_shapes and count != 1:
                continue
            if row[8] and (count < row[9] or count > row[3] and not (row[10] and row[10].params)):
                continue
            kind, formal = row[2], row[7]
            if kind == 'generic' and row[1] in self.enum_receiver_signatures and '@external::System.Enum' not in chain:
                # An exact T receiver constrained to Enum cannot infer a
                # valid T from a non-enum external class. It is not a
                # competing member, including from an imported namespace.
                continue
            if kind in PRIMITIVES - {'object'} or formal and formal.endswith('[]') or nullable_value_type(formal, bindings):
                continue
            if kind != 'object':
                if not formal:
                    return None
                if formal.startswith('@global::'):
                    # An already compiled external class cannot implement
                    # or derive from a new source type in this compilation.
                    source = bindings.resolve(('', formal[1:]))
                    if (source and source.replace('+', '.') not in bindings.external_types and
                            bindings.kinds.get(source) in ('class', 'interface', 'struct', 'record')):
                        continue
                    return None
                if not formal.startswith('@external::'):
                    return None
                from csharp_receiver_binding import generic_parts
                constructed = generic_parts(formal[11:])
                definition = constructed[0] if constructed else formal[11:]
                kind_of_formal = bindings.external_types.get(definition, (None,))[0]
                if kind_of_formal == 'struct':
                    continue  # No reference/boxing conversion from class to struct.
                if kind_of_formal != 'class':
                    return None
                # The exact receiver's complete non-generic base-class
                # chain was proved above, so constructed/unrelated classes
                # cannot be receiver-conversion candidates.
                if formal not in chain:
                    continue
            enum_competitor = self.enum_object_signatures.get(row[1]) if (
                len(arguments) == 1 and known_enum(arguments[0], bindings)) else None
            signature = enum_competitor or row[10]
            if (not signature or signature.params or any(signature.modes) or
                    not enum_competitor and signature.generic_arity):
                return None
            candidates.append((row, signature))
        if len({row[0][0] for row in candidates}) != 1:
            return None
        signatures = {i: signature for i, (_, signature) in enumerate(candidates)}
        values = (ScalarArguments([actual, *arguments], [None, *arguments.names], modes=['', *arguments.modes])
                  if isinstance(arguments, ScalarArguments) else [actual, *arguments])
        winner = select_overload(values, list(signatures), signatures,
                                 require_scalar=True, bindings=bindings)
        return candidates[winner][0][1] if winner is not None else None

    def explicit_out_value(self, invocation, declaration, receiver, name, position, count, method,
                           owner, raw, codec, bindings, aliases):
        """Close an inferred out slot of an explicit generic scalar extension.

        Require the same concrete source type across every possible overload,
        then prove the full call by the ordinary extension resolver. Avoid
        inventing a type solely from the caller's explicit type argument.
        """
        from csharp_scalar_binding import scalar_arguments, value_type

        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        types = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        if (not identifier or not types or bindings.global_var_alias or
                'var' in bindings.simple_type_names or any('var' in scope for scope in aliases.values())):
            return None
        spelling = raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
        if spelling not in self.methods or self.static_import:
            return None
        kind = primitive_receiver(receiver, method, owner, raw, codec, bindings, aliases)
        # Strings are sealed and the known framework member names are
        # excluded by resolve(); no unknown nominal instance lookup here.
        if kind != 'string':
            return None
        root = invocation
        while root.parent:
            root = root.parent
        namespaces = visible_namespaces(owner, root, raw, codec, self.imports)
        if not namespaces:
            return None
        explicit = [value_type(c, raw, codec, bindings, owner, method, aliases)
                    for c in types.named_children if c.type != 'comment']
        if not explicit or not all(explicit):
            return None
        closed = set()
        for row in self.methods[spelling]:
            if row[0] not in namespaces or row[2] not in (kind, 'object', 'generic', None):
                continue
            if row[7] and row[7].endswith('[]'):
                continue
            signature = row[10]
            if not signature:
                return None
            if signature.generic_arity != len(explicit):
                continue
            if row[8] and (count < row[9] or count > row[3] and not signature.params):
                continue
            if (signature.params or any(signature.optional) or len(signature) != count + 1 or
                    signature.modes[position + 1] != 'out' or signature.modes.count('out') != 1 or
                    any(mode for i, mode in enumerate(signature.modes) if i != position + 1)):
                return None
            formal = signature[position + 1]
            if re.fullmatch(r'~[0-9]+', formal):
                slot = int(formal[1:])
                if slot >= len(explicit):
                    return None
                formal = explicit[slot]
            if not formal.startswith('@global::') or not bindings.resolve((owner, formal[1:])):
                return None
            closed.add(formal)
        if len(closed) != 1:
            return None
        value = next(iter(closed))
        actual = scalar_arguments(invocation, method, raw, codec, bindings, owner, aliases,
                                  inferred_out=(declaration.id, value))
        return value if actual is not None and self.resolve(
            spelling, kind, count, namespaces, actual, bindings=bindings) else None

    def resolve(self, name, receiver, count, namespaces, arguments=None, source_type=None, bindings=None,
                external_reference=None, require_applicable=False, scoped_verified=False):
        named = bool(getattr(arguments, 'names', None) and any(arguments.names))
        explicit = bool(getattr(arguments, 'type_arguments', ()))
        by_reference = bool(getattr(arguments, 'modes', None) and any(arguments.modes))
        members = STRING_MEMBERS if receiver == 'string' else OBJECT_MEMBERS if receiver in ('object', 'boxed') else SCALAR_MEMBERS
        substring_extension = False
        if (name == 'Substring' and type(receiver) is str and receiver == 'string' and bindings and
                scoped_verified and external_reference is None and arguments is not None and
                len(arguments) == count and count and not named and not explicit and not by_reference and
                self.global_scope_complete and bindings.source_extension_inventory_complete and
                namespaces and '' in namespaces and not self.static_import and
                all(type(value) is str and value in ('string', 'int', '@external::System.StringComparison')
                    for value in arguments)):
            info = bindings.external_types.get('System.String', ())
            obj = bindings.external_types.get('System.Object', ())
            signatures = info[11].get(name) if len(info) > 11 and isinstance(info[11], dict) else None
            exact_instance = bool(isinstance(signatures, (tuple, list)) and len(signatures) == 2 and
                signatures[0] == 'string' and isinstance(signatures[1], (tuple, list)) and
                all(isinstance(row, (tuple, list)) and all(type(formal) is str for formal in row)
                    for row in signatures[1]) and
                sorted(tuple(row) for row in signatures[1]) == [('int',), ('int', 'int')])
            string_operator_known = (len(info) > 14 and (info[14] is False or
                info[14] is True and len(info) > 23 and isinstance(info[23], dict) and
                info[23].get('op_Implicit(string)') == '@external::System.ReadOnlySpan' + chr(96) + '1<#char>'))
            integer = bindings.external_types.get('System.Int32', ())
            value_type = bindings.external_types.get('System.ValueType', ())
            string_cannot_convert_to_int = bool(
                arguments[0] == 'string' and string_operator_known and
                len(integer) > 14 and integer[0] == 'struct' and integer[1][:1] == ('System.ValueType',) and
                integer[14] is False and 'System.Int32' not in bindings.types and
                len(value_type) > 14 and value_type[0] == 'class' and value_type[1][:1] == ('System.Object',) and
                value_type[14] is False and 'System.ValueType' not in bindings.types and
                len(obj) > 14 and obj[14] is False)
            # Only this complete well-known instance group is excluded:
            # exact required String.Substring(int) and String.Substring(int,int).
            substring_extension = bool(
                len(info) > 15 and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                'System.String' not in bindings.types and 'System.Object' not in bindings.types and
                name not in info[15] and exact_instance and
                len(obj) > 15 and obj[0] == 'class' and name not in obj[2] and name not in obj[15] and
                (count > 2 or string_cannot_convert_to_int) and cli_extension_absent(name, bindings, namespaces))
        if not namespaces or self.static_import or name in members and not substring_extension:
            return None
        if substring_extension:
            require_applicable = True
        if external_reference and bindings:
            spelling = external_reference[1]
            if spelling.startswith(('external::', 'global::')):
                actual = '@external::' + spelling.split('::', 1)[1]
                exact = any(row[0] in namespaces and row[7] == actual for row in self.methods.get(name, ()))
                if bindings.external_types.get(actual[11:], (None,))[0] == 'interface':
                    selected = self.resolve_external_interface(name, actual, count, namespaces, arguments, bindings)
                    if selected or exact or named or any(
                            row[0] in namespaces and row[7] and row[7].startswith('@external::') and
                            bindings.external_types.get(row[7][11:], (None,))[0] == 'interface'
                            for row in self.methods.get(name, ())):
                        return selected
                if bindings.external_types.get(actual[11:], (None,))[0] == 'struct':
                    selected = self.resolve_external_struct(name, actual, count, namespaces, arguments, bindings)
                    if selected or exact or named:
                        return selected
                if bindings.external_types.get(actual[11:], (None,))[0] == 'class':
                    inherited = any(row[0] in namespaces and row[7] and row[7].startswith('@external::') and
                        bindings.external_types.get(row[7][11:], (None,))[0] == 'class' and
                        bindings.implicit_conversion(actual, row[7]) for row in self.methods.get(name, ()))
                    if exact or inherited or named:
                        return self.resolve_external_class(name, actual, count, namespaces, arguments, bindings)
        hierarchy = bindings.source_hierarchy(source_type) if receiver == 'boxed' and source_type and bindings else None
        def unrelated(row):
            # A scalar's static type cannot be converted to an array for an extension receiver.
            if receiver in PRIMITIVES and row[7] and row[7].endswith('[]'):
                return True
            # Extension receivers require identity, reference or boxing conversion.
            # A verified non-primitive value type cannot receive a primitive value.
            formal = row[7]
            if receiver in PRIMITIVES and nullable_value_type(formal, bindings):
                return True
            if (receiver in PRIMITIVES and bindings and formal and formal.startswith('@external::') and
                    formal not in EXTERNAL_PRIMITIVES and
                    bindings.external_types.get(formal[11:], (None,))[0] == 'struct'):
                return True
            if incompatible_string_sequence(receiver, row[7], bindings):
                return True
            if not named and arguments is not None and row[10] and any(
                    incompatible_string_sequence(a, t, bindings) for a, t in zip(arguments, row[10][1:])):
                return True
            if receiver != 'boxed' or not source_type or not bindings or not row[6]:
                return False
            formal = row[7]
            if not formal:
                return True
            if formal.endswith('[]'):
                return source_type in bindings.classes
            if not hierarchy or any('`' in owner for owner in hierarchy) or '`' in formal or '<' in formal:
                return False
            spelling = formal[1:]
            if spelling.startswith('external::'):
                kind = bindings.external_types.get(spelling[10:], (None,))[0]
            else:
                kind = bindings.kinds.get(bindings.resolve(('', spelling)))
            if kind != 'class' or source_type not in bindings.classes:
                return False
            return not bindings.implicit_conversion('@global::' + source_type.replace('+', '.'), formal)

        matches = [row for row in self.methods.get(name, ()) if row[0] in namespaces
                   and row[2] in (receiver, 'object', 'generic', None)
                   and not (receiver == 'object' and row[6])
                   and not unrelated(row)
                   and not (row[8] and (count < row[9] or count > row[3] and not (row[10] and row[10].params)))]
        if substring_extension:
            from csharp_scalar_binding import external_enum, known_enum
            string_info = bindings.external_types.get('System.String', ())
            # The exact sole span operator is the only possible non-identity
            # String conversion. A verified enum cannot consume a plain string.
            string_operator_known = (len(string_info) > 14 and (string_info[14] is False or
                string_info[14] is True and len(string_info) > 23 and isinstance(string_info[23], dict) and
                string_info[23].get('op_Implicit(string)') == '@external::System.ReadOnlySpan' + chr(96) + '1<#char>'))
            comparison = '@external::System.StringComparison'
            comparison_info = bindings.external_types.get('System.StringComparison', ())
            comparison_exact = (len(comparison_info) > 14 and comparison_info[0] == 'struct' and
                comparison_info[1][:1] == ('System.Enum',) and comparison_info[14] is False and
                'System.StringComparison' not in bindings.types and external_enum(comparison, bindings))
            if string_operator_known and comparison_exact:
                matches = [row for row in matches if not (row[10] and not row[10].generic_arity and
                    not row[10].params and not any(row[10].modes) and any(
                    type(actual) is str and actual == 'string' and formal == comparison
                    for actual, formal in zip(arguments, row[10][1:])))]
            # An int-valued argument may be literal zero (implicit enum
            # conversion) or a variable. The scalar vector cannot distinguish
            # them, so a potentially applicable enum competitor must block.
            if any(row[10] and any(actual == 'int' and known_enum(formal, bindings)
                    for actual, formal in zip(arguments, row[10][1:])) for row in matches):
                return None
        actual_receiver = ('@global::' + source_type.replace('+', '.') if receiver == 'boxed' and source_type
                           else receiver if receiver in PRIMITIVES else None)
        special = any(row[10] and (row[10].generic_arity or row[10].params or any(row[10].modes)) for row in matches)
        if require_applicable:
            # Contextual argument binding must prove applicability even for
            # a single candidate; do not use the legacy arity-only fallback.
            from csharp_scalar_binding import external_enum, known_enum, select_overload
            if (not actual_receiver or arguments is None or named or explicit or by_reference or special or
                    len({row[0] for row in matches}) != 1 or not all(
                        row[10] and row[2] in (receiver, 'object') and
                        all(t in PRIMITIVES or t == 'string[]' and 'string[]' in arguments or bindings and (external_enum(t, bindings) or t == STRING_SEQUENCE or
                            # An omitted optional source enum needs no argument
                            # conversion; still require exact declaration identity.
                            position > len(arguments) and row[10].optional[position] and
                            known_enum(t, bindings)) for position, t in enumerate(row[10])) for row in matches)):
                return None
            signatures = {i: row[10] for i, row in enumerate(matches)}
            winner = select_overload([actual_receiver, *arguments], list(signatures), signatures,
                                     require_scalar=True, bindings=bindings)
            return matches[winner][1] if winner is not None else None
        # Generic receiver inference is supported only for known concrete scalars.
        # Explicit receiver type arguments must be identical (not numeric conversions).
        for row in matches:
            if row[2] != 'generic':
                continue
            if receiver not in PRIMITIVES or not row[10] or not row[10][0].startswith('~'):
                return None
            index = int(row[10][0][1:])
            if explicit and (index >= len(arguments.type_arguments) or arguments.type_arguments[index] != receiver):
                return None
        if ((len(matches) > 1 or named or explicit or by_reference or special) and actual_receiver and arguments is not None and
                len({row[0] for row in matches}) == 1 and all(
                    row[10] and row[2] in (receiver, 'object', 'generic') for row in matches)):
            from csharp_scalar_binding import ScalarArguments, select_overload
            signatures = {i: row[10] for i, row in enumerate(matches)}
            values = (ScalarArguments([actual_receiver, *arguments], [None, *arguments.names],
                                      arguments.type_arguments, ['', *arguments.modes])
                      if isinstance(arguments, ScalarArguments) else [actual_receiver, *arguments])
            winner = select_overload(values, list(signatures), signatures,
                                     require_scalar=True, bindings=bindings)
            if winner is not None:
                matches = [matches[winner]]
            elif named or explicit or by_reference or special:
                return None
        elif named or explicit or by_reference or special:
            return None
        if (count == 0 and len(matches) > 1 and
                len({row[0] for row in matches}) == 1 and all(
                    row[8] and row[2] in (receiver, 'object') for row in matches)):
            exact = [row for row in matches if row[2] == receiver]
            if exact:
                matches = exact
            without_optional = [row for row in matches if row[3] == 0]
            if without_optional:
                matches = without_optional
        if (len(matches) > 1 and len({row[0] for row in matches}) == 1 and
                len({row[2] for row in matches}) == 1 and all(row[4] for row in matches)):
            winner = scalar_best(arguments, [row[5] for row in matches])
            if winner is not None:
                matches = [matches[winner]]
        if len(matches) != 1:
            return None
        row = matches[0]
        _, location, kind, arity, supported = row[:5]
        if row[10] and row[10].params:
            return location if kind in (receiver, 'object', 'generic') else None
        accepts_optional = row[8] and row[9] <= count <= arity
        return location if (supported and arity == count or accepts_optional) and (
            kind in (receiver, 'object', 'generic')) else None


def pattern_only_action_parameter(invocation, element, method, owner, raw, codec, bindings, aliases, namespaces=None):
    """Both Action targets are valid if the parameter is only an exact reference-type pattern subject."""
    function = invocation.child_by_field_name('function')
    name = function.child_by_field_name('name') if function else None
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') if name else ''
    if (not spelling or not cli_extension_absent(spelling, bindings, namespaces) or
            not bindings.source_extension_inventory_complete or not bindings.reference_type(element)):
        return False
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    expression = next((c for c in rows[0].named_children if c.type == 'lambda_expression'), None) if len(rows) == 1 else None
    parameter = expression.child_by_field_name('parameters') if expression else None
    body = expression.child_by_field_name('body') if expression else None
    if not parameter or parameter.type != 'implicit_parameter' or not body:
        return False
    parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
    pending, found = [body], False
    while pending:
        node = pending.pop()
        if node.type == 'identifier' and raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@') == parameter_name:
            parent = node.parent
            if parent.type != 'is_pattern_expression' or parent.child_by_field_name('expression') != node:
                return False
            pattern = parent.child_by_field_name('pattern')
            kind = pattern.child_by_field_name('type') if pattern and pattern.type == 'declaration_pattern' else None
            value = bindings.value_type(kind, raw, codec, owner, method, aliases)
            if (not value or not bindings.reference_type(value) or not bindings.conversion_safe((element, value)) or
                    not (bindings.implicit_conversion(element, value) or bindings.implicit_conversion(value, element))):
                return False
            found = True
        pending.extend(node.named_children)
    return found


def declared_func_selector(expression, invocation, input_type, method, owner, raw, codec, bindings, aliases):
    """An exact method parameter Func<TInput,TResult> can infer the forwarded generic result."""
    from csharp_receiver_binding import SCOPED_EXPRESSIONS, generic_parts
    from csharp_scalar_binding import open_external_parameter
    if method.type != 'method_declaration':
        return False
    current = invocation.parent
    while current != method:
        if not current or current.type in SCOPED_EXPRESSIONS:
            return False
        current = current.parent
    spelling = raw[expression.start_byte:expression.end_byte].decode(codec).removeprefix('@')
    parameters = method.child_by_field_name('parameters')
    matches = [p for p in parameters.named_children if p.type == 'parameter' and
               (n := p.child_by_field_name('name')) and
               raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == spelling] if parameters else []
    if len(matches) != 1 or any(c.type == 'modifier' for c in matches[0].children):
        return False
    kind = matches[0].child_by_field_name('type')
    if not kind:
        return False
    generics = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    generic_names = [raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@')
                     for p in generics.named_children if (n := p.child_by_field_name('name'))] if generics else []
    value = (bindings.external_value_type(kind, raw, codec, owner, method, aliases) or
             open_external_parameter(kind, raw, codec, bindings, owner, method, aliases, generic_names))
    parts = generic_parts(value) if value else None
    if (not parts or parts[0] != '@external::System.Func' + chr(96) + '2' or
            len(parts[1]) != 2 or parts[1][0] != input_type):
        return False
    slot = parts[1][1]
    if re.fullmatch(r'#~[0-9]+', slot):
        return int(slot[2:]) < len(generic_names)
    return bindings.exact_pair_slot(owner, slot)


def zero_input_func_shape(method, raw, codec, bindings, owner, aliases, nominal):
    """Exactly one generic slot inferred only from a zero-input Func<T>."""
    from csharp_scalar_binding import scalar_signature

    signature = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                                 bindings=bindings, owner=owner, aliases=aliases, extension=True)
    func = 'System.Func' + chr(96) + '1'
    info = bindings.external_types.get(func)
    return bool(signature and list(signature) == [nominal, '@external::' + func + '<#~0>'] and
                signature.generic_arity == 1 and not signature.params and not any(signature.modes) and
                not any(signature.optional) and info and info[0] == 'class' and
                tuple(info[1][:1]) == ('System.MulticastDelegate',) and func not in bindings.types)


def zero_input_func_returns_type_parameter(method, raw, codec):
    """The declared result must be the same single generic type as Func<T>."""
    parameters = method.child_by_field_name('type_parameters')
    items = [c for c in parameters.named_children if c.type == 'type_parameter'] if parameters else []
    returns = method.child_by_field_name('returns')
    name = items[0].child_by_field_name('name') if len(items) == 1 else None
    return bool(name and returns and returns.type == 'identifier' and not method.has_error and
                not any(c.type == 'type_parameter_constraints_clause' for c in method.named_children) and
                raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') ==
                raw[returns.start_byte:returns.end_byte].decode(codec).removeprefix('@'))


def generic_func_selector_shape(method, raw, codec, bindings, owner, aliases, nominal):
    """Known nominal receiver and one Func<TInput,TResult> per independent type parameter."""
    from csharp_receiver_binding import generic_parts
    from csharp_scalar_binding import scalar_signature

    signature = scalar_signature(method, raw, codec, allow_static=True, allow_generic=True,
                                 bindings=bindings, owner=owner, aliases=aliases, extension=True)
    if (not signature or signature[0] != nominal or not signature.generic_arity or
            signature.generic_arity != len(signature) - 1 or signature.params or
            any(signature.modes) or any(signature.optional)):
        return None
    func = 'System.Func' + chr(96) + '2'
    info = bindings.external_types.get(func)
    if not info or info[0] != 'class' or info[1][:1] != ('System.MulticastDelegate',) or func in bindings.types:
        return None
    inputs, slots = [], []
    for value in signature[1:]:
        parts = generic_parts(value)
        if not parts or parts[0] != '@external::' + func or len(parts[1]) != 2:
            return None
        input_type, result = parts[1]
        if (not input_type.startswith('external::') or
                bindings.external_types.get(input_type[10:], (None,))[0] != 'class' or
                not re.fullmatch(r'#~[0-9]+', result)):
            return None
        inputs.append(input_type)
        slots.append(int(result[2:]))
    return tuple(inputs) if sorted(slots) == list(range(signature.generic_arity)) else None


def single_source_class_constraint(method, owner, raw, codec, bindings, aliases):
    """One method type slot constrained directly to a known source class."""
    parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    rows = [p for p in parameters.named_children if p.type == 'type_parameter'] if parameters else []
    name = rows[0].child_by_field_name('name') if len(rows) == 1 else None
    clauses = [c for c in method.named_children if c.type == 'type_parameter_constraints_clause']
    if not name or len(clauses) != 1:
        return None
    slot = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    children = [c for c in clauses[0].named_children if c.type != 'comment']
    if (len(children) != 2 or raw[children[0].start_byte:children[0].end_byte].decode(codec).removeprefix('@') != slot or
            children[1].type != 'type_parameter_constraint' or len(children[1].named_children) != 1):
        return None
    value = bindings.value_type(children[1].named_children[0], raw, codec, owner, method, aliases or {})
    return (slot, value) if value and value.startswith('@global::') and bindings.resolve(('', value[1:])) in bindings.classes else None


def exact_generic_slot(node, slot, definition, method, owner, raw, codec, bindings):
    """Exact generic CLI definition with a single named method slot."""
    generic = node if node and node.type == 'generic_name' else node.child_by_field_name('name') if node else None
    if not generic or generic.type != 'generic_name':
        return False
    identifier = next((c for c in generic.named_children if c.type == 'identifier'), None)
    arguments = next((c for c in generic.named_children if c.type == 'type_argument_list'), None)
    values = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
    if (not identifier or len(values) != 1 or values[0].type != 'identifier' or
            raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') != slot):
        return False
    prefix = raw[node.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
    return (not bindings.scoped_type(prefix, owner, method, 1) and
            bindings.scoped_type(prefix, owner, method, 1, external=True) == definition and definition not in bindings.types)


def exact_nested_list_sequence_return(node, slot, method, owner, raw, codec, bindings):
    """Exact declared IEnumerable<List<method-slot>> result."""
    generic = node if node and node.type == 'generic_name' else node.child_by_field_name('name') if node else None
    if not generic or generic.type != 'generic_name':
        return False
    identifier = next((c for c in generic.named_children if c.type == 'identifier'), None)
    arguments = next((c for c in generic.named_children if c.type == 'type_argument_list'), None)
    values = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
    if not identifier or len(values) != 1:
        return False
    prefix = raw[node.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
    enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
    list_type = 'System.Collections.Generic.List' + chr(96) + '1'
    return (not bindings.scoped_type(prefix, owner, method, 1) and
            bindings.scoped_type(prefix, owner, method, 1, external=True) == enumerable and enumerable not in bindings.types and
            exact_generic_slot(values[0], slot, list_type, method, owner, raw, codec, bindings))


def exact_open_sequence_receiver(invocation, receiver, method, owner, raw, codec, bindings, aliases, namespaces, spelling):
    """Only a declared, unshadowed exact open IEnumerable<T> method formal."""
    from csharp_scalar_binding import exact_open_sequence_identity
    from csharp_assembly_types import valid_extension_namespace
    ext = bindings.extension_bindings
    if (invocation.has_error or method.has_error or not ext or ext.static_import or not ext.global_scope_complete or
            not bindings.source_extension_inventory_complete or not namespaces or '' not in namespaces or
            any(not valid_extension_namespace(scope) for scope in namespaces) or
            any(imported.split('.')[0] in bindings.global_aliases for imported in ext.imports) or
            not cli_extension_absent(spelling, bindings, namespaces)):
        return False
    generics = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    slots = [p.child_by_field_name('name') for p in generics.named_children if p.type == 'type_parameter'] if generics else []
    if len(slots) != 1 or not slots[0]:
        return False
    slot = raw[slots[0].start_byte:slots[0].end_byte].decode(codec).removeprefix('@')
    enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
    return (exact_open_sequence_identity('@external::' + enumerable + '<#~0>', bindings) and
            bindings.external_extension_safe((owner, 'external::' + enumerable), spelling) and
            open_formal_parameter(receiver, method, owner, raw, codec, bindings, aliases, slot, enumerable))


def open_formal_parameter(node, method, owner, raw, codec, bindings, aliases, slot, definition, lambda_scope=None):
    """An exact declared generic method parameter, not a captured value guess."""
    from csharp_receiver_binding import anonymous_shadows, SCOPED_EXPRESSIONS, scope_shadows

    if not node or node.type != 'identifier':
        return False
    spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
    arguments = method.child_by_field_name('parameters')
    items = [p for p in arguments.named_children if p.type == 'parameter' and
             (n := p.child_by_field_name('name')) and
             raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == spelling] if arguments else []
    if (len(items) != 1 or any(c.type == 'modifier' and
            raw[c.start_byte:c.end_byte].decode(codec) not in ('this',) for c in items[0].named_children) or
            not exact_generic_slot(items[0].child_by_field_name('type'), slot, definition,
                                   method, owner, raw, codec, bindings)):
        return False
    scoped = anonymous_shadows(node, method, raw, codec)
    if scoped is None or spelling in scoped:
        return False
    current = node.parent
    while current and current != method:
        if current.type == 'foreach_statement':
            variable = current.child_by_field_name('left')
            if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                return False
        elif current.type in ('for_statement', 'using_statement', 'catch_clause'):
            if scope_shadows(current, spelling, raw, codec) is not False:
                return False
        elif current.type in SCOPED_EXPRESSIONS and current != lambda_scope:
            return False
        if current.type == 'block' and spelling in bindings.local_declarations(current, raw, codec):
            return False
        current = current.parent
    return current == method


def constrained_action_member_call(node, name, effective, parameter, method, owner, raw, codec, bindings, aliases):
    """Literal arguments on one complete effective source class member group."""
    from csharp_scalar_binding import known_enum, positional_literal_arguments, select_overload

    target = bindings.resolve(effective)
    key = target, name
    rows = bindings.scalar_result_methods.get(key)
    if (target not in bindings.classes or target in bindings.incomplete_type_bases or
            bindings.type_parameters.get(target) or key in bindings.members or key in bindings.nested_names or
            not rows or not bindings.callback_group_safe(target, name, method)):
        return None
    def capture(part):
        if part.type != 'identifier' or raw[part.start_byte:part.end_byte].decode(codec).removeprefix('@') == parameter:
            return None
        root = bindings.receiver(part, method, owner, raw, codec, aliases)
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference:
            return None
        resolved = bindings.resolve(reference)
        if resolved in bindings.enum_members:
            return '@global::' + resolved.replace('+', '.')
        value = reference[1][1:] if reference[1].startswith('#') else '@' + reference[1]
        return value if value in PRIMITIVES or known_enum(value, bindings) else None

    values = positional_literal_arguments(node, raw, codec, capture)
    if values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())):
        return None
    arities = bindings.callback_exact_arity_groups.get(key, {})
    if arities:
        # A void/ref or otherwise unsupported overload cannot participate
        # when its fully proved arity excludes the actual positional count.
        # Unknown metadata and optional/params-compatible candidates block.
        rows = [row for i, row in enumerate(rows) if row is not None or i not in arities or
                arities[i][0] <= len(values) <= arities[i][1]]
    if not rows or any(row is None or not row[2] and target != owner for row in rows):
        return None
    signatures = {i: row[0] for i, row in enumerate(rows)}
    selected = select_overload(values, list(signatures), signatures, require_scalar=True, bindings=bindings)
    return tuple(values) if selected is not None else None


def open_enumerable_action(invocation, receiver, method, owner, raw, codec, bindings, aliases):
    """Prove an open IEnumerable<T> receiver and callback without closing T."""
    generics = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    names = [p.child_by_field_name('name') for p in generics.named_children
             if p.type == 'type_parameter'] if generics else []
    if len(names) != 1 or not names[0]:
        return None
    slot = raw[names[0].start_byte:names[0].end_byte].decode(codec).removeprefix('@')
    enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
    action = 'System.Action' + chr(96) + '1'
    info = bindings.external_types.get(action)
    if (not info or info[0] != 'class' or info[1][:1] != ('System.MulticastDelegate',) or action in bindings.types or
            not open_formal_parameter(receiver, method, owner, raw, codec, bindings, aliases, slot, enumerable)):
        return None
    bound = single_source_class_constraint(method, owner, raw, codec, bindings, aliases)
    element = bound[1] if bound else '~0'
    shape = lambda_action_shape(invocation, element, method, owner, raw, codec, bindings, aliases)
    if not shape or shape[0] != 1:
        return None
    arguments = invocation.child_by_field_name('arguments')
    argument = next(c for c in arguments.named_children if c.type == 'argument')
    expression = next(c for c in argument.named_children if c.type == 'lambda_expression')
    parameter_node = expression.child_by_field_name('parameters')
    parameter = raw[parameter_node.start_byte:parameter_node.end_byte].decode(codec).removeprefix('@')
    body = expression.child_by_field_name('body')
    # Every contextual T usage must be proved before installing a constraint
    # as an effective source receiver for the callback's inner references.
    # A forwarded Action<T> proves applicability without a closed type.
    forwarded = False
    proved_receivers, parameter_uses, proved_calls = set(), set(), {}
    effective = (owner, element[1:]) if bound else None
    pending = [body]
    while pending:
        node = pending.pop()
        if node.type == 'identifier' and raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@') == parameter:
            parameter_uses.add(node.id)
        if node.type == 'invocation_expression':
            function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
            if function and args:
                rows = [c for c in args.named_children if c.type != 'comment']
                values = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' and not rows[0].child_by_field_name('name') else []
                if (len(values) == 1 and values[0].type == 'identifier' and
                        raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') == parameter and
                        open_formal_parameter(function, method, owner, raw, codec, bindings, aliases, slot, action, expression)):
                    forwarded = True
                elif effective and function.type == 'member_access_expression':
                    target, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
                    if (target and target.type == 'identifier' and member and member.type == 'identifier' and
                            raw[target.start_byte:target.end_byte].decode(codec).removeprefix('@') == parameter):
                        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                        if (no_extension_alternative(name, bindings) and
                                bindings.external_extension_safe((owner,'external::System.Object'), name)):
                            proved = constrained_action_member_call(node, name, effective, parameter,
                                                                     method, owner, raw, codec, bindings, aliases)
                            if proved is not None:
                                proved_receivers.add(target.id)
                                proved_calls[node.id] = proved
        if effective and node.type == 'member_access_expression' and array_lambda_member(
                node, parameter, element, owner, raw, codec, bindings):
            proved_receivers.add(node.child_by_field_name('expression').id)
        pending.extend(node.named_children)
    if not forwarded and not proved_receivers:
        return None
    complete = parameter_uses == proved_receivers
    return expression, parameter, effective if complete else None, proved_calls if complete else {}


def generic_enumerable_action_shape(method, rows, raw, codec, bindings, owner, receiver_kind='IEnumerable'):
    """Recognize the exact IEnumerable<T>, Action<T> family, not every generic interface."""
    node = rows[0].child_by_field_name('type')
    generic = node if node and node.type == 'generic_name' else node.child_by_field_name('name') if node else None
    if not generic or generic.type != 'generic_name':
        return False
    identifier = next((c for c in generic.named_children if c.type == 'identifier'), None)
    if not identifier:
        return False
    prefix = raw[node.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
    enumerable = 'System.Collections.Generic.' + receiver_kind + chr(96) + '1'
    action = 'System.Action' + chr(96) + '1'
    info = bindings.external_types.get(action)
    return (not bindings.scoped_type(prefix, owner, method, 1) and
            bindings.scoped_type(prefix, owner, method, 1, external=True) == enumerable and
            info and info[0] == 'class' and info[1][:1] == ('System.MulticastDelegate',) and
            action not in bindings.types)


def generic_array_shape(method, rows, raw, codec, bindings, owner, aliases):
    """Classify known array, generic collection and non-generic delegate overloads."""
    def spelling(node):
        return re.sub(r'\s+', '', raw[node.start_byte:node.end_byte].decode(codec)) if node else ''

    parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
    names = [spelling(p.child_by_field_name('name')) for p in parameters.named_children] if parameters else []
    modifiers = {spelling(c) for c in method.named_children if c.type == 'modifier'}
    if (len(names) > 2 or not all(names) or len(rows) not in (1, 2) or
            'static' not in modifiers or not modifiers.intersection({'public', 'internal'}) or
            modifiers.intersection({'private', 'protected'}) or '+' in owner or '\x60' in owner or
            any(c.type == 'type_parameter_constraints_clause' for c in method.named_children) or
            any(c.type == 'params' for c in method.child_by_field_name('parameters').children) or
            [spelling(c) for c in rows[0].named_children if c.type == 'modifier'] != ['this'] or
            any(c.type in ('modifier', '=') for row in rows[1:] for c in row.children)):
        return None

    def framework_type(kind, full, arguments=()):
        suffix = '<' + ','.join(arguments) + '>' if arguments else ''
        if not kind.endswith(suffix):
            return False
        prefix = kind[:-len(suffix)] if suffix else kind
        simple = full.rpartition('.')[2]
        arity = len(arguments)
        key = full + ('`' + str(arity) if arity else '')
        if not bindings or key in bindings.types:
            return False
        if prefix == 'global::' + full:
            return True
        if (prefix not in (simple, full) or prefix.split('.')[0] in bindings.global_aliases or
                any(prefix.split('.')[0] in scope for scope in (aliases or {}).values())):
            return False
        return (not bindings.scoped_type(prefix, owner, method, arity) and
                bindings.scoped_type(prefix, owner, method, arity, external=True) == key)

    receiver = spelling(rows[0].child_by_field_name('type'))
    action = spelling(rows[1].child_by_field_name('type')) if len(rows) == 2 else ''
    prefix = 'System.Collections.Generic.'
    if not names:
        if (framework_type(receiver, 'System.Collections.IEnumerable') and
                framework_type(action, 'System.Action', ('object',))):
            return 'object_sequence', 1
        return None
    if len(names) == 2:
        for index, nested in enumerate(('.KeyCollection', '.ValueCollection')):
            if (receiver.endswith(nested) and
                    framework_type(receiver[:-len(nested)], prefix + 'Dictionary', tuple(names)) and
                    framework_type(action, 'System.Action', (names[index],))):
                return 'concrete_collection', 1
        return None
    if action and not framework_type(action, 'System.Action', tuple(names)):
        return None
    if receiver == names[0] + '[]':
        return 'array', len(rows) - 1
    if any(framework_type(receiver, prefix + kind, tuple(names)) for kind in
           ('IEnumerable', 'ICollection', 'IList', 'IReadOnlyCollection', 'IReadOnlyList')):
        return 'interface', len(rows) - 1
    if any(framework_type(receiver, prefix + kind, tuple(names)) for kind in ('List', 'Queue', 'Stack', 'HashSet')):
        return 'concrete_collection', len(rows) - 1
    return None


def lambda_local_index_type(node, method, raw, codec, bindings):
    kind = lambda_local_primitive_type(node, method, raw, codec, bindings)
    return kind if kind in ('int', 'string') else None


def lambda_local_primitive_type(node, method, raw, codec, bindings):
    """Prove an ordinary explicitly typed local in the nearest anonymous body."""
    from csharp_receiver_binding import SCOPED_EXPRESSIONS

    spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
    current = node.parent
    while current and current != method:
        if current.type in SCOPED_EXPRESSIONS:
            return None
        if current.type == 'block':
            entry = bindings.local_declarations(current, raw, codec).get(spelling)
            if entry:
                statement, declaration, _, _ = entry
                if (statement.end_byte > node.start_byte or
                        any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                    return None
                kind = primitive_type(declaration.child_by_field_name('type'), raw, codec)
                return kind if kind in PRIMITIVES else None
        current = current.parent
    return None


def captured_index_type(node, method, owner, raw, codec, bindings, aliases):
    """Prove a scoped scalar index key or a getter on a captured value."""
    from csharp_receiver_binding import anonymous_shadows, local_names, static_scope

    root = node if node.type == 'identifier' else node.child_by_field_name('expression')
    if not root or root.type not in ('identifier', 'this'):
        return None
    if root.type == 'identifier':
        spelling = raw[root.start_byte:root.end_byte].decode(codec).removeprefix('@')
        shadows = anonymous_shadows(root, method, raw, codec)
        # A shadow must have its own proven declaration. Never fall back
        # to the outer type for a lambda parameter or unknown local.
        if shadows is None:
            return None
        if spelling in shadows:
            return lambda_local_index_type(root, method, raw, codec, bindings) if node == root else None
        receiver = bindings.receiver(root, method, owner, raw, codec, aliases)
        if receiver and receiver[0] == 'type':
            reference = receiver[1]
        else:
            names = local_names(method, raw, codec)
            if names is None or spelling in names:
                return None
            implicit = bindings.implicit_member(root, method, owner, raw, codec, names)
            kind = bindings.scalar_member(owner, spelling, owner, False) if implicit else None
            if node.type == 'identifier':
                return kind if kind in ('int', 'string') else None
            if kind and kind.startswith('@'):
                reference = owner, kind[1:]
            else:
                # A simple identifier can instead qualify a source static
                # member. Require the declaration prepass to rule out value
                # shadows, including inherited library members.
                if (receiver or node.type != 'member_access_expression' or '+' in owner or
                        method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration') or
                        not bindings.unshadowed_qualifier(owner, spelling)):
                    return None
                member = node.child_by_field_name('name')
                if not member or member.type != 'identifier':
                    return None
                reference = bindings.reference(root, owner, method, raw, codec, aliases)
                target = bindings.resolve(reference)
                name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                kind = bindings.scalar_member(target, name, owner, True, reference) if target else None
                return kind if kind in ('int', 'string') else None
    else:
        if static_scope(method, raw, codec):
            return None
        reference = None
    if node.type == 'identifier':
        return reference[1][1:] if reference and reference[1] in ('#int', '#string') else None
    if node.type != 'member_access_expression':
        return None
    member = node.child_by_field_name('name')
    if not member or member.type != 'identifier':
        return None
    spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
    target = owner if root.type == 'this' else bindings.resolve(reference)
    kind = (bindings.scalar_member(target, spelling, owner, False, reference) if target
            else bindings.external_member(reference, spelling))
    return kind if kind in ('int', 'string') else None


def array_lambda_indexer(node, parameter, element, method, owner, raw, codec, bindings, aliases):
    """Accept a direct indexer or exact external chain rooted in the element."""
    if node.type != 'element_access_expression':
        return None
    receiver = node.child_by_field_name('expression')
    if not receiver:
        return None
    if receiver.type != 'identifier':
        # A longer chain must start at this lambda parameter and prove every
        # getter and indexer from reference metadata, including literal keys.
        if not element.startswith('@external::'):
            return None
        reference = bindings.external_expression_reference(
            node, method, owner, raw, codec, aliases, root=(parameter, (owner, element[1:])))
        return reference[1][1:] if reference and reference[1].startswith('#') and reference[1][1:] in PRIMITIVES else None
    if raw[receiver.start_byte:receiver.end_byte].decode(codec) != parameter:
        return None
    subscript = node.child_by_field_name('subscript')
    args = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
    if len(args) != 1 or args[0].type != 'argument' or args[0].child_by_field_name('name'):
        return None
    expressions = [c for c in args[0].named_children if c.type != 'comment']
    if len(expressions) != 1 or any(c.type in ('ref', 'out', 'in') for c in args[0].children):
        return None
    key = expressions[0]
    literal = key.type in ('integer_literal', 'string_literal')
    from csharp_scalar_binding import numeric_literal_type
    spelling = raw[key.start_byte:key.end_byte].decode(codec)
    key_type = (numeric_literal_type(key.type, spelling) if key.type == 'integer_literal' else
                ('string' if not spelling.lower().endswith('u8') else None) if key.type == 'string_literal'
                else captured_index_type(key, method, owner, raw, codec, bindings, aliases))
    if key_type not in ('int', 'string'):
        return None
    if element == 'string' and key_type == 'int':
        return 'char'
    if element.startswith('@external::'):
        result = bindings.external_indexer((owner, element[1:]), None if literal else key_type)
        return result if result in PRIMITIVES else None
    return None


def array_lambda_string_setter(node, parameter, element, method, owner, raw, codec, bindings, aliases):
    """Prove an external string setter on an exact string-keyed indexed value."""
    if element != 'string' or node.type != 'assignment_expression' or node.has_error:
        return False
    left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
    if (not left or left.type != 'member_access_expression' or not right or right.type != 'identifier' or
            raw[right.start_byte:right.end_byte].decode(codec).removeprefix('@') != parameter or
            not any(c.type == '=' for c in node.children)):
        return False
    outer_name, getter = left.child_by_field_name('name'), left.child_by_field_name('expression')
    if not outer_name or outer_name.type != 'identifier' or not getter or getter.type != 'member_access_expression':
        return False
    getter_name, access = getter.child_by_field_name('name'), getter.child_by_field_name('expression')
    if not getter_name or getter_name.type != 'identifier' or not access or access.type != 'element_access_expression':
        return False
    key = indexer_key_expression(access)
    if not key:
        return False
    container, operand = key
    # Only a direct parameter in a built-in string concat. The other side
    # must be statically a string without using the contextual parameter.
    if operand.type != 'binary_expression':
        return False
    op, a, b = (operand.child_by_field_name(name) for name in ('operator', 'left', 'right'))
    if not op or op.type != '+' or not a or not b:
        return False
    def is_parameter(value):
        return value.type == 'identifier' and raw[value.start_byte:value.end_byte].decode(codec).removeprefix('@') == parameter
    other = b if is_parameter(a) else a if is_parameter(b) else None
    if not other:
        return False
    from csharp_receiver_binding import local_names
    context = node.parent
    while context and context != method and context.type != 'lambda_expression':
        context = context.parent
    if not context or context == method:
        return False
    body = context.child_by_field_name('body')
    lexical = local_names(method, raw, codec)
    inner = local_names(body, raw, codec) if body else None
    if lexical is None or inner is None or parameter in lexical | inner:
        return False
    pending = [other, container]
    while pending:
        item = pending.pop()
        if is_parameter(item) or item.type in ('lambda_expression', 'query_expression', 'interpolated_string_expression'):
            return False
        pending.extend(item.named_children)
    def scalar_operand(value):
        proven = primitive_receiver(value, method, owner, raw, codec, bindings, aliases)
        if type(proven) is str and proven in PRIMITIVES:
            return proven
        captured = captured_index_type(value, method, owner, raw, codec, bindings, aliases)
        if captured in PRIMITIVES:
            return captured
        if value.type == 'binary_expression':
            operator, lhs, rhs = (value.child_by_field_name(name) for name in ('operator', 'left', 'right'))
            if operator and operator.type == '+' and lhs and rhs:
                lkind, rkind = scalar_operand(lhs), scalar_operand(rhs)
                if (lkind == 'string' and rkind in PRIMITIVES or
                        rkind == 'string' and lkind in PRIMITIVES):
                    return 'string'
        return None
    if scalar_operand(other) != 'string':
        return False
    reference = bindings.external_expression_reference(container, method, owner, raw, codec, aliases)
    indexed = bindings.external_indexer(reference, 'string')
    if not indexed or not indexed.startswith('@external::') or indexed[11:] in bindings.types:
        return False
    header = bindings.external_member((owner, indexed[1:]), raw[getter_name.start_byte:getter_name.end_byte].decode(codec))
    if not header or not header.startswith('@external::'):
        return False
    name = raw[outer_name.start_byte:outer_name.end_byte].decode(codec)
    current, seen = header[11:], set()
    while current not in seen:
        seen.add(current)
        info = bindings.external_types.get(current)
        if not info or info[0] != 'class' or current in bindings.types:
            return False
        if name in info[2]:
            return bool(len(info) > 35 and info[35].get(name) == 'string')
        current = info[1][0] if info[1] else None
    return False


def array_lambda_member(node, parameter, element, owner, raw, codec, bindings):
    """Prove a direct getter absent on object for a known nominal array element."""
    if node.type != 'member_access_expression':
        return None
    receiver, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') != parameter):
        return None
    name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
    if name in OBJECT_MEMBERS or not element.startswith(('@external::', '@global::')):
        return None
    obj = bindings.external_types.get('System.Object')
    if not obj or obj[0] != 'class' or name in obj[2]:
        return None
    reference = owner, element[1:]
    if element.startswith('@external::'):
        # A closed KeyValuePair<K,V> getter may return a nominal source
        # or external value, not only a primitive. Its verified VAR slot
        # still excludes Action<object>, even if the lambda never uses Key.
        pair = bindings.key_value_pair_getter_reference(reference, name)
        if pair:
            return pair[1][1:] if pair[1].startswith('#') else '@' + pair[1]
        return bindings.external_member(reference, name)
    target = bindings.resolve(reference)
    return bindings.scalar_member(target, name, owner, False, reference) if target else None


def external_array_invocation(invocation, method, owner, raw, codec, bindings, aliases):
    """Prove an external array result from reference metadata, not method spelling."""
    from csharp_scalar_binding import scalar_arguments
    function = invocation.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if not receiver or receiver.type not in ('identifier', 'typeof_expression', 'member_access_expression', 'invocation_expression') or not name or name.type != 'identifier':
        return None
    if receiver.type == 'typeof_expression':
        # typeof(T), including open/generic operands, has exact System.Type
        # static identity. Require that nominal CLI type and result signature.
        if (receiver.has_error or not receiver.child_by_field_name('type') or
                bindings.external_types.get('System.Type', (None,))[0] != 'class' or
                'System.Type' in bindings.types):
            return None
        reference = owner, 'external::System.Type'
    elif receiver.type == 'member_access_expression':
        reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases or {})
    elif receiver.type == 'invocation_expression':
        from csharp_scalar_binding import type_indexer_operand
        if type_indexer_operand(receiver, method, owner, raw, codec, bindings, aliases or {}) != '@external::System.Type':
            return None
        reference = owner, 'external::System.Type'
    else:
        root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference and receiver.type in ('identifier', 'member_access_expression'):
        # An exact source field/getter with external nominal static type
        # may not appear in the ordinary local receiver table. Reuse its
        # lexical/source access proof; an unknown local is not a member.
        value = bindings.linq_source_member_value(receiver, method, owner, raw, codec, aliases or {})
        if (value and value.startswith('@external::') and value[11:] not in bindings.types and
                bindings.external_types.get(value[11:], (None,))[0] == 'class'):
            reference = owner, value[1:]
    if (not reference or not reference[1].startswith('external::') or
            reference[1][10:] in bindings.types):
        return None
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    encoding = bindings.external_types.get('System.Text.Encoding')
    encoding_string_vector = bool(reference[1] == 'external::System.Text.Encoding' and spelling == 'GetBytes' and
                                  encoding and encoding[0] == 'class' and spelling in encoding[2] and
                                  len(encoding) > 40 and encoding[40].get('GetBytes') == 'string_vector')
    if not encoding_string_vector and not bindings.external_array_overloads(reference, spelling):
        return None
    values = scalar_arguments(invocation, method, raw, codec, bindings, owner, aliases)
    if (values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or
            getattr(values, 'type_arguments', ())):
        return None
    if encoding_string_vector:
        return 'byte' if list(values) == ['string'] else None
    return bindings.external_array_result(reference, spelling, values)


def exact_external_byte_producer(node, method, owner, raw, codec, bindings, aliases):
    """The closed Encoding.GetBytes or MemoryStream.ToArray byte producer."""
    if not node or node.type != 'invocation_expression' or node.has_error:
        return False
    function = node.child_by_field_name('function')
    receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
    name = function.child_by_field_name('name') if receiver else None
    if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
        return False
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    expected = {'GetBytes': 'System.Text.Encoding', 'ToArray': 'System.IO.MemoryStream'}.get(spelling)
    if not expected:
        return False
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    return bool(reference and reference[1] == 'external::' + expected and
                external_array_invocation(node, method, owner, raw, codec, bindings, aliases) == 'byte')


def inline_array_element(node, method, owner, raw, codec, bindings, aliases):
    """Only exact vectors: declared element type or homogeneous scalar literals."""
    from csharp_scalar_binding import homogeneous_implicit_array, numeric_literal_type
    while node and node.type == 'parenthesized_expression':
        parts = [c for c in node.named_children if c.type != 'comment']
        node = parts[0] if len(parts) == 1 else None
    if not node or node.has_error:
        return None
    if node.type == 'array_creation_expression':
        kind = node.child_by_field_name('type')
        if not kind or kind.type != 'array_type':
            return None
        rank, element = kind.child_by_field_name('rank'), kind.child_by_field_name('type')
        if (not rank or not element or element.type == 'array_type' or
                any(c.type == ',' for c in rank.children)):
            return None
        return bindings.value_type(element, raw, codec, owner, method, aliases)
    if node.type != 'implicit_array_creation_expression':
        return None

    def literal_type(item):
        spelling = raw[item.start_byte:item.end_byte].decode(codec)
        if item.type in ('integer_literal', 'real_literal'):
            return numeric_literal_type(item.type, spelling)
        value = {'string_literal': 'string', 'verbatim_string_literal': 'string', 'raw_string_literal': 'string',
                 'boolean_literal': 'bool', 'character_literal': 'char'}.get(item.type)
        return None if value == 'string' and spelling.lower().endswith('u8') else value

    vector = homogeneous_implicit_array(node, literal_type)
    return vector[:-2] if vector else None


def array_lambda_key_requires_element(node, parameter, element, method, owner, raw, codec, bindings, aliases):
    """An exact string-key indexer on a captured external class excludes object."""
    if node.type != 'element_access_expression' or element != 'string':
        return False
    receiver, subscript = node.child_by_field_name('expression'), node.child_by_field_name('subscript')
    if not receiver or receiver.type != 'identifier' or not subscript:
        return False
    if raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') == parameter:
        return False
    rows = [c for c in subscript.named_children if c.type != 'comment']
    if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return False
    values = [c for c in rows[0].children if c.type != 'comment']
    if (len(values) != 1 or values[0].type != 'identifier' or
            raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') != parameter):
        return False
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference or not reference[1].startswith('external::'):
        return False
    name, seen = reference[1][10:], set()
    matched = False
    while name not in seen:
        seen.add(name)
        info = bindings.external_types.get(name)
        if not info or info[0] != 'class' or name in bindings.types:
            return False
        if info[3] != '':
            signatures = info[6] if len(info) > 6 else ()
            if (not info[3] or not signatures or any(len(sig) != 1 or
                    not callback_conversion_excluded('object', sig[0], bindings) for sig in signatures)):
                return False
            if not matched:
                matched = sum(tuple(sig) == ('string',) for sig in signatures) == 1
                if not matched:
                    return False
        if name == 'System.Object':
            return matched
        name = info[1][0] if info[1] else ''
    return False


def declared_array_element(receiver, method, owner, raw, codec, bindings, aliases, allow_using=False, allow_property=False):
    """Prove a nominal one-dimensional array; List encoding is not evidence."""
    from csharp_receiver_binding import SCOPED_EXPRESSIONS, anonymous_shadows, scope_shadows

    if method.type not in ('method_declaration', 'constructor_declaration') and not (allow_property and method.type == 'property_declaration'):
        return None
    if receiver.type in ('array_creation_expression', 'implicit_array_creation_expression', 'parenthesized_expression'):
        return inline_array_element(receiver, method, owner, raw, codec, bindings, aliases)
    if receiver.type == 'invocation_expression':
        return external_array_invocation(receiver, method, owner, raw, codec, bindings, aliases)
    if receiver.type != 'identifier':
        return None
    name = raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
    current, kind, local = receiver.parent, None, None
    while current != method:
        if not current:
            return None
        if current.type == 'foreach_statement':
            variable = current.child_by_field_name('left')
            if (not variable or variable.type != 'identifier' or
                    raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == name):
                return None
        elif current.type == 'for_statement':
            # Only cross a loop body whose entire header is proved not to
            # introduce the array name. Header expressions remain excluded.
            body = current.child_by_field_name('body')
            if (current.has_error or not body or
                    not body.start_byte <= receiver.start_byte < receiver.end_byte <= body.end_byte or
                    scope_shadows(current, name, raw, codec) is not False):
                return None
        elif current.type == 'using_statement' and allow_using:
            # The exact vector proof may read a typed outer variable in a
            # resource acquisition only when the entire header proves no shadow.
            if current.has_error or scope_shadows(current, name, raw, codec) is not False:
                return None
        elif current.type in SCOPED_EXPRESSIONS:
            return None
        if current.type == 'block':
            entry = bindings.local_declarations(current, raw, codec).get(name)
            if entry:
                statement, declaration, _, _ = entry
                if statement.end_byte > receiver.start_byte:
                    return None
                kind = declaration.child_by_field_name('type')
                local = entry
                break
        current = current.parent
    if kind is None:
        parameters = method.child_by_field_name('parameters')
        matches = [p for p in parameters.named_children if p.type == 'parameter' and
                   (n := p.child_by_field_name('name')) and
                   raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == name] if parameters else []
        # Tree-sitter may put the trailing params declaration directly
        # on parameter_list (not a parameter node), just as receiver lookup.
        params_name = parameters.child_by_field_name('name') if parameters else None
        if (not matches and params_name and any(c.type == 'params' for c in parameters.children) and
                raw[params_name.start_byte:params_name.end_byte].decode(codec).removeprefix('@') == name):
            kind = parameters.child_by_field_name('type')
        elif len(matches) != 1:
            if matches or local:
                return None
            # A declared source member's nominal array type is stronger
            # evidence than a lossy collection receiver encoding. Exclude
            # lexical shadows before reading the declaration prepass.
            from csharp_receiver_binding import local_names, static_scope
            names = local_names(method, raw, codec)
            scoped = anonymous_shadows(receiver, method, raw, codec)
            if names is None or scoped is None or name in names or name in scoped:
                return None
            value = bindings.scalar_member(owner, name, owner, True if static_scope(method, raw, codec) else None)
            if value and value.endswith('[]') and not value[:-2].endswith('[]'):
                return value[:-2]
            return None
        else:
            kind = matches[0].child_by_field_name('type')
    if local and kind and kind.type == 'implicit_type':
        statement, _, variables, variable = local
        scope = anonymous_shadows(receiver, method, raw, codec)
        if (scope is None or name in scope or len(variables) != 1 or bindings.global_var_alias or
                'var' in bindings.simple_type_names or any('var' in scope for scope in aliases.values()) or
                any(c.type not in ('variable_declaration', ';') for c in statement.children)):
            return None
        initializer = next((c for c in variable.named_children if c.type not in ('identifier', 'comment')), None)
        return (external_array_invocation(initializer, method, owner, raw, codec, bindings, aliases)
                if initializer and initializer.type == 'invocation_expression' else
                inline_array_element(initializer, method, owner, raw, codec, bindings, aliases))
    if not kind or kind.type != 'array_type':
        return None
    rank, element = kind.child_by_field_name('rank'), kind.child_by_field_name('type')
    if not rank or not element or raw[rank.start_byte:rank.end_byte].decode(codec) != '[]' or element.type == 'array_type':
        return None
    element_value = bindings.value_type(element, raw, codec, owner, method, aliases)
    if not element_value and element.type == 'predefined_type':
        # Array-only primitive support is intentionally restricted to the
        # explicitly declared vector; no general scalar binding expansion.
        spelling = raw[element.start_byte:element.end_byte].decode(codec)
        if spelling == 'byte':
            element_value = spelling
    if not element_value:
        return None
    scope = anonymous_shadows(receiver, method, raw, codec)
    reference = bindings.receiver(receiver, method, owner, raw, codec, aliases)
    if scope is None or name in scope or not reference or reference[0] != 'type':
        return None
    if reference[1] != bindings.reference(kind, owner, method, raw, codec, aliases):
        return None
    return element_value


def callback_requires_element(node, parameter, element, method, owner, raw, codec, bindings):
    """Prove the lambda's direct method argument excludes Action<object>."""
    if node.type != 'invocation_expression' or element == 'object':
        return False
    function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    if not function or function.type != 'identifier' or not arguments:
        return False
    rows = [c for c in arguments.named_children if c.type != 'comment']
    if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return False
    values = [c for c in rows[0].children if c.type != 'comment']
    if len(values) != 1 or values[0].type != 'identifier' or (
            raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') != parameter):
        return False
    from csharp_receiver_binding import anonymous_shadows, local_names
    spelling = raw[function.start_byte:function.end_byte].decode(codec).removeprefix('@')
    lexical, anonymous = local_names(method, raw, codec), anonymous_shadows(node, method, raw, codec)
    if lexical is None or anonymous is None or spelling in lexical or spelling in anonymous:
        return False
    formal = bindings.exact_callback_parameter(owner, spelling, method, raw, codec)
    return bool(formal == element and bindings.conversion_safe((element,)) and
                not bindings.implicit_conversion('object', formal))


def callback_conversion_excluded(actual, formal, bindings):
    """Prove a conversion impossible; incomplete nominal metadata is not evidence."""
    if bindings.implicit_conversion(actual, formal):
        return False
    if actual == 'object' and (formal in SCALAR_TYPES or formal.startswith('@') and
                               formal not in ('@external::System.Object', '@global::System.Object')):
        # User-defined conversions from object to a derived type are forbidden.
        return True
    if actual in SCALAR_TYPES and formal in SCALAR_TYPES:
        return True
    if not all(v.startswith('@external::') for v in (actual, formal)):
        return False
    for value in (actual, formal):
        name, seen = value[11:], set()
        while name not in seen:
            seen.add(name)
            info = bindings.external_types.get(name)
            if (not info or info[0] != 'class' or name in bindings.types or
                    len(info) <= 14 or info[14] is not False):
                return False
            if name == 'System.Object':
                break
            name = info[1][0] if info[1] else ''
        else:
            return False
    return True


def multi_callback_requires_element(node, parameter, element, method, owner, raw, codec, bindings, aliases):
    """Use exact positional captures to exclude every object callback overload."""
    if node.type != 'invocation_expression' or node.has_error or element == 'object':
        return False
    function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    if not function or function.type != 'identifier' or not arguments:
        return False
    rows = [c for c in arguments.named_children if c.type != 'comment']
    if len(rows) < 2:
        return False
    from csharp_receiver_binding import anonymous_shadows, local_names, static_scope
    spelling = raw[function.start_byte:function.end_byte].decode(codec).removeprefix('@')
    groups = bindings.callback_parameter_groups.get((owner, spelling))
    if not groups or not bindings.callback_group_safe(owner, spelling, method):
        return False
    lexical, anonymous = local_names(method, raw, codec), anonymous_shadows(node, method, raw, codec)
    if lexical is None or anonymous is None or spelling in lexical or spelling in anonymous:
        return False
    actuals, object_actuals = [], []
    for row in rows:
        if row.type != 'argument' or row.child_by_field_name('name'):
            return False
        values = [c for c in row.children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'identifier':
            return False
        operand = values[0]
        name = raw[operand.start_byte:operand.end_byte].decode(codec).removeprefix('@')
        if name == parameter:
            actuals.append(element)
            object_actuals.append('object')
        else:
            root = bindings.receiver(operand, method, owner, raw, codec, aliases)
            reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
            value = (reference[1][1:] if reference and reference[1].startswith('#') else
                     '@' + reference[1] if reference and reference[1].startswith(('external::', 'global::')) else None)
            if not value or '$' in value or '!' in value:
                return False
            actuals.append(value)
            object_actuals.append(value)
    if actuals == object_actuals:
        return False
    signatures = []
    for bounds, row in groups:
        if bounds and not bounds[0] <= len(rows) <= bounds[1]:
            continue
        if not row:
            return False
        formals, static = row
        # The declaration inventory now retains optional signatures. An
        # omitted argument still needs a separate applicability proof.
        if len(formals) != len(actuals) or not bindings.conversion_safe((*actuals, *formals)):
            return False
        signatures.append((formals, static))
    exact = [row for row in signatures if tuple(actuals) == row[0] and
             (row[1] or not static_scope(method, raw, codec))]
    if (len(exact) == 1 and
            all(any(callback_conversion_excluded(a, f, bindings) for a, f in zip(object_actuals, formals))
                for formals, _ in signatures)):
        return actuals
    return False


def no_extension_alternative(name, bindings):
    """A complete CLI and source extension-name scan must exclude fallback."""
    obj = bindings.external_types.get('System.Object')
    return bool(obj and len(obj) > 22 and isinstance(obj[22], (tuple, list, set, frozenset)) and
                bindings.source_extension_inventory_complete and
                name not in obj[22] and name not in bindings.source_extension_names)


def static_callback_requires_element(node, parameter, element, method, owner, raw, codec, bindings, aliases):
    """An unshadowed static type qualifier with a proved one-argument signature."""
    from csharp_receiver_binding import anonymous_shadows, local_names

    if node.type != 'invocation_expression' or node.has_error or element != '@external::System.Type':
        return False
    function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    if not function or function.type != 'member_access_expression' or not args:
        return False
    qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
            raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'CreateInstance'):
        return False
    rows = [c for c in args.named_children if c.type != 'comment']
    values = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' and not rows[0].child_by_field_name('name') else []
    if (len(values) != 1 or values[0].type != 'identifier' or
            raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') != parameter):
        return False
    name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
    lexical, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
    if (lexical is None or scoped is None or name in lexical or name in scoped or
            method.type not in ('method_declaration', 'constructor_declaration') or
            bindings.receiver(qualifier, method, owner, raw, codec, aliases) or
            not bindings.unshadowed_qualifier(owner, name, require_type_name=False)):
        return False
    value = bindings.value_type(qualifier, raw, codec, owner, method, aliases)
    info = bindings.external_types.get('System.Activator')
    proof = info[28] if info and len(info) > 28 and isinstance(info[28], dict) else {}
    competing = proof.get('CreateInstanceOtherFormals', ())
    if (not isinstance(competing, (tuple, list)) or
            any(formal not in ('@external::System.AppDomain', '@external::System.ActivationContext') or
                not callback_conversion_excluded(element, formal, bindings) or
                not callback_conversion_excluded('object', formal, bindings) for formal in competing)):
        return False
    return bool(value == '@external::System.Activator' and 'System.Activator' not in bindings.types and
                'System.Type' not in bindings.types and bindings.external_types.get('System.Type', (None,))[0] == 'class' and
                info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                proof.get('CreateInstance') == element and
                bindings.external_extension_safe((owner, 'external::System.Object'), 'CreateInstance') and
                callback_conversion_excluded('object', element, bindings))


def qualified_callback_requires_element(node, parameter, element, method, owner, raw, codec, bindings, aliases):
    """Prove an exact direct argument on a captured source/external receiver."""
    if node.type != 'invocation_expression' or node.has_error or element == 'object':
        return False
    function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    if not function or function.type != 'member_access_expression' or not arguments:
        return False
    receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if not receiver or receiver.type not in ('identifier', 'member_access_expression') or not name or name.type != 'identifier':
        return False
    if receiver.type == 'identifier' and raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') == parameter:
        return False
    rows = [c for c in arguments.named_children if c.type != 'comment']
    if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return False
    values = [c for c in rows[0].children if c.type != 'comment']
    if (len(values) != 1 or values[0].type != 'identifier' or
            raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') != parameter):
        return False
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    if not no_extension_alternative(spelling, bindings):
        return False
    root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference:
        value = bindings.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
        reference = (owner, value[1:]) if value and value.startswith('@') else None
    if not reference:
        reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases)
    target = bindings.resolve(reference)
    seen = set()
    while target in bindings.classes and target not in seen:
        seen.add(target)
        key = target, spelling
        if key in bindings.callback_parameters:
            row = bindings.callback_parameters[key]
            return bool(row and row == (element, False) and
                        (target == owner or key in bindings.public_callback_parameters) and
                        bindings.callback_group_safe(target, spelling, method) and
                        callback_conversion_excluded('object', element, bindings))
        if (key in bindings.scalar_members or target in bindings.incomplete_type_bases):
            return False
        target = bindings.resolve(bindings.bases.get(target), base=True)
    if not reference or not reference[1].startswith('external::'):
        return False
    current, seen, exact = reference[1][10:], set(), False
    while current not in seen:
        seen.add(current)
        info = bindings.external_types.get(current)
        if not info or info[0] != 'class' or current in bindings.types:
            return False
        if spelling in info[2]:
            group = info[11].get(spelling) if len(info) > 11 and info[11] else None
            # All recorded signatures are ordinary positional scalar/nominal
            # signatures, not params vectors. A longer overload cannot
            # make the object delegate applicable if its first formal
            # likewise excludes object, even if trailing formals are optional.
            if (not group or not group[1] or any(not sig or
                    not callback_conversion_excluded('object', sig[0], bindings) for sig in group[1])):
                return False
            if not exact:
                exact = sum(tuple(sig) == (element,) for sig in group[1]) == 1
                if not exact:
                    return False
        if current == 'System.Object':
            return exact
        current = info[1][0] if info[1] else ''
    return False


def scoped_string_replace_callback(name, values, bindings, namespaces):
    """Exclude Action<object> using exact String.Replace and lexical extension scope."""
    from csharp_assembly_types import valid_extension_namespace
    extensions = bindings.extension_bindings
    string = bindings.external_types.get('System.String')
    obj = bindings.external_types.get('System.Object')
    if (name != 'Replace' or tuple(values) != ('string', 'string') or
            not namespaces or '' not in namespaces or not extensions or extensions.static_import or
            not extensions.global_scope_complete or not bindings.source_extension_inventory_complete or
            any(not valid_extension_namespace(scope) for scope in namespaces) or
            any(imported.split('.')[0] in bindings.global_aliases for imported in extensions.imports) or
            not cli_extension_absent(name, bindings, namespaces) or
            not string or string[0] != 'class' or string[1][:1] != ('System.Object',) or
            'System.String' in bindings.types or not obj or obj[0] != 'class' or
            'System.Object' in bindings.types or len(string) <= 15 or len(obj) <= 15 or
            name in obj[2] or name in obj[15] or name in string[15]):
        return False
    signature = string[11].get(name)
    if not signature or signature[0] != 'string':
        return False
    rows = [tuple(row) for row in signature[1]]
    if (len(rows) != len(set(rows)) or
            {row for row in rows if len(row) == 2} != {('char', 'char'), ('string', 'string')}):
        return False
    # Exact metadata excludes optional/params and unsupported overloads.
    # Visible source extension overloads are safe only when their receiver
    # is itself statically string (object has no implicit conversion).
    sources = extensions.methods.get(name, ())
    if name in bindings.source_extension_names and not sources:
        return False
    return all(valid_extension_namespace(row[0]) and
               (row[0] not in namespaces or row[2] == 'string') for row in sources)


def nominal_callback_argument_requires_element(node, parameter, element, method, owner, raw, codec, bindings, aliases=None, namespaces=None):
    """An exact external element's void method accepts one captured nominal class."""
    if (not element.startswith('@external::') or element[11:] in bindings.types or
            bindings.external_types.get(element[11:], (None,))[0] != 'class'):
        return False
    function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
    receiver = function.child_by_field_name('expression') if member else None
    if (not member or member.type != 'identifier' or not receiver or receiver.type != 'identifier' or
            raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') != parameter or not arguments):
        return False
    spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
    # An unrelated CLR extension name does not make the object callback
    # applicable. Reuse the complete lexical namespace proof, but retain
    # the original globally absent source extension requirement. Unknown
    # imports, visible collisions and incomplete inventory still abstain.
    if (not (no_extension_alternative(spelling, bindings) or
             namespaces and bindings.source_extension_inventory_complete and
             spelling not in bindings.source_extension_names and
             cli_extension_absent(spelling, bindings, namespaces)) or
            not bindings.external_extension_safe((owner,'external::System.Object'), spelling)):
        return False
    rows = [c for c in arguments.named_children if c.type != 'comment']
    values = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' and not rows[0].child_by_field_name('name') else []
    if len(values) != 1 or values[0].type != 'identifier' or raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') == parameter:
        return False
    from csharp_receiver_binding import local_names
    selector = node.parent
    while selector and selector != method and selector.type != 'lambda_expression':
        selector = selector.parent
    body = selector.child_by_field_name('body') if selector and selector != method else None
    locals_ = local_names(body, raw, codec) if body else None
    if locals_ is None or parameter in locals_:
        return False
    root = bindings.receiver(values[0], method, owner, raw, codec, aliases or {})
    reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
    if not reference:
        return False
    if not reference[1].startswith(('global::','external::')):
        target = bindings.resolve(reference)
        if target not in bindings.classes or bindings.type_parameters.get(target):
            return False
        reference = owner, 'global::' + target.replace('+','.')
    if not bindings.exact_closed_nominal_slot(owner, reference[1]):
        return False
    actual = '@' + reference[1]
    if any(c in actual for c in ('<','!',chr(96))):
        return False
    if reference[1].startswith('global::'):
        # A private nested captured source type is accessible in this
        # lexical owner, not from the empty-owner conversion lookup.
        source, visited = bindings.resolve(reference), set()
        while source in bindings.classes and source not in visited:
            visited.add(source)
            if source in bindings.incomplete_type_bases or bindings.type_parameters.get(source):
                return False
            base = bindings.bases.get(source)
            if not base:
                return False
            if base[1].startswith('external::'):
                actual = '@' + base[1]
                break
            source = bindings.resolve(base, base=True)
        else:
            return False
    if (not actual.startswith('@external::') or
            bindings.external_types.get(actual[11:], (None,))[0] != 'class' or actual[11:] in bindings.types):
        return False
    name, seen, found = element[11:], set(), False
    while name and name not in seen:
        seen.add(name)
        info = bindings.external_types.get(name)
        if not info or name in bindings.types or info[0] != 'class':
            return False
        if spelling in info[2]:
            group = info[11].get(spelling) if len(info)>11 and isinstance(info[11],dict) else None
            if (found or not group or group[0] != 'void' or len(group[1]) != 1 or len(group[1][0]) != 1):
                return False
            formal = group[1][0][0]
            if (not isinstance(formal,str) or not formal.startswith('@external::') or formal[11:] in bindings.types or
                    bindings.external_types.get(formal[11:], (None,))[0] != 'class' or
                    not bindings.implicit_conversion(actual, formal)):
                return False
            found = True
        if name == 'System.Object':
            return found and not info[1]
        name = info[1][0] if info[1] else None
    return False


def element_method_requires_element(node, parameter, element, method, owner, raw, codec, bindings, namespaces=None):
    """A proved instance method on the element excludes the object alternative."""
    if node.type != 'invocation_expression' or node.has_error or element == 'object':
        return False
    function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    if not function or function.type != 'member_access_expression' or not arguments:
        return False
    receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if (not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier' or
            raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') != parameter):
        return False
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    from csharp_scalar_binding import positional_literal_arguments
    values = positional_literal_arguments(node, raw, codec)
    if values is None:
        return nominal_callback_argument_requires_element(node, parameter, element, method, owner, raw, codec, bindings, namespaces=namespaces)
    if any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())):
        return False
    if not no_extension_alternative(spelling, bindings) and not (
            element == 'string' and scoped_string_replace_callback(spelling, values, bindings, namespaces)):
        return False
    if not bindings.external_extension_safe((owner, 'external::System.Object'), spelling, len(values)):
        return False
    if not values and element.startswith('@global::'):
        return bindings.source_inherited_public_zero(owner, element, spelling)
    primitive = {'byte': 'System.Byte', 'string': 'System.String'}.get(element)
    current = primitive or (element[11:] if element.startswith('@external::') else None)
    if not current:
        return False
    if values:
        if element == 'string' and tuple(values) in STRING_RESULT_ARGUMENTS.get(spelling, ()):
            return bindings.external_types.get(current, (None,))[0] == 'class' and current not in bindings.types
        return bool(bindings.external_scalar_method_result((owner, 'external::' + current), spelling, values))
    seen = set()
    while current and current not in seen:
        seen.add(current)
        info = bindings.external_types.get(current)
        if not info or info[0] not in ('class', 'struct') or current in bindings.types:
            return False
        if spelling in info[2]:
            return len(info) > 12 and spelling in info[12]
        current = info[1][0] if info[1] else None
    return False


def source_copy_callback_shape(invocation, element, method, owner, raw, codec, bindings, aliases):
    """An exact same-source-type copy constructor rejects Action<object>."""
    target = bindings.resolve((owner, element[1:])) if element.startswith('@global::') else None
    if (target not in bindings.classes or '+' in target or bindings.type_parameters.get(target) or
            bindings.source_copy_constructors.get(target) != [True]):
        return None
    args = invocation.child_by_field_name('arguments')
    argument = next((c for c in args.named_children if c.type == 'argument'), None) if args else None
    expression = next((c for c in argument.named_children if c.type == 'lambda_expression'), None) if argument else None
    parameter = expression.child_by_field_name('parameters') if expression else None
    body = expression.child_by_field_name('body') if expression else None
    if not parameter or parameter.type != 'implicit_parameter' or not body:
        return None
    parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
    from csharp_receiver_binding import anonymous_shadows, local_names
    lexical, scoped, inner = (local_names(method, raw, codec),
                              anonymous_shadows(invocation, method, raw, codec),
                              local_names(body, raw, codec))
    if lexical is None or scoped is None or inner is None or parameter_name in lexical | scoped | inner:
        return None
    pending, proved, copy_arguments = [body], False, {}
    while pending:
        node = pending.pop()
        if node.type == 'object_creation_expression' and not node.has_error:
            kind, arguments = node.child_by_field_name('type'), node.child_by_field_name('arguments')
            rows = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
            if (kind and len(rows) == 1 and rows[0].type == 'argument' and
                    not rows[0].child_by_field_name('name')):
                parts = [c for c in rows[0].children if c.type != 'comment']
                if (len(parts) == 1 and parts[0].type == 'identifier' and
                        raw[parts[0].start_byte:parts[0].end_byte].decode(codec).removeprefix('@') == parameter_name and
                        bindings.resolve(bindings.reference(kind, owner, method, raw, codec, aliases)) == target):
                    if not bindings.implicit_conversion('object', element):
                        proved = True
                        # A direct syntactically complete one-argument call
                        # receives a statically typed new source object.
                        arg = node.parent
                        arguments = arg.parent if arg and arg.type == 'argument' else None
                        call = arguments.parent if arguments and arguments.type == 'argument_list' else None
                        if (call and call.type == 'invocation_expression' and
                                call.child_by_field_name('arguments') == arguments and
                                [c for c in arguments.named_children if c.type != 'comment'] == [arg] and
                                not arg.child_by_field_name('name') and
                                [c for c in arg.children if c.type != 'comment'] == [node]):
                            copy_arguments[call.id] = (element,)
        pending.extend(node.named_children)
    return copy_arguments if proved else None


def constructor_requires_element(node, parameter, element, method, owner, raw, codec, bindings, aliases):
    """Prove a direct constructor argument excludes the object callback."""
    if node.type != 'object_creation_expression' or element == 'object' or node.has_error:
        return False
    kind, arguments = node.child_by_field_name('type'), node.child_by_field_name('arguments')
    rows = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
    if not kind or len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return False
    values = [c for c in rows[0].children if c.type != 'comment']
    if len(values) != 1 or values[0].type != 'identifier' or (
            raw[values[0].start_byte:values[0].end_byte].decode(codec).removeprefix('@') != parameter):
        return False
    reference = bindings.reference(kind, owner, method, raw, codec, aliases)
    if not reference or not reference[1].startswith('external::'):
        return False
    typename = reference[1][10:]
    info = bindings.external_types.get(typename)
    if not info or typename in bindings.types or info[0] != 'class' or len(info) <= 16:
        return False
    formal = info[16]
    return bool(formal == element and bindings.conversion_safe((element,)) and
                not bindings.implicit_conversion('object', formal))


def byte_append_format_argument(node, parameter, method, owner, raw, codec, bindings, aliases):
    """A CLR byte/object argument binds the exact normal StringBuilder.AppendFormat overload."""
    arg = node.parent
    arguments = arg.parent if arg and arg.type == 'argument' else None
    call = arguments.parent if arguments and arguments.type == 'argument_list' else None
    if not call or call.type != 'invocation_expression' or call.has_error:
        return False
    function = call.child_by_field_name('function')
    if not function or function.type != 'member_access_expression' or call.child_by_field_name('arguments') != arguments:
        return False
    receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if (not receiver or receiver.type != 'identifier' or
            raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') == parameter or
            not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'AppendFormat'):
        return False
    rows = [c for c in arguments.named_children if c.type != 'comment']
    if len(rows) != 2 or rows[1] != arg or any(
            row.type != 'argument' or row.child_by_field_name('name') for row in rows):
        return False
    first, second = ([c for c in row.children if c.type != 'comment'] for row in rows)
    if (second != [node] or len(first) != 1 or first[0].type not in
            ('string_literal', 'verbatim_string_literal', 'raw_string_literal') or
            raw[first[0].start_byte:first[0].end_byte].decode(codec).lower().endswith('u8')):
        return False
    reference = bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases)
    builder = 'System.Text.StringBuilder'
    if not reference or reference[1] != 'external::' + builder or builder in bindings.types:
        return False
    info = bindings.external_types.get(builder)
    byte = bindings.external_types.get('System.Byte')
    string = bindings.external_types.get('System.String')
    provider = bindings.external_types.get('System.IFormatProvider')
    value_type = bindings.external_types.get('System.ValueType')
    obj = bindings.external_types.get('System.Object')
    return bool(info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                len(info) > 36 and info[36].get('AppendFormat') == 'string_object' and
                byte and byte[0] == 'struct' and byte[1][:1] == ('System.ValueType',) and
                len(byte) > 14 and byte[14] is False and 'System.Byte' not in bindings.types and
                string and string[0] == 'class' and string[1][:1] == ('System.Object',) and
                len(string) > 14 and string[14] is False and 'System.String' not in bindings.types and
                provider and provider[0] == 'interface' and 'System.IFormatProvider' not in bindings.types and
                value_type and value_type[0] == 'class' and value_type[1][:1] == ('System.Object',) and
                len(value_type) > 14 and value_type[14] is False and 'System.ValueType' not in bindings.types and
                obj and obj[0] == 'class' and len(obj) > 14 and obj[14] is False and 'System.Object' not in bindings.types and
                bindings.external_extension_safe((owner, 'external::System.Object'), 'AppendFormat'))


def same_object_extension_callback_use(node, element, raw, codec, bindings, namespaces):
    """Both contextual receiver views select exactly the same object extension."""
    if (node.type != 'identifier' or not element or not element.startswith('@external::') or
            any(c in element for c in ('<', '!', '~', '?', '[', chr(96))) or
            element[11:] in bindings.types or
            bindings.external_types.get(element[11:], (None,))[0] != 'class'):
        return False
    function = node.parent
    call = function.parent if function and function.type == 'member_access_expression' else None
    if (not call or call.type != 'invocation_expression' or call.has_error or
            call.child_by_field_name('function') != function or
            function.child_by_field_name('expression') != node):
        return False
    name, args = function.child_by_field_name('name'), call.child_by_field_name('arguments')
    if not name or name.type != 'identifier' or not args or any(c.type != 'comment' for c in args.named_children):
        return False
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    ext = bindings.extension_bindings
    if (not ext or not namespaces or '' not in namespaces or ext.static_import or
            not ext.global_scope_complete or not bindings.source_extension_inventory_complete or
            not cli_extension_absent(spelling, bindings, namespaces) or
            not bindings.external_extension_safe(('', 'external::System.Object'), spelling)):
        return False
    # Do not erase an overload that is specific to the actual element.
    # Require one fully declared positional non-generic object extension.
    rows = [row for row in ext.methods.get(spelling, ()) if row[0] in namespaces]
    if len(rows) != 1:
        return False
    row = rows[0]
    signature = row[10]
    if (row[2] != 'object' or not signature or list(signature) != ['object'] or signature.generic_arity or
            signature.params or any(signature.modes) or any(signature.optional) or
            ext.scalar_returns.get(row[1]) not in PRIMITIVES):
        return False
    actual = ext.resolve_external_class(spelling, element, 0, namespaces, [], bindings)
    common = ext.resolve(spelling, 'object', 0, namespaces, [], bindings=bindings, require_applicable=True)
    return actual == common == row[1]


def array_action_object_key_or_unused(invocation, method, owner, raw, codec, bindings, aliases, namespaces=None,
                                      element_value=None):
    """Prove each parameter use accepts both the element and object delegates."""
    function = invocation.child_by_field_name('function')
    name = function.child_by_field_name('name') if function else None
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') if name else ''
    if (not spelling or not cli_extension_absent(spelling, bindings, namespaces) or
            not bindings.source_extension_inventory_complete):
        return False
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    expression = next((c for c in rows[0].named_children if c.type == 'lambda_expression'), None) if len(rows) == 1 else None
    parameter = expression.child_by_field_name('parameters') if expression else None
    body = expression.child_by_field_name('body') if expression else None
    if not parameter or parameter.type != 'implicit_parameter' or not body:
        return False
    parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
    lexical_parameter_safe = False
    if element_value in ('string', 'byte') or element_value and element_value.startswith('@external::'):
        from csharp_receiver_binding import anonymous_shadows, local_names
        lexical, scoped, inner = (local_names(method, raw, codec),
                                  anonymous_shadows(invocation, method, raw, codec),
                                  local_names(body, raw, codec))
        lexical_parameter_safe = (lexical is not None and scoped is not None and inner is not None and
                       parameter_name not in lexical | scoped | inner)
    extension_context = (bindings.extension_bindings, namespaces) if bindings.extension_bindings and namespaces else None
    pending = [body]
    while pending:
        node = pending.pop()
        if node.type == 'identifier' and raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@') == parameter_name:
            if (lexical_parameter_safe and element_value == 'byte' and
                    byte_append_format_argument(node, parameter_name, method, owner, raw, codec, bindings, aliases)):
                continue
            if lexical_parameter_safe and same_object_extension_callback_use(
                    node, element_value, raw, codec, bindings, namespaces):
                continue
            # The built-in string+string and string+object operations both
            # produce a string. Prove the independent operand's static
            # string type; syntactic '+' alone is not evidence.
            binary = node.parent
            if lexical_parameter_safe and element_value == 'string' and binary and binary.type == 'binary_expression':
                operator = binary.child_by_field_name('operator')
                left, right = binary.child_by_field_name('left'), binary.child_by_field_name('right')
                other = right if left == node else left if right == node else None
                if operator and operator.type == '+' and other and not other.has_error:
                    operands, independent = [other], True
                    while operands:
                        operand = operands.pop()
                        if (operand.type in ('lambda_expression', 'anonymous_method_expression', 'query_expression',
                                             'interpolated_string_expression') or
                                operand.type == 'identifier' and
                                raw[operand.start_byte:operand.end_byte].decode(codec).removeprefix('@') == parameter_name):
                            independent = False
                            break
                        if operand.type == 'invocation_expression' and extension_context:
                            called = operand.child_by_field_name('function')
                            member = called.child_by_field_name('name') if called and called.type == 'member_access_expression' else None
                            if member and member.type == 'identifier':
                                called_name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                                if called_name in extension_context[0].methods and not cli_extension_absent(
                                        called_name, bindings, namespaces):
                                    independent = False
                                    break
                        operands.extend(operand.named_children)
                    if independent:
                        kind = primitive_receiver(other, method, owner, raw, codec, bindings, aliases, extension_context)
                        if type(kind) is str and kind == 'string':
                            continue
            arg = node.parent
            subscript = arg.parent if arg and arg.type == 'argument' else None
            access = subscript.parent if subscript and subscript.type == 'bracketed_argument_list' else None
            if (not access or access.type != 'element_access_expression' or
                    access.child_by_field_name('subscript') != subscript or arg.child_by_field_name('name') or
                    [c for c in arg.children if c.type != 'comment'] != [node] or
                    [c for c in subscript.named_children if c.type != 'comment'] != [arg]):
                return False
            captured = access.child_by_field_name('expression')
            if not captured or captured.type != 'identifier':
                return False
            root = bindings.receiver(captured, method, owner, raw, codec, aliases)
            reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if not reference or not reference[1].startswith('external::'):
                return False
            current, seen, exact = [reference[1][10:]], set(), False
            while current:
                typename = current.pop()
                if typename in seen:
                    continue
                seen.add(typename)
                info = bindings.external_types.get(typename)
                if not info or info[0] != 'interface' or typename in bindings.types:
                    return False
                if info[3] != '':
                    if (exact or info[3] != 'object' or len(info) <= 6 or
                            [tuple(s) for s in info[6]] != [('object',)]):
                        return False
                    exact = True
                current.extend(info[1])
            if not exact:
                return False
        pending.extend(node.named_children)
    return True


def declared_array_call(invocation, receiver, method, owner, raw, codec, bindings, aliases, namespaces=None):
    element_value = declared_array_element(receiver, method, owner, raw, codec, bindings, aliases)
    if not element_value:
        return None
    shape = lambda_action_shape(invocation, element_value, method, owner, raw, codec, bindings, aliases, namespaces)
    if shape and shape[0] == 1 and not shape[2] and array_action_object_key_or_unused(
            invocation, method, owner, raw, codec, bindings, aliases, namespaces, element_value):
        return 1, element_value, True  # Both callbacks valid; array receiver has identity conversion.
    return shape


def lambda_action_shape(invocation, element_value, method, owner, raw, codec, bindings, aliases, namespaces=None):
    """Check a positional implicit Action body and its object-delegate proof."""
    function = invocation.child_by_field_name('function')
    if function.child_by_field_name('name').type != 'identifier':
        return None
    arguments = invocation.child_by_field_name('arguments')
    rows = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
    if not rows:
        return 0, element_value, False
    if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
        return None
    expressions = [c for c in rows[0].named_children if c.type != 'comment']
    if len(expressions) != 1 or expressions[0].type != 'lambda_expression':
        return None
    expression = expressions[0]
    parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
    if not parameter or parameter.type != 'implicit_parameter' or not body:
        return None
    if body.type not in ('block', 'invocation_expression', 'assignment_expression', 'object_creation_expression',
                         'prefix_unary_expression', 'postfix_unary_expression'):
        return None
    if body.type in ('prefix_unary_expression', 'postfix_unary_expression') and not any(
            c.type in ('++', '--') for c in body.children):
        return None
    if any(c.type == 'async' for c in expression.children):
        return None
    parameter_name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
    non_generic_safe = element_value == 'object'
    pending = [body]
    while pending:
        node = pending.pop()
        if node.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression'):
            return None  # Nested scopes require their own contextual analysis.
        if (array_lambda_indexer(node, parameter_name, element_value, method, owner, raw, codec, bindings, aliases) or
                array_lambda_key_requires_element(node, parameter_name, element_value, method, owner, raw, codec, bindings, aliases) or
                array_lambda_member(node, parameter_name, element_value, owner, raw, codec, bindings) or
                array_lambda_string_setter(node, parameter_name, element_value, method, owner, raw, codec, bindings, aliases) or
                callback_requires_element(node, parameter_name, element_value, method, owner, raw, codec, bindings) or
                multi_callback_requires_element(node, parameter_name, element_value, method, owner, raw, codec, bindings, aliases) or
                qualified_callback_requires_element(node, parameter_name, element_value, method, owner, raw, codec, bindings, aliases) or
                static_callback_requires_element(node, parameter_name, element_value, method, owner, raw, codec, bindings, aliases) or
                element_method_requires_element(node, parameter_name, element_value, method, owner, raw, codec, bindings, namespaces) or
                constructor_requires_element(node, parameter_name, element_value, method, owner, raw, codec, bindings, aliases)):
            # An exact indexer/getter on the element rules out Action<object>.
            non_generic_safe = True
        if (node.type == 'return_statement' and node.named_children) or node.type == 'yield_statement':
            return None
        pending.extend(node.named_children)
    return 1, element_value, non_generic_safe


def array_lambda_receiver(receiver, method, owner, raw, codec, bindings, aliases, cache, namespaces=None):
    """Defer receiver inference until the enclosing array extension has bound."""
    if receiver.type not in ('identifier', 'element_access_expression', 'member_access_expression'):
        return None
    expression = receiver.parent
    while expression and expression != method and expression.type not in (
            'lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression'):
        expression = expression.parent
    if not expression or expression.type != 'lambda_expression':
        return None
    if expression.id not in cache:
        argument = expression.parent
        arguments = argument.parent if argument and argument.type == 'argument' else None
        invocation = arguments.parent if arguments and arguments.type == 'argument_list' else None
        function = invocation.child_by_field_name('function') if invocation and invocation.type == 'invocation_expression' else None
        outer = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        shape = declared_array_call(invocation, outer, method, owner, raw, codec, bindings, aliases, namespaces) if outer else None
        cache[expression.id] = None
        if shape and shape[0] == 1:
            name = function.child_by_field_name('name')
            parameter = expression.child_by_field_name('parameters')
            cache[expression.id] = (raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'),
                                    shape, raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@'))
    context = cache[expression.id]
    if not context:
        return None
    name, (count, element, non_generic_safe), parameter = context
    primitive = (element if receiver.type == 'identifier' and
                 raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') == parameter else
                 array_lambda_member(receiver, parameter, element, owner, raw, codec, bindings)
                 if receiver.type == 'member_access_expression' else
                 array_lambda_indexer(receiver, parameter, element, method, owner, raw, codec, bindings, aliases))
    if (primitive not in PRIMITIVES and receiver.type == 'identifier' and non_generic_safe and
            raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') == parameter and
            same_object_extension_callback_use(receiver, element, raw, codec, bindings, namespaces)):
        primitive = 'object'  # The same source target in both receiver views.
    return (name, count, non_generic_safe, primitive) if primitive in PRIMITIVES else None


def scoped_external_indexed_object_arguments(invocation, method, owner, raw, codec, bindings, aliases):
    """An exact external class indexer then object-valued getter in a foreach body."""
    if invocation.has_error:
        return None
    current, scoped = invocation.parent, False
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'using_statement', 'catch_clause'):
            return None
        if current.type == 'foreach_statement':
            body = current.child_by_field_name('body')
            scoped |= bool(body and body.start_byte <= invocation.start_byte < body.end_byte)
        current = current.parent
    if current != method or not scoped:
        return None

    def value(node):
        if node.type != 'member_access_expression' or node.has_error:
            return None
        indexed = node.child_by_field_name('expression')
        shape = indexer_key_expression(indexed) if indexed else None
        if not shape or shape[0].type != 'member_access_expression' or shape[1].type not in (
                'string_literal', 'verbatim_string_literal', 'raw_string_literal') or raw[
                    shape[1].start_byte:shape[1].end_byte].decode(codec).lower().endswith('u8'):
            return None
        root = shape[0].child_by_field_name('expression')
        if not root or root.type != 'identifier':
            return None
        # Both the collection indexer and the external instance getter
        # must be proved from exact CLI metadata, not property spelling.
        nominal = bindings.external_expression_reference(indexed, method, owner, raw, codec, aliases or {})
        if (not nominal or not nominal[1].startswith('external::') or nominal[1][10:] in bindings.types or
                bindings.external_types.get(nominal[1][10:], (None,))[0] != 'class'):
            return None
        result = bindings.external_expression_reference(node, method, owner, raw, codec, aliases or {})
        return 'object' if result and result[1] == '#object' else None

    values = positional_primitive_arguments(invocation, value)
    return values if values == ['object'] else None


def scoped_datetime_extension_argument(invocation, method, owner, raw, codec, bindings, aliases):
    """Exact ordinary DateTime result argument, preserving its nominal identity."""
    if invocation.has_error:
        return None
    def value(node):
        if node.type not in ('identifier', 'member_access_expression', 'invocation_expression'):
            return None
        reference = bindings.external_expression_reference(node, method, owner, raw, codec, aliases)
        if not reference or reference[1] != 'external::System.DateTime':
            return None
        info = bindings.external_types.get('System.DateTime', ())
        base = bindings.external_types.get('System.ValueType', ())
        if (not info or info[0] != 'struct' or info[1][:1] != ('System.ValueType',) or
                not base or base[0] != 'class' or base[1][:1] != ('System.Object',) or
                any(name in bindings.types for name in ('System.DateTime', 'System.ValueType', 'System.Object'))):
            return None
        return '@' + reference[1]
    values = positional_primitive_arguments(invocation, value)
    return values if values == ['@external::System.DateTime'] else None

def scoped_string_vector_arguments(invocation, method, owner, raw, codec, bindings, aliases):
    """One exact string vector argument in a lexical scope, without interface erasure."""
    if invocation.has_error or not bindings.string_vector_sequence_conversion():
        return None
    def value(operand):
        if operand.type not in ('identifier', 'member_access_expression'):
            return None
        nominal = bindings.linq_source_member_value(operand, method, owner, raw, codec, aliases or {})
        if nominal in ('string[]', '@external::System.String[]'):
            return 'string[]'
        if operand.type == 'identifier' and declared_array_element(
                operand, method, owner, raw, codec, bindings, aliases or {}) in ('string', '@external::System.String'):
            return 'string[]'
        return None
    values = positional_primitive_arguments(invocation, value)
    return values if values == ['string[]'] else None


def contextual_scalar_arguments(invocation, method, owner, raw, codec, bindings, aliases):
    """Only positional literals, primitive casts, proven captures and string concatenation."""
    from csharp_scalar_binding import numeric_literal_type

    def value(node):
        if node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            return value(children[0]) if len(children) == 1 else None
        if node.type == 'cast_expression':
            return primitive_type(node.child_by_field_name('type'), raw, codec)
        if node.type == 'binary_expression':
            operator = node.child_by_field_name('operator')
            left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
            if operator and operator.type == '+' and left and right:
                if value(left) == value(right) == 'string':
                    return 'string'
            return None
        if node.type in ('identifier', 'member_access_expression'):
            return captured_index_type(node, method, owner, raw, codec, bindings, aliases)
        if node.type == 'null_literal':
            return 'null'
        spelling = raw[node.start_byte:node.end_byte].decode(codec)
        if node.type in ('integer_literal', 'real_literal'):
            return numeric_literal_type(node.type, spelling)
        kind = {'string_literal': 'string', 'verbatim_string_literal': 'string', 'raw_string_literal': 'string',
                'boolean_literal': 'bool', 'character_literal': 'char'}.get(node.type)
        return None if kind == 'string' and spelling.lower().endswith('u8') else kind

    arguments = invocation.child_by_field_name('arguments')
    if not arguments:
        return None
    result = []
    for argument in arguments.named_children:
        if argument.type == 'comment':
            continue
        if argument.type != 'argument' or argument.child_by_field_name('name'):
            return None
        children = [c for c in argument.children if c.type != 'comment']
        if len(children) != 1 or not children[0].is_named:
            return None
        kind = value(children[0])
        if kind is None:
            return None
        result.append(kind)
    return result


def exact_external_class_extension_argument(invocation, raw, codec, bindings, extensions,
                                            namespaces, reference, formal):
    """A visible, exact nominal-class extension with one known argument slot."""
    if (not reference or not reference[1].startswith('external::') or
            reference[1][10:] in bindings.types or
            bindings.external_types.get(reference[1][10:], (None,))[0] != 'class'):
        return False
    function = invocation.child_by_field_name('function')
    member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
    if not member or member.type != 'identifier' or invocation.has_error:
        return False
    name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
    actual = '@' + reference[1]
    return any(row[0] in namespaces and row[7] == actual and row[10] and
               list(row[10]) == [actual, formal] and not row[10].generic_arity and
               not row[10].params and not any(row[10].modes) for row in extensions.methods.get(name, ()))


def external_class_scoped_identity_arguments(invocation, method, owner, raw, codec, bindings, aliases,
                                             extensions, namespaces, reference):
    """Exact ordinary string and nominal class arguments in a foreach body."""
    if (not reference or not reference[1].startswith('external::') or reference[1][10:] in bindings.types or
            bindings.external_types.get(reference[1][10:], (None,))[0] != 'class' or invocation.has_error):
        return None
    scope, scoped, scoped_for = invocation.parent, False, False
    while scope and scope != method:
        if scope.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                          'query_expression', 'catch_clause', 'using_statement'):
            return None
        if scope.type == 'foreach_statement':
            body = scope.child_by_field_name('body')
            scoped |= bool(body and body.start_byte <= invocation.start_byte < body.end_byte)
        if scope.type == 'for_statement':
            body = scope.child_by_field_name('body')
            scoped_for |= bool(body and body.start_byte <= invocation.start_byte < body.end_byte)
        scope = scope.parent
    if scope != method or not (scoped or scoped_for):
        return None
    function = invocation.child_by_field_name('function')
    member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
    if not member or member.type != 'identifier':
        return None
    spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
    actual = '@' + reference[1]
    arguments = invocation.child_by_field_name('arguments')
    rows = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
    operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 else []
    if (len(rows) == 1 and rows[0].type == 'argument' and not rows[0].child_by_field_name('name') and
            len(operands) == 1 and operands[0].type == 'interpolated_string_expression' and
            not operands[0].has_error):
        # The holes do not change a string-targeted interpolation's static
        # type. Require the entire visible extension group to be the exact
        # ordinary string signature, excluding every handler competitor.
        from csharp_scalar_binding import InterpolatedStringValue
        visible = [row for row in extensions.methods.get(spelling, ()) if row[0] in namespaces]
        signature = visible[0][10] if len(visible) == 1 else None
        if (signature and list(signature) == [actual, 'string'] and not signature.generic_arity and
                not signature.params and not signature.constraints and not any(signature.modes) and
                not any(signature.optional) and extensions.global_scope_complete and
                bindings.source_extension_inventory_complete and not extensions.static_import and
                not any(imported.split('.')[0] in bindings.global_aliases for imported in extensions.imports) and
                extensions.cli_extension_absent(spelling, bindings, namespaces) and
                bindings.external_extension_safe(reference, spelling, 1)):
            return [InterpolatedStringValue('string')]
        return None
    if not scoped:
        return None
    # Only a complete, visible, exact nominal source extension group can
    # request this extra lexical argument proof.
    candidates = [row[10] for row in extensions.methods.get(spelling, ()) if row[0] in namespaces and
                  row[7] == actual and row[10] and not row[10].params and not any(row[10].modes) and
                  not row[10].generic_arity and all(formal == 'string' or
                    formal.startswith('@external::') and formal[11:] not in bindings.types and
                    bindings.external_types.get(formal[11:], (None,))[0] == 'class'
                    for formal in row[10][1:])]
    if not candidates:
        return None

    def value(node):
        if node.has_error:
            return None
        if node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            return value(children[0]) if len(children) == 1 else None
        if node.type == 'binary_expression':
            operator = node.child_by_field_name('operator')
            left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
            return 'string' if operator and operator.type == '+' and left and right and value(left) == value(right) == 'string' else None
        if node.type == 'invocation_expression':
            fn, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
            obj = fn.child_by_field_name('expression') if fn and fn.type == 'member_access_expression' else None
            name = fn.child_by_field_name('name') if obj else None
            if (not obj or obj.type != 'element_access_expression' or not name or name.type != 'identifier' or
                    raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') != 'ToString' or not args or
                    any(c.type != 'comment' for c in args.named_children)):
                return None
            # Existing exact indexer and primitive zero-arg ToString proof,
            # not a guessed method name or generic value result.
            return 'string' if primitive_receiver(node, method, owner, raw, codec, bindings, aliases) == 'string' else None
        if node.type in ('identifier', 'member_access_expression'):
            if primitive_receiver(node, method, owner, raw, codec, bindings, aliases) == 'string':
                return 'string'
            nominal = bindings.external_expression_reference(node, method, owner, raw, codec, aliases)
            if (nominal and nominal[1].startswith('external::') and nominal[1][10:] not in bindings.types and
                    bindings.external_types.get(nominal[1][10:], (None,))[0] == 'class'):
                return '@' + nominal[1]
            return None
        if node.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal'):
            return 'string' if not raw[node.start_byte:node.end_byte].decode(codec).lower().endswith('u8') else None
        return None

    values = positional_primitive_arguments(invocation, value)
    return values if values and any(list(sig) == [actual, *values] for sig in candidates) else None


def external_class_for_offset_arguments(invocation, method, owner, raw, codec, bindings, aliases,
                                        extensions, namespaces, reference):
    """One int loop-index offset on a proved external nominal extension receiver."""
    from csharp_scalar_binding import numeric_literal_type

    if not exact_external_class_extension_argument(invocation, raw, codec, bindings, extensions,
                                                   namespaces, reference, 'int'):
        return None

    def value(node):
        if node.type != 'binary_expression':
            return None
        operator = node.child_by_field_name('operator')
        left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
        if not operator or operator.type != '+' or not left or not right:
            return None
        if left.type == 'integer_literal' and right.type == 'identifier':
            left, right = right, left
        if (left.type != 'identifier' or right.type != 'integer_literal' or
                numeric_literal_type(right.type, raw[right.start_byte:right.end_byte].decode(codec)) != 'int'):
            return None
        spelling = raw[left.start_byte:left.end_byte].decode(codec).removeprefix('@')
        current = left.parent
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression',
                                'local_function_statement', 'query_expression'):
                return None
            if current.type == 'for_statement':
                initializer = current.child_by_field_name('initializer')
                body = current.child_by_field_name('body')
                kind = initializer.child_by_field_name('type') if initializer and initializer.type == 'variable_declaration' else None
                if (not body or not body.start_byte <= left.start_byte < body.end_byte or
                        not kind or kind.type != 'predefined_type' or
                        raw[kind.start_byte:kind.end_byte].decode(codec) != 'int' or
                        not any(c.type == 'variable_declarator' and
                                (declared := c.child_by_field_name('name')) and
                                raw[declared.start_byte:declared.end_byte].decode(codec).removeprefix('@') == spelling
                                for c in initializer.named_children)):
                    return None
                # Receiver lookup validates the lexical declaration and
                # rejects a shadowed or different typed local.
                root = bindings.receiver(left, method, owner, raw, codec, aliases)
                return 'int' if root == ('type', (owner, '#int')) else None
            current = current.parent
        return None

    values = positional_primitive_arguments(invocation, value)
    return values if values == ['int'] else None


def external_class_datarow_object_arguments(invocation, method, owner, raw, codec, bindings, aliases,
                                             extensions, namespaces, reference):
    """One exact DataRow indexer object argument in a lexical for body."""
    if not exact_external_class_extension_argument(invocation, raw, codec, bindings, extensions,
                                                   namespaces, reference, 'object'):
        return None
    current, scoped = invocation.parent, False
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression',
                            'local_function_statement', 'query_expression'):
            return None
        if current.type == 'for_statement':
            body = current.child_by_field_name('body')
            scoped |= bool(body and body.start_byte <= invocation.start_byte < body.end_byte)
        current = current.parent
    if current != method or not scoped:
        return None

    def exact_key(key, allowed):
        from csharp_scalar_binding import numeric_literal_type
        if key.type == 'integer_literal':
            return 'int' in allowed and numeric_literal_type(key.type, raw[key.start_byte:key.end_byte].decode(codec)) == 'int'
        if key.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal'):
            return 'string' in allowed and not raw[key.start_byte:key.end_byte].decode(codec).lower().endswith('u8')
        if key.type == 'identifier':
            # A fallback scalar argument parser may ignore an ambiguous
            # loop/header local. Require the lexical receiver's exact key
            # declaration independently before the metadata indexer proof.
            root = bindings.receiver(key, method, owner, raw, codec, aliases)
            return bool(root and root[0] == 'type' and root[1][1] in {'#' + item for item in allowed})
        return False

    def value(node):
        shape = indexer_key_expression(node)
        if not shape or node.has_error:
            return None
        row, key = shape
        if row.type not in ('identifier', 'element_access_expression') or row.has_error or not exact_key(key, ('int', 'string')):
            return None
        if row.type == 'element_access_expression':
            inner = indexer_key_expression(row)
            if not inner or not exact_key(inner[1], ('int',)):
                return None
        nominal = bindings.external_expression_reference(row, method, owner, raw, codec, aliases)
        typename = 'System.Data.DataRow'
        if (not nominal or nominal[1] != 'external::' + typename or typename in bindings.types or
                bindings.external_types.get(typename, (None,))[0] != 'class'):
            return None
        # Both indexers (when the row comes from Rows[i]), the actual
        # index key, and the exact object getter result use CLI evidence.
        result = bindings.external_expression_reference(node, method, owner, raw, codec, aliases)
        return 'object' if result and result[1] == '#object' else None

    values = positional_primitive_arguments(invocation, value)
    return values if values == ['object'] else None


def primitive_type(node, raw, codec):
    if not node:
        return None
    if node.type == 'nullable_type':
        underlying = node.child_by_field_name('type')
        if underlying and underlying.type == 'predefined_type':
            spelling = raw[underlying.start_byte:underlying.end_byte].decode(codec)
            return spelling if spelling in ('string', 'object') else None
        return None
    spelling = raw[node.start_byte:node.end_byte].decode(codec)
    return spelling if node.type == 'predefined_type' and spelling in PRIMITIVES else None


def indexer_key_expression(node):
    """Return the receiver and exact one positional index expression."""
    if node.type != 'element_access_expression':
        return None
    expression, subscript = node.child_by_field_name('expression'), node.child_by_field_name('subscript')
    arguments = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
    if not expression or len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name'):
        return None
    values = [c for c in arguments[0].children if c.type != 'comment']
    return (expression, values[0]) if len(values) == 1 and values[0].is_named else None


def string_indexer_type(node, infer):
    """Built-in string[int] returns char, not string or a range result."""
    shape = indexer_key_expression(node)
    if shape and infer(shape[0]) == 'string' and infer(shape[1]) == 'int':
        return 'char'
    return None


def positional_primitive_arguments(invocation, infer):
    """Read only ordinary positional arguments with exact primitive types."""
    arguments = invocation.child_by_field_name('arguments')
    if not arguments:
        return None
    result = []
    for argument in arguments.named_children:
        if argument.type == 'comment':
            continue
        if argument.type != 'argument' or argument.child_by_field_name('name'):
            return None
        children = [c for c in argument.children if c.type != 'comment']
        if len(children) != 1 or not children[0].is_named:
            return None
        value = infer(children[0])
        if value is None:
            return None
        result.append(value)
    return result


def string_split_indexer_type(node, infer, raw, codec):
    """A sealed string.Split(char) result is a string vector, not string.[int]."""
    shape = indexer_key_expression(node)
    if not shape or shape[0].type != 'invocation_expression' or infer(shape[1]) != 'int':
        return None
    call = shape[0]
    function = call.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    receiver, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if (receiver and member and member.type == 'identifier' and
            raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') == 'Split' and
            infer(receiver) == 'string' and positional_primitive_arguments(call, infer) == ['char']):
        # The single-character separator selects either the public char
        # overload or (on older framework targets) the char params overload.
        # Both built-in signatures return string[].
        return 'string'
    return None


def math_scalar_result(node, method, owner, raw, codec, bindings, aliases, infer):
    """A complete ordinary CLR Math method group and one exact scalar formal."""
    from csharp_receiver_binding import local_names, anonymous_shadows

    if node.has_error or method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration'):
        return None
    function = node.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
        return None
    spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
    info = bindings.external_types.get('System.Math')
    if (not info or info[0] != 'class' or info[1][:1] != ('System.Object',) or
            'System.Math' in bindings.types or 'System.Object' in bindings.types or
            len(info) <= 23 or not isinstance(info[23], dict) or
            spelling not in info[2] or not any(key.startswith(spelling + '(') for key in info[23])):
        return None
    name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
    lexical, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
    if (lexical is None or scoped is None or name in lexical or name in scoped or
            method.type == 'property_declaration' and name == 'value' or bindings.static_imports(method) or
            bindings.receiver(qualifier, method, owner, raw, codec, aliases) or
            not bindings.unshadowed_qualifier(owner, name, require_type_name=False) or
            bindings.value_type(qualifier, raw, codec, owner, method, aliases) != '@external::System.Math'):
        return None
    values = positional_primitive_arguments(node, infer)
    if values is None or len(values) != 1 or values[0] not in SCALAR_TYPES:
        return None
    result = info[23].get(spelling + '(' + values[0] + ')')
    return result if result in SCALAR_TYPES else None


def path_root_result(node, method, owner, raw, codec, bindings, aliases, infer):
    """Exact System.IO.Path.GetPathRoot(string) on an unshadowed type name."""
    from csharp_receiver_binding import local_names, anonymous_shadows

    function = node.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
    if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
            raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'GetPathRoot'):
        return None
    name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
    locals_, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
    if (locals_ is None or scoped is None or name in locals_ or name in scoped or
            method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration') or
            method.type == 'property_declaration' and name == 'value' or bindings.static_imports(method) or
            bindings.receiver(qualifier, method, owner, raw, codec, aliases) or
            not bindings.unshadowed_qualifier(owner, name, require_type_name=False)):
        return None
    value = bindings.value_type(qualifier, raw, codec, owner, method, aliases)
    info = bindings.external_types.get('System.IO.Path')
    if (value != '@external::System.IO.Path' or 'System.IO.Path' in bindings.types or
            not info or info[0] != 'class' or 'GetPathRoot' not in info[2] or len(info) <= 23 or
            not info[23] or info[23].get('GetPathRoot(string)') != 'string'):
        return None
    return 'string' if positional_primitive_arguments(node, infer) == ['string'] else None


def captured_for_index_tostring(node, method, owner, raw, codec, bindings, aliases):
    """CLR ToString() on an exact captured int for-loop variable."""
    if node.type != 'invocation_expression' or node.has_error:
        return None
    function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
    receiver, member = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if function and function.type == 'member_access_expression' else (None, None)
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            raw[member.start_byte:member.end_byte].decode(codec) != 'ToString' or
            not args or any(c.type != 'comment' for c in args.named_children)):
        return None
    name = raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
    current, callback = node.parent, None
    while current and current != method:
        if current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression'):
            return None
        if current.type == 'lambda_expression':
            if callback is not None or any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                                           for c in current.named_children):
                return None
            callback = current
        if current.type == 'for_statement':
            initializer = current.child_by_field_name('initializer')
            body = current.child_by_field_name('body')
            if not callback or not body or not body.start_byte <= callback.start_byte < body.end_byte:
                return None
            if not initializer or initializer.type != 'variable_declaration':
                return None
            kind = initializer.child_by_field_name('type')
            variables = [c for c in initializer.named_children if c.type == 'variable_declarator']
            variable = variables[0].child_by_field_name('name') if len(variables) == 1 else None
            if (not kind or primitive_type(kind, raw, codec) != 'int' or not variable or
                    raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') != name):
                return None
            if captured_index_type(receiver, method, owner, raw, codec, bindings, aliases) != 'int':
                return None
            return ('string' if bindings.external_scalar_method_result(
                        (owner, 'external::System.Int32'), 'ToString', []) == 'string' else None)
        current = current.parent
    return None


def dictionary_key_reference(node, method, owner, raw, codec, bindings, aliases, extension_context):
    """Prove scalar or nominal source enum key identity."""
    while node.type == 'parenthesized_expression':
        children = [c for c in node.named_children if c.type != 'comment']
        if len(children) != 1:
            return None
        node = children[0]
    if node.type == 'tuple_expression':
        from csharp_receiver_binding import scalar_tuple_reference
        def expression_type(part):
            value = primitive_receiver(part, method, owner, raw, codec, bindings, aliases, extension_context)
            if value is not None or part.type != 'binary_expression':
                return value
            operator = part.child_by_field_name('operator')
            left, right = part.child_by_field_name('left'), part.child_by_field_name('right')
            if not operator or operator.type != '+' or not left or not right:
                return None
            # Retain the exact scalar/boxing conversion to the intrinsic
            # string concatenation operator, including a captured loop key.
            for scalar, invocation in ((left, right), (right, left)):
                if (primitive_receiver(scalar, method, owner, raw, codec, bindings, aliases, extension_context)
                        in PRIMITIVES and captured_for_index_tostring(
                            invocation, method, owner, raw, codec, bindings, aliases) == 'string'):
                    return 'string'
            return None
        ref = scalar_tuple_reference(node, owner, raw, codec, expression_type)
        return ref[1] if ref else None
    key = primitive_receiver(node, method, owner, raw, codec, bindings, aliases, extension_context)
    if key:
        return '#' + key
    enum = bindings.source_enum_key_reference(node, method, owner, raw, codec, aliases)
    if enum:
        return enum
    if node.type != 'cast_expression':
        return None
    type_node, operand = node.child_by_field_name('type'), node.child_by_field_name('value')
    if not type_node or not operand:
        return None
    reference = bindings.reference(type_node, owner, method, raw, codec, aliases)
    target = bindings.resolve(reference)
    if target in bindings.enum_members and primitive_receiver(
            operand, method, owner, raw, codec, bindings, aliases, extension_context) == 'int':
        return 'global::' + target
    return None


def dictionary_element_reference(node, method, owner, raw, codec, bindings, aliases, extension_context=None):
    """Share the nominal Dictionary indexer proof between receiver and access binding."""
    shape = indexer_key_expression(node)
    if not shape:
        return None
    expression, key_node = shape
    dictionary = bindings.declared_dictionary_reference(expression, method, owner, raw, codec, aliases,
                                                        allow_loop_index=expression.type == 'identifier')
    if not dictionary:
        return None
    reference = dictionary_key_reference(key_node, method, owner, raw, codec, bindings, aliases, extension_context)
    return bindings.dictionary_indexer_reference(dictionary, reference) if reference else None


def conditional_to_string_type(node, method, owner, raw, codec, bindings, aliases, extension_context):
    """Prove a conditional ToString result from a scalar or exact CLI signature."""
    condition = node.child_by_field_name('condition')
    children = [c for c in node.named_children if c != condition and c.type != 'comment']
    if not condition or len(children) != 1 or children[0].type != 'invocation_expression':
        return None
    invocation = children[0]
    function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    # C#'s conditional-access subtree includes the succeeding ordinary
    # call. Accept only a proven ToString() followed by String.Trim.
    if function and function.type == 'member_access_expression':
        outer_name = function.child_by_field_name('name')
        inner = function.child_by_field_name('expression')
        if (not outer_name or outer_name.type != 'identifier' or
                raw[outer_name.start_byte:outer_name.end_byte].decode(codec).removeprefix('@') != 'Trim' or
                not inner or inner.type != 'invocation_expression'):
            return None
        values = positional_primitive_arguments(invocation, lambda operand: primitive_receiver(
            operand, method, owner, raw, codec, bindings, aliases, extension_context))
        if values is None or any(value != 'char' for value in values):
            return None
        function, args = inner.child_by_field_name('function'), inner.child_by_field_name('arguments')
        inner_name = function.child_by_field_name('name') if function else None
        if (not inner_name or inner_name.type != 'identifier' or
                raw[inner_name.start_byte:inner_name.end_byte].decode(codec).removeprefix('@') != 'ToString'):
            return None
    if not function or function.type != 'member_binding_expression' or not args:
        return None
    name = function.child_by_field_name('name')
    if not name or name.type != 'identifier':
        return None
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    if spelling == 'Trim':
        def infer(operand):
            return primitive_receiver(operand, method, owner, raw, codec, bindings, aliases, extension_context)
        if infer(condition) != 'string':
            return None
        values = positional_primitive_arguments(children[0], infer)
        # Exact zero-argument or char params form on the sealed string type.
        return 'string' if values is not None and all(value == 'char' for value in values) else None
    if spelling != 'ToString' or any(c.type != 'comment' for c in args.named_children):
        return None
    reference = None
    if condition.type in ('identifier', 'member_access_expression'):
        kind = primitive_receiver(condition, method, owner, raw, codec, bindings, aliases, extension_context)
        if kind not in ('object', 'string'):
            reference = bindings.external_expression_reference(condition, method, owner, raw, codec, aliases or {})
            if not reference or not reference[1].startswith('external::'):
                value = bindings.linq_source_member_value(condition, method, owner, raw, codec, aliases or {})
                reference = (owner, value[1:]) if value and value.startswith('@external::') else None
    elif condition.type == 'element_access_expression':
        shape = indexer_key_expression(condition)
        if not shape:
            return None
        expression, key_node = shape
        root = bindings.receiver(expression, method, owner, raw, codec, aliases or {})
        reference = root[1] if root and root[0] == 'type' else None
        key = primitive_receiver(key_node, method, owner, raw, codec, bindings, aliases, extension_context)
        if reference and reference[1].startswith('external::') and key in ('int', 'string'):
            kind = bindings.external_indexer(reference, key)
        else:
            # A value-only [key]/[] reference does not prove an indexer.
            bound = dictionary_element_reference(condition, method, owner, raw, codec, bindings,
                                                 aliases or {}, extension_context)
            kind = bound[1][1:] if bound and bound[1].startswith('#') else None
    else:
        return None
    if kind in ('object', 'string'):
        return 'string'
    # Only the exact static instance signature may establish a nominal
    # result. An absent or unknown overload set cannot imply ToString.
    if condition.type in ('identifier', 'member_access_expression') and reference:
        if bindings.external_scalar_method_result(reference, 'ToString', []) == 'string':
            return 'string'
    return None


def primitive_receiver(node, method, owner, raw, codec, bindings, aliases=None, extension_context=None):
    """Use exact prepass getters when later member maps do not yet bind."""
    result = _primitive_receiver(node, method, owner, raw, codec, bindings, aliases, extension_context)
    if result or not node or node.type not in ('identifier', 'member_access_expression'):
        return result
    value = bindings.linq_source_member_value(node, method, owner, raw, codec, aliases or {})
    if value in PRIMITIVES:
        return value
    # A source getter declared as a CLR primitive alias (e.g. Int64)
    # has precisely the keyword type, not a boxed nominal struct. Require
    # genuine intrinsic metadata and an unambiguous external identity.
    primitive = EXTERNAL_PRIMITIVES.get(value)
    if primitive in SCALAR_TYPES - {'string'} and value.startswith('@external::'):
        name = value[11:]
        info = bindings.external_types.get(name)
        base = bindings.external_types.get('System.ValueType')
        if (info and name not in bindings.types and info[0] == 'struct' and
                info[1][:1] == ('System.ValueType',) and base and base[0] == 'class' and
                base[1][:1] == ('System.Object',) and 'System.ValueType' not in bindings.types):
            return primitive
    return None


def _primitive_receiver(node, method, owner, raw, codec, bindings, aliases=None, extension_context=None):
    from csharp_receiver_binding import local_names, possible_shadows, scalar_tuple_item, scope_shadows, static_scope

    def name(n):
        return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n else None

    def source_member_value(n):
        # Use the declaration prepass, not the lossy List/Dictionary reference
        # encoding or member maps that depend on the order of source files.
        if n.type == 'identifier':
            root = bindings.receiver(n, method, owner, raw, codec, aliases or {})
            if root:
                ref = bindings.receiver_reference(root, owner) if root[0] == 'type' else None
                target = bindings.resolve(ref)
                if not target:
                    return None
                if ref[1].startswith('global::'):
                    return '@' + ref[1]
                return '@global::' + target.replace('+', '.') if not bindings.type_parameters.get(target) else None
            shadows = local_names(method, raw, codec)
            if shadows is not None and bindings.implicit_member(n, method, owner, raw, codec, shadows):
                return bindings.scalar_member(owner, name(n), owner, False)
            return None
        if n.type != 'member_access_expression':
            return None
        expression, member = n.child_by_field_name('expression'), n.child_by_field_name('name')
        if not expression or not member or member.type != 'identifier':
            return None
        if expression.type == 'this' and not static_scope(method, raw, codec):
            return bindings.scalar_member(owner, name(member), owner, False)
        value = source_member_value(expression)
        if not value or not value.startswith('@global::'):
            return None
        ref = owner, value[1:]
        target = bindings.resolve(ref)
        return bindings.scalar_member(target, name(member), owner, False, ref) if target else None

    def source_collection_element(n, dictionary_only=False):
        if not dictionary_only:
            vector = bindings.generic_integer_indexer_reference(n, method, owner, raw, codec, aliases or {})
            if vector:
                return vector
        dictionary = dictionary_element_reference(n, method, owner, raw, codec, bindings, aliases or {}, extension_context)
        if dictionary or dictionary_only:
            return dictionary
        shape = indexer_key_expression(n)
        if not shape:
            return None
        expression, key = shape
        if primitive_receiver(key, method, owner, raw, codec, bindings, aliases, extension_context) != 'int':
            return None
        collection = source_member_value(expression)
        if not collection:
            return None
        prefix = '@external::System.Collections.Generic.List`1<'
        if collection.startswith(prefix) and collection.endswith('>'):
            element = collection[len(prefix):-1]
        elif collection.startswith('@global::') and collection.endswith('[]'):
            element = collection[1:-2]
        else:
            return None
        ref = owner, element
        return ref if element.startswith('global::') and bindings.resolve(ref) else None

    def reference(n, exact_indexers=False):
        inherited = bindings.inherited_external_getter_reference(n, method, owner, raw, codec)
        if inherited:
            return inherited
        if n.type in ('member_access_expression', 'element_access_expression'):
            expression = n.child_by_field_name('expression')
            base = reference(expression, exact_indexers) if expression else None
            if n.type == 'element_access_expression' and base and base[1].endswith('[]'):
                element = base[1][:-2]
                external = element.removeprefix('external::').removeprefix('global::')
                known = element.startswith('#') and element[1:] in PRIMITIVES or external in bindings.external_types
                subscript = n.child_by_field_name('subscript')
                arguments = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
                if (known and len(arguments) == 1 and arguments[0].type == 'argument' and
                        not arguments[0].child_by_field_name('name')):
                    values = [c for c in arguments[0].named_children if c.type != 'comment']
                    if len(values) == 1 and (values[0].type == 'integer_literal' or
                            primitive_receiver(values[0], method, owner, raw, codec, bindings, aliases, extension_context) in
                            ('int', 'long', 'char')):
                        return owner, element if element.startswith('#') else 'external::' + external
            if (n.type == 'element_access_expression' and base and base[1] == 'external::System.Data.DataRow' and
                    expression and expression.type == 'identifier'):
                iteration = bindings.receiver(expression, method, owner, raw, codec, aliases or {})
                if iteration and iteration[0] == 'iteration':
                    # New nominal row-vector inference must not enter the
                    # older value-only indexer fallback. Require an exact
                    # metadata signature for the actual key.
                    return (bindings.external_expression_reference(n, method, owner, raw, codec, aliases or {})
                            if not n.has_error and indexer_key_expression(n) else None)
            if (n.type == 'element_access_expression' and base and
                    base[1] == 'external::System.Text.RegularExpressions.GroupCollection'):
                return bindings.external_expression_reference(n, method, owner, raw, codec, aliases or {})
            if exact_indexers and n.type == 'element_access_expression':
                return bindings.external_expression_reference(n, method, owner, raw, codec, aliases or {})
            value = (bindings.external_member(base, name(n.child_by_field_name('name')))
                     if n.type == 'member_access_expression' else bindings.external_indexer(base))
            if value in PRIMITIVES:
                return owner, '#' + value
            if value and value.startswith('@external::'):
                return owner, value[1:]
        root = bindings.receiver(n, method, owner, raw, codec, aliases or {})
        if not root and n.type == 'identifier':
            shadows = possible_shadows(method, raw, codec, ignore_receivers=True)
            if shadows is not None:
                root = bindings.implicit_member(n, method, owner, raw, codec, shadows)
        elif not root and n.type == 'member_access_expression':
            shadows = possible_shadows(method, raw, codec, ignore_receivers=True)
            if shadows is not None:
                root = bindings.chain_receiver(n, method, owner, raw, codec, aliases or {}, shadows)
        if root and root[0] == 'member':
            element_member = bindings.scalar_element_members.get(root[1])
            if element_member:
                return element_member
        return bindings.receiver_reference(root, owner) if root else None

    if node.type == 'parenthesized_expression':
        children = [c for c in node.named_children if c.type != 'comment']
        return primitive_receiver(children[0], method, owner, raw, codec, bindings, aliases, extension_context) if len(children) == 1 else None
    if node.type in ('cast_expression', 'object_creation_expression'):
        return primitive_type(node.child_by_field_name('type'), raw, codec)
    if node.type == 'prefix_unary_expression' and node.children[0].type == '!':
        # Built-in boolean negation preserves a proved bool operand. Do not
        # infer a result for nullable, dynamic or user-defined operators.
        values = [c for c in node.named_children if c.type != 'comment']
        return 'bool' if len(values) == 1 and primitive_receiver(
            values[0], method, owner, raw, codec, bindings, aliases, extension_context) == 'bool' else None
    if node.type in ('binary_expression', 'prefix_unary_expression'):
        from csharp_scalar_binding import numeric_expression_type
        return numeric_expression_type(node, lambda operand: primitive_receiver(
            operand, method, owner, raw, codec, bindings, aliases, extension_context), allow_string=True)
    if node.type == 'conditional_access_expression':
        return conditional_to_string_type(node, method, owner, raw, codec, bindings, aliases, extension_context)
    if node.type == 'invocation_expression':
        function = node.child_by_field_name('function')
        arguments = node.child_by_field_name('arguments')
        if function and function.type == 'member_access_expression' and arguments:
            shapes = STRING_RESULT_ARGUMENTS.get(name(function.child_by_field_name('name')))
            receiver = function.child_by_field_name('expression')
            nullable = reference(receiver) if receiver and name(function.child_by_field_name('name')) == 'GetValueOrDefault' else None
            if (nullable and nullable[1].startswith('#') and nullable[1].endswith('?') and
                    not any(c.type == 'argument' for c in arguments.named_children)):
                return nullable[1][1:-1]
            if receiver and receiver.type == 'identifier':
                result = math_scalar_result(node, method, owner, raw, codec, bindings, aliases or {},
                                            lambda operand: primitive_receiver(
                                                operand, method, owner, raw, codec, bindings, aliases, extension_context))
                if result:
                    return result
            if receiver and name(function.child_by_field_name('name')) == 'GetPathRoot':
                result = path_root_result(node, method, owner, raw, codec, bindings, aliases or {},
                                          lambda operand: primitive_receiver(
                                              operand, method, owner, raw, codec, bindings, aliases, extension_context))
                if result:
                    return result
            if shapes and receiver and primitive_receiver(receiver, method, owner, raw, codec, bindings, aliases, extension_context) == 'string':
                if () in shapes and not any(c.type == 'argument' for c in arguments.named_children):
                    return 'string'
                if name(function.child_by_field_name('name')) == 'Trim':
                    values = positional_primitive_arguments(node, lambda operand: primitive_receiver(
                        operand, method, owner, raw, codec, bindings, aliases, extension_context))
                    if values is not None and all(value == 'char' for value in values):
                        return 'string'
                from csharp_scalar_binding import scalar_arguments
                values = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
                if values is None:
                    # A foreach/for or anonymous scope can block ordinary
                    # scalar arguments even for literals. Reuse the bounded
                    # contextual argument proof; the string receiver and
                    # exact built-in parameter shape are still required.
                    values = contextual_scalar_arguments(node, method, owner, raw, codec, bindings, aliases or {})
                if (values is not None and not any(getattr(values, 'names', ())) and
                        not any(getattr(values, 'modes', ())) and not getattr(values, 'type_arguments', ()) and
                        tuple(values) in shapes):
                    return 'string'
                # Integral arithmetic is not generally sufficient to select
                # arbitrary overloads (constant-expression narrowing). The
                # complete CLR String.Substring group accepts only Int32,
                # so exact built-in arithmetic can prove its return here.
                if values is None and name(function.child_by_field_name('name')) == 'Substring':
                    from csharp_scalar_binding import numeric_expression_type
                    info = bindings.external_types.get('System.String', ())
                    obj = bindings.external_types.get('System.Object', ())
                    signatures = info[11].get('Substring') if len(info) > 11 else None
                    if (not node.has_error and function.child_by_field_name('name').type == 'identifier' and
                            info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                            'System.String' not in bindings.types and 'System.Object' not in bindings.types and
                            obj and obj[0] == 'class' and 'Substring' not in obj[2] and
                            signatures and signatures[0] == 'string' and
                            sorted(tuple(row) for row in signatures[1]) == [('int',), ('int', 'int')]):
                        def exact_operand(operand):
                            if operand.has_error:
                                return None
                            if operand.type == 'parenthesized_expression':
                                children = [c for c in operand.named_children if c.type != 'comment']
                                return exact_operand(children[0]) if len(children) == 1 else None
                            if operand.type in ('binary_expression', 'prefix_unary_expression'):
                                return numeric_expression_type(operand, exact_operand)
                            if operand.type == 'member_access_expression':
                                instance = operand.child_by_field_name('expression')
                                field = operand.child_by_field_name('name')
                                if (instance and field and field.type == 'identifier' and
                                        name(field) in info[2] and info[4].get(name(field)) == 'int' and
                                        primitive_receiver(instance, method, owner, raw, codec, bindings,
                                                           aliases, extension_context) == 'string'):
                                    return 'int'
                            return primitive_receiver(operand, method, owner, raw, codec, bindings, aliases,
                                                      extension_context)
                        exact = positional_primitive_arguments(node, exact_operand)
                        if exact is not None and tuple(exact) in shapes:
                            return 'string'
            if receiver and name(function.child_by_field_name('name')) in ('GetCellValue', 'IsNull'):
                result = bindings.external_indexed_scalar_method_result(node, method, owner, raw, codec, aliases or {})
                if result:
                    return result
            if receiver and name(function.child_by_field_name('name')) == 'ToString':
                from csharp_scalar_binding import scalar_arguments
                if not arguments.named_children:
                    # The static primitive type fixes the zero-argument CLR
                    # ToString return, including Object-valued indexer keys.
                    operand = receiver
                    while operand.type == 'parenthesized_expression':
                        children = [c for c in operand.named_children if c.type != 'comment']
                        if len(children) != 1:
                            break
                        operand = children[0]
                    if operand.type == 'element_access_expression':
                        exact = (bindings.external_expression_reference(operand, method, owner, raw, codec, aliases or {}) or
                                 bindings.source_indexer_result_reference(operand, method, owner, raw, codec, aliases or {}))
                        kind = exact[1][1:] if exact and exact[1].startswith('#') else None
                    else:
                        kind = primitive_receiver(receiver, method, owner, raw, codec, bindings, aliases, extension_context)
                    nominal = {'object': 'Object', 'string': 'String', 'int': 'Int32', 'long': 'Int64',
                               'bool': 'Boolean', 'char': 'Char', 'float': 'Single', 'double': 'Double',
                               'decimal': 'Decimal'}.get(kind)
                    if nominal and bindings.external_scalar_method_result(
                            (owner, 'external::System.' + nominal), 'ToString', []) == 'string':
                        return 'string'
                value = source_member_value(receiver)
                ref = ((owner, value[1:]) if value and value.startswith('@external::')
                       else reference(receiver) if receiver.type == 'identifier' else None)
                values = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
                if values is None and ref:
                    values = contextual_scalar_arguments(node, method, owner, raw, codec, bindings, aliases or {})
                if (values is not None and not any(getattr(values, 'names', ())) and
                        not any(getattr(values, 'modes', ())) and not getattr(values, 'type_arguments', ())):
                    result = bindings.external_scalar_method_result(ref, 'ToString', values)
                    if result:
                        return result
        source_result = (bindings.static_source_scalar_result(node, method, owner, raw, codec, aliases or {}) or
                         bindings.source_instance_scalar_result(node, method, owner, raw, codec, aliases or {}))
        if source_result:
            return source_result
        if extension_context and function and function.type == 'member_access_expression' and arguments:
            extensions, namespaces = extension_context
            member = function.child_by_field_name('name')
            receiver = function.child_by_field_name('expression')
            if member and member.type == 'identifier' and receiver and name(member) in extensions.methods:
                actual = primitive_receiver(receiver, method, owner, raw, codec, bindings, aliases, extension_context)
                nominal = (bindings.external_expression_reference(receiver, method, owner, raw, codec, aliases or {})
                           if not actual else None)
                if actual or nominal and nominal[1].startswith('external::'):
                    from csharp_scalar_binding import scalar_arguments
                    values = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
                    binary = node.parent
                    nominal_concat = (nominal and nominal[1].startswith('external::') and binary and
                                      binary.type == 'binary_expression' and
                                      (operator := binary.child_by_field_name('operator')) and operator.type == '+' and
                                      cli_extension_absent(name(member), bindings, namespaces))
                    if (values is None and (actual in PRIMITIVES or nominal_concat) and
                            not node.has_error and not any(c.type != 'comment' for c in arguments.named_children)):
                        # A scoped callback can prevent the regular argument
                        # proof even when there are literally no arguments.
                        # The already-proved primitive receiver and exact
                        # zero-argument extension selection are unchanged.
                        values = []
                    if values is not None:
                        location = (extensions.resolve(name(member), actual, len(values), namespaces, values,
                                                       bindings=bindings, require_applicable=True) if actual else
                                    extensions.resolve_external_nominal(name(member), '@' + nominal[1],
                                                                        len(values), namespaces, values, bindings))
                        result = extensions.scalar_returns.get(location)
                        if result:
                            return result
        root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
        reference = bindings.receiver_reference(root, owner) if root else None
        return reference[1][1:] if reference and reference[1].startswith('#') and reference[1][1:] in PRIMITIVES else None
    if node.type in ('integer_literal', 'real_literal'):
        from csharp_scalar_binding import numeric_literal_type
        return numeric_literal_type(node.type, name(node))
    if node.type in ('boolean_literal', 'character_literal'):
        return {'boolean_literal': 'bool', 'character_literal': 'char'}[node.type]
    if node.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal', 'interpolated_string_expression'):
        return 'string' if not name(node).lower().endswith('u8') else None
    if node.type == 'element_access_expression':
        character = string_indexer_type(node, lambda operand: primitive_receiver(
            operand, method, owner, raw, codec, bindings, aliases, extension_context))
        if character:
            return character
        split = string_split_indexer_type(node, lambda operand: primitive_receiver(
            operand, method, owner, raw, codec, bindings, aliases, extension_context), raw, codec)
        if split:
            return split
        ref = source_collection_element(node, dictionary_only=True) or reference(node)
        expression = node.child_by_field_name('expression')
        instance = expression.child_by_field_name('expression') if expression and expression.type == 'member_access_expression' else None
        if not ref and instance and instance.type == 'element_access_expression':
            # Exact closed Dictionary<K,Source>.Getter List<T>[int]:
            # both indexers and the source getter must be proved.
            ref = bindings.generic_integer_indexer_reference(node, method, owner, raw, codec, aliases or {})
        if (not ref and expression and expression.type in ('cast_expression', 'parenthesized_expression')):
            # A reference cast supplies a nominal indexer receiver, but the
            # argument must still match an exact CLI indexer signature.
            ref = bindings.external_expression_reference(node, method, owner, raw, codec, aliases or {})
        return ref[1][1:] if ref and ref[1].startswith('#') and ref[1][1:] in PRIMITIVES else None
    if node.type == 'member_access_expression':
        receiver = node.child_by_field_name('expression')
        field = node.child_by_field_name('name')
        if not receiver or not field:
            return None
        inherited = bindings.inherited_external_getter_reference(node, method, owner, raw, codec)
        if inherited and inherited[1].startswith('#') and inherited[1][1:] in PRIMITIVES:
            return inherited[1][1:]
        if name(field) in ('Value', 'HasValue'):
            nullable = reference(receiver)
            if nullable and nullable[1].startswith('#') and nullable[1].endswith('?'):
                return nullable[1][1:-1] if name(field) == 'Value' else 'bool'
        if receiver.type in ('this', 'base'):
            if static_scope(method, raw, codec):
                return None
            ref = bindings.bases.get(owner) if receiver.type == 'base' else None
            target = bindings.resolve(ref, base=True) if receiver.type == 'base' else owner
        else:
            root = bindings.receiver(receiver, method, owner, raw, codec, aliases or {})
            if not root and receiver.type == 'identifier':
                shadows = possible_shadows(method, raw, codec, ignore_receivers=True)
                if shadows is not None:
                    root = bindings.implicit_member(receiver, method, owner, raw, codec, shadows)
            target = bindings.resolve_receiver(root)
            ref = bindings.receiver_reference(root, owner) if root else None
        kind = bindings.scalar_member(target, name(field), owner, False, ref,
                                      base_access=receiver.type == 'base') if target else None
        if not kind and receiver.type in ('identifier', 'member_access_expression') and root and root[0] == 'type':
            kind = scalar_tuple_item(ref, name(field))
        if not kind and receiver.type == 'element_access_expression':
            ref = source_collection_element(receiver)
            if ref:
                kind = bindings.scalar_member(bindings.resolve(ref), name(field), owner, False, ref)
        if not kind and receiver.type == 'identifier' and root and root[0] == 'member':
            kind = source_member_value(node)
        if not kind:
            kind = bindings.static_source_member_value(node, method, owner, raw, codec, aliases or {})
        if not kind:
            kind = bindings.external_member(reference(receiver), name(field))
        if not kind:
            chain = bindings.external_expression_reference(node, method, owner, raw, codec, aliases or {})
            kind = chain[1][1:] if chain and chain[1].startswith('#') else None
        return kind if kind in PRIMITIVES else None
    if node.type == 'identifier' and method.type == 'variable_declarator':
        root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
        ref = bindings.receiver_reference(root, owner) if root else None
        return ref[1][1:] if ref and ref[1].startswith('#') and ref[1][1:] in PRIMITIVES else None
    if node.type != 'identifier' or method.type not in ('method_declaration', 'constructor_declaration',
            'property_declaration', 'indexer_declaration', 'local_function_statement'):
        return None
    declared_kind = (bindings.positive_pattern_kind(node, method, raw, codec) or
                     bindings.explicit_out_kind(node, method, raw, codec) or
                     bindings.explicit_deconstruction_kind(node, method, raw, codec))
    if declared_kind:
        return primitive_type(declared_kind, raw, codec)
    spelling = name(node)
    current, blocks, switch_names = node, [], set()

    def inner_explicit_local():
        for block in blocks:
            entry = bindings.local_declarations(block, raw, codec).get(spelling)
            if entry:
                statement, declaration, _, _ = entry
                if (statement.end_byte > node.start_byte or statement.has_error or
                        any(c.type == 'modifier' for c in statement.named_children)):
                    return None
                return primitive_type(declaration.child_by_field_name('type'), raw, codec)
        return None

    while current != method:
        current = current.parent
        if current == method and current.type == 'local_function_statement':
            break
        if current and current.type in ('using_statement', 'catch_clause'):
            # A direct typed local within this body is independent of
            # the resource/catch declaration and any outer capture.
            return inner_explicit_local() if scope_shadows(current, spelling, raw, codec) is False else None
        if not current or current.type in ('local_function_statement', 'declaration_pattern', 'query_expression'):
            return None
        if current.type in ('lambda_expression', 'anonymous_method_expression'):
            parameters = current.child_by_field_name('parameters')
            event = bindings.contextual_event_parameters.get(current.id, {}).get(spelling)
            if event:
                return event[1][1:] if event[1].startswith('#') and event[1][1:] in PRIMITIVES else None
            event_context = bindings.contextual_event_parameters.get(current.id)
            body = current.child_by_field_name('body')
            if event_context and body and blocks and blocks[0] == body:
                # A direct event-body var with a preceding, exact conditional
                # string initializer is local to this verified delegate.
                entry = bindings.local_declarations(body, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, variable = entry
                    kind = declaration.child_by_field_name('type')
                    if (statement.end_byte > node.start_byte or statement.has_error or not kind or
                            kind.type != 'implicit_type' or len(variables) != 1 or
                            any(c.type not in ('variable_declaration', ';') for c in statement.children) or
                            bindings.global_var_alias or 'var' in bindings.simple_type_names or
                            any('var' in scope for scope in (aliases or {}).values())):
                        return None
                    variable_name = variable.child_by_field_name('name')
                    initializer = next((c for c in variable.named_children
                                        if c != variable_name and c.type != 'comment'), None)
                    if initializer and initializer.type == 'conditional_access_expression':
                        return conditional_to_string_type(initializer, method, owner, raw, codec, bindings,
                                                          aliases, extension_context)
                    return None
            if parameters and parameters.type == 'implicit_parameter' and name(parameters) == spelling:
                iteration = bindings.linq_parameter(current, method, owner, raw, codec, aliases or {})
                if iteration and iteration[0] == 'type' and iteration[1][1].startswith('#'):
                    kind = iteration[1][1][1:]
                    return kind if kind in PRIMITIVES else None
                if iteration and iteration[0] == 'linq_iteration' and iteration[1][2] not in bindings.linq_methods:
                    root, caller, _ = iteration[1]
                    ref = bindings.receiver_reference(root, caller)
                    if ref and ref[1].startswith('#') and ref[1].endswith('[]'):
                        scalar = ref[1][1:-2]
                        return scalar if scalar in PRIMITIVES else None
                return None
            # An explicit parameter is a local declaration, not an inferred delegate type.
            for parameter in parameters.named_children if parameters and parameters.type == 'parameter_list' else ():
                if parameter.type == 'parameter' and name(parameter.child_by_field_name('name')) == spelling:
                    if any(c.type == 'modifier' for c in parameter.named_children):
                        return None
                    return primitive_type(parameter.child_by_field_name('type'), raw, codec)
            # A lexically unshadowed *explicit method parameter* retains
            # its type in a capturing lambda. Do not infer an anonymous
            # parameter, an outer local, or a static lambda capture.
            from csharp_receiver_binding import anonymous_shadows
            scope = current
            shadows = anonymous_shadows(node, method, raw, codec)
            if shadows is None or spelling in shadows:
                return None
            while scope and scope != method:
                if scope.type in ('local_function_statement', 'query_expression') or (
                        scope.type in ('lambda_expression', 'anonymous_method_expression') and any(c.type == 'modifier' and name(c) == 'static'
                                                                  for c in scope.named_children)):
                    return None
                if scope.type == 'foreach_statement':
                    variable = scope.child_by_field_name('left')
                    if not variable or variable.type != 'identifier' or name(variable) == spelling:
                        return None
                if scope.type in ('for_statement', 'using_statement', 'catch_clause', 'foreach_statement') and scope_shadows(
                        scope, spelling, raw, codec) is not False:
                    return None
                scope = scope.parent
            parameters = method.child_by_field_name('parameters')
            for parameter in parameters.named_children if parameters else ():
                if (parameter.type == 'parameter' and name(parameter.child_by_field_name('name')) == spelling and
                        not any(c.type == 'modifier' for c in parameter.named_children)):
                    return primitive_type(parameter.child_by_field_name('type'), raw, codec)
            return None
        if (current.type == 'accessor_declaration' and spelling == 'value' and
                any(c.type in ('set', 'init') for c in current.children)):
            return primitive_type(method.child_by_field_name('type'), raw, codec)
        if current.type == 'for_statement':
            shadowed = scope_shadows(current, spelling, raw, codec)
            if shadowed is None:
                return None
            if shadowed:
                initializer = current.child_by_field_name('initializer')
                body = current.child_by_field_name('body')
                if (initializer and initializer.type == 'variable_declaration' and body and
                        body.start_byte <= node.start_byte < body.end_byte and any(
                            c.type == 'variable_declarator' and name(c.child_by_field_name('name')) == spelling
                            for c in initializer.named_children)):
                    kind = initializer.child_by_field_name('type')
                    if kind and kind.type == 'implicit_type':
                        root = bindings.receiver(node, method, owner, raw, codec, aliases or {})
                        if root and root[0] == 'type' and root[1][1].startswith('#') and root[1][1][1:] in PRIMITIVES:
                            return root[1][1][1:]
                    return primitive_type(kind, raw, codec)
                return None
        if current.type == 'foreach_statement':
            variable = current.child_by_field_name('left')
            if not variable or variable.type != 'identifier':
                return None
            if name(variable) == spelling:
                body = current.child_by_field_name('body')
                if body and body.start_byte <= node.start_byte < body.end_byte:
                    kind = current.child_by_field_name('type')
                    if kind and kind.type == 'implicit_type':
                        iteration = bindings.receiver(node, method, owner, raw, codec, aliases or {})
                        if not iteration or iteration[0] != 'iteration':
                            return None
                        root, caller = iteration[1]
                        ref = bindings.receiver_reference(root, caller)
                        # Reference encoding uses [key] for indexed dictionaries; those
                        # enumerate KeyValuePair, not the indexed value.
                        if ref and ref[1].startswith('#') and ref[1].endswith('[]'):
                            scalar = ref[1][1:-2]
                            return scalar if scalar in PRIMITIVES else None
                        return None
                    return primitive_type(kind, raw, codec)
                return None
        if current.type == 'switch_statement':
            names = local_names(current, raw, codec)
            if names is None:
                return None
            switch_names.update(names)
        if current.type in ('block', 'switch_section'):
            blocks.append(current)
    for block in blocks:
        entry = bindings.local_declarations(block, raw, codec).get(spelling)
        if entry:
            statement, declaration, _, variable = entry
            if statement.end_byte > node.start_byte:
                return None
            kind = declaration.child_by_field_name('type')
            if kind.type == 'implicit_type':
                if bindings.global_var_alias or 'var' in bindings.simple_type_names or any('var' in scope for scope in (aliases or {}).values()):
                    return None
                initializer = next((c for c in variable.named_children if c.type not in ('identifier', 'comment')), None)
                if initializer and initializer.type == 'element_access_expression':
                    ref = reference(initializer, exact_indexers=True)
                    return ref[1][1:] if ref and ref[1].startswith('#') and ref[1][1:] in PRIMITIVES else None
                return primitive_receiver(initializer, method, owner, raw, codec, bindings, aliases, extension_context) if initializer else None
            return primitive_type(kind, raw, codec)
    if spelling in switch_names:
        return None
    parameters = method.child_by_field_name('parameters')
    for parameter in parameters.named_children if parameters else ():
        if parameter.type == 'parameter' and name(parameter.child_by_field_name('name')) == spelling:
            return primitive_type(parameter.child_by_field_name('type'), raw, codec)
    # Only a local function's own parameters/declared locals are proved here.
    # Do not reinterpret a captured outer local as an implicit source member.
    if method.type == 'local_function_statement':
        return None
    shadows = local_names(method, raw, codec)
    if shadows is None or spelling in shadows:
        return None
    kind = bindings.scalar_member(owner, spelling, owner, True if static_scope(method, raw, codec) else None)
    if kind in PRIMITIVES:
        return kind
    inherited = bindings.inherited_external_getter_reference(node, method, owner, raw, codec)
    return inherited[1][1:] if inherited and inherited[1].startswith('#') and inherited[1][1:] in PRIMITIVES else None
