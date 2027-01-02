"""Conservative source-type candidates for explicit C# receivers."""
import re
from functools import lru_cache, wraps

GLOBAL_TYPE = re.compile(r'global::([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\Z')
SIMPLE_TYPE = re.compile(r'[A-Za-z_]\w*\Z')
LINQ_PREDICATES = frozenset({'FirstOrDefault', 'First', 'LastOrDefault', 'Last', 'SingleOrDefault', 'Single',
                             'Where', 'Any', 'All', 'Count', 'LongCount'})
LINQ_ORDERING = frozenset({'OrderBy', 'OrderByDescending'})
LINQ_SECONDARY_ORDERING = frozenset({'ThenBy', 'ThenByDescending'})
LINQ_OPERATIONS = LINQ_PREDICATES | LINQ_ORDERING | LINQ_SECONDARY_ORDERING | {'Select', 'GroupBy', 'ToLookup', 'ToList', 'ToArray', 'Cast', 'ToDictionary'}
STRING_COLLECTION_TYPES = frozenset({
    'System.Collections.Generic.List' + chr(96) + '1',
    'System.Collections.Generic.HashSet' + chr(96) + '1',
})
ARRAY_ONLY_PRIMITIVES = frozenset({'byte', 'sbyte', 'short', 'ushort', 'uint', 'ulong'})
DICTIONARY_INDEXER_TYPES = frozenset({
    'System.Collections.Generic.Dictionary' + chr(96) + '2',
    'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2',
})
SCOPED_EXPRESSIONS = {
    'lambda_expression', 'anonymous_method_expression', 'local_function_statement',
    'for_statement', 'foreach_statement', 'using_statement', 'catch_clause', 'switch_statement',
    'query_expression', 'declaration_expression', 'declaration_pattern',
}


INDEXER_IDENTITY_ALIASES = {'@external::System.' + name: kind for name, kind in (
    ('Int32', 'int'), ('Int64', 'long'), ('Boolean', 'bool'), ('Char', 'char'),
    ('Single', 'float'), ('Double', 'double'), ('Decimal', 'decimal'),
    ('String', 'string'), ('Object', 'object'))}


def source_indexer_match(rows, arguments, access, same_type):
    # Exact positional identities beat competing parameter conversions.
    # Unknown signatures, params/optional, inheritance and named/ref arguments
    # require more complete overload analysis.
    if (not arguments or any(value == 'null' for value in arguments) or
            any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or not rows):
        return None
    # An unsupported signature still blocks an applicable overload, but a
    # separately proven positional arity excludes impossible competitors.
    count = len(arguments)
    candidates = [row for row in rows if len(row) <= 5 or row[5] is None or row[5][0] <= count <= row[5][1]]
    if not candidates or any(row[1] is None or any('!' in kind or '~' in kind for kind in row[1])
                             for row in candidates):
        return None
    actual = [INDEXER_IDENTITY_ALIASES.get(value, value) for value in arguments]
    matches = [row for row in candidates if [INDEXER_IDENTITY_ALIASES.get(value, value) for value in row[1]] == actual]
    if len(matches) != 1:
        return None
    _, _, own, assembly = matches[0][:4]
    read, write = own if same_type else assembly
    return matches[0] if (access == 1 and read or access == 2 and write or access == 3 and read and write) else None



def generic_parts(spelling):
    """Split a constructed type, preserving nested type arguments."""
    opening = spelling.find('<')
    if opening < 0 or not spelling.endswith('>'):
        return None
    arguments, start, depth = [], opening + 1, 0
    for i in range(start, len(spelling) - 1):
        char = spelling[i]
        if char == '<':
            depth += 1
        elif char == '>':
            depth -= 1
            if depth < 0:
                return None
        elif char == ',' and not depth:
            arguments.append(spelling[start:i].strip())
            start = i + 1
    arguments.append(spelling[start:-1].strip())
    return (spelling[:opening], arguments) if not depth and all(arguments) else None



def scalar_tuple_reference(node, owner, raw, codec, expression_type=None, allow_named_types=False):
    """Encode tuple identity for exact primitive slots, not named-member lookup."""
    from csharp_method_candidates import SCALAR_TYPES
    from csharp_scalar_binding import numeric_literal_type

    if node.type not in ('tuple_type', 'tuple_expression') or node.has_error:
        return None
    parts = [c for c in node.named_children if c.type != 'comment']
    if not 2 <= len(parts) <= 7:
        return None
    values, names = [], set()
    for part in parts:
        if node.type == 'tuple_type':
            kind, name = part.child_by_field_name('type'), part.child_by_field_name('name')
            if part.type != 'tuple_element' or name and not allow_named_types or not kind or kind.type != 'predefined_type':
                return None
            if name:
                spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                if name.type != 'identifier' or spelling in names or re.fullmatch(r'Item[0-9]+', spelling):
                    return None
                names.add(spelling)
            value = raw[kind.start_byte:kind.end_byte].decode(codec)
        else:
            if part.type != 'argument' or part.child_by_field_name('name'):
                return None
            children = [c for c in part.children if c.type != 'comment']
            if len(children) != 1 or not children[0].is_named:
                return None
            literal = children[0]
            spelling = raw[literal.start_byte:literal.end_byte].decode(codec)
            if literal.type in ('integer_literal', 'real_literal'):
                value = numeric_literal_type(literal.type, spelling)
            elif literal.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal'):
                value = 'string' if not spelling.lower().endswith('u8') else None
            else:
                value = {'boolean_literal': 'bool', 'character_literal': 'char'}.get(literal.type)
                if value is None and expression_type:
                    value = expression_type(literal)
        if value not in SCALAR_TYPES | {'object'}:
            return None
        values.append('#' + value)
    return owner, 'tuple::<' + ','.join(values) + '>'


def scalar_or_tuple_slot(value):
    """Supported closed scalar or unnamed tuple argument, not a nominal type guess."""
    from csharp_method_candidates import SCALAR_TYPES

    return (value.startswith('#') and value[1:] in SCALAR_TYPES | {'object'} or
            value.startswith('tuple::<') and scalar_tuple_item(('', value), 'Item1') is not None)


def scalar_tuple_item(reference, name):
    """Read ItemN only from a proven scalar tuple position."""
    from csharp_method_candidates import SCALAR_TYPES

    if not reference or not reference[1].startswith('tuple::<') or not re.fullmatch(r'Item[1-7]', name):
        return None
    parts = generic_parts(reference[1])
    if not parts or not 2 <= len(parts[1]) <= 7 or not all(
            part.startswith('#') and part[1:] in SCALAR_TYPES | {'object'} for part in parts[1]):
        return None
    index = int(name[-1]) - 1
    return parts[1][index][1:] if index < len(parts[1]) else None


def scope_cache(function):
    """Cache scope walks while keeping returned sets independent."""
    @lru_cache(maxsize=4096)
    def cached(*args, **kwargs):
        result = function(*args, **kwargs)
        return frozenset(result) if result is not None else None

    @wraps(function)
    def copy_result(*args, **kwargs):
        result = cached(*args, **kwargs)
        return set(result) if result is not None else None

    copy_result.cache_clear = cached.cache_clear
    return copy_result


@scope_cache
def possible_shadows(method, raw, codec, ignore_receivers=False):
    """Names that could bind before a simple method group in this body."""
    names, pending = set(), [method]
    own_name = method.child_by_field_name('name')
    while pending:
        node = pending.pop()
        pending.extend(node.named_children)
        if node.type == 'implicit_parameter':
            names.add(raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@'))
            continue
        if node.type != 'identifier' or node == own_name:
            continue
        parent = node.parent
        if parent and parent.type == 'alias_qualified_name':
            continue
        if parent and parent.type == 'generic_name' and parent.child_by_field_name('name') is None:
            parent = parent.parent
            node = node.parent
        if parent and ((parent.type == 'invocation_expression' and
                        parent.child_by_field_name('function') == node) or
                       (ignore_receivers and parent.type == 'element_access_expression' and
                        parent.child_by_field_name('expression') == node) or
                       (parent.type == 'member_access_expression' and
                        (parent.child_by_field_name('name') == node or
                         ignore_receivers and parent.child_by_field_name('expression') == node))):
            continue
        names.add(raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@'))
    return names


def type_position_only_shadow(method, node, spelling, raw, codec, bindings, owner, aliases):
    """A simple same-name type occurrence is not a lexical callable declaration."""
    if (method.type != 'method_declaration' or method.has_error or node.has_error or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', spelling) or bindings.static_imports(method)):
        return False
    names = local_names(method, raw, codec)
    scoped = anonymous_shadows(node, method, raw, codec)
    if names is None or scoped is None or spelling in names or spelling in scoped:
        return False
    pending, seen_type = [method], False
    while pending:
        item = pending.pop()
        pending.extend(item.named_children)
        if item.type not in ('identifier', 'implicit_parameter'):
            continue
        name = raw[item.start_byte:item.end_byte].decode(codec)
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
            return False  # Escaped or Unicode identifiers need semantic normalization.
        if name != spelling:
            continue
        parent = item.parent
        if parent.type == 'invocation_expression' and parent.child_by_field_name('function') == item:
            continue
        if parent.type not in ('parameter', 'catch_declaration', 'object_creation_expression') or parent.child_by_field_name('type') != item:
            return False
        ref = bindings.reference(item, owner, method, raw, codec, aliases or {})
        if not ref or not (bindings.resolve(ref) in bindings.classes or ref[1].startswith('external::') and
                           bindings.external_types.get(ref[1][10:], (None,))[0] == 'class'):
            return False
        seen_type = True
    return seen_type


def static_type_position_only_shadow(method, node, spelling, raw, codec, bindings, owner, aliases, reference):
    """A source type mentioned in type roles cannot shadow its static qualifier."""
    if (method.type != 'method_declaration' or method.has_error or node.has_error or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', spelling) or bindings.static_imports(method)):
        return False
    target = bindings.resolve(reference)
    if not target or target not in bindings.classes or target in bindings.external_types:
        return False
    locals_, scoped = local_names(method, raw, codec), anonymous_shadows(node, method, raw, codec)
    if locals_ is None or scoped is None or spelling in locals_ or spelling in scoped:
        return False
    pending, seen_type = [method], False
    while pending:
        item = pending.pop()
        pending.extend(item.named_children)
        if item.type not in ('identifier', 'implicit_parameter') or raw[item.start_byte:item.end_byte].decode(codec).removeprefix('@') != spelling:
            continue
        parent = item.parent
        if item.type != 'identifier' or raw[item.start_byte:item.end_byte].decode(codec) != spelling:
            return False
        if parent.type == 'member_access_expression':
            if parent.child_by_field_name('name') == item or parent.child_by_field_name('expression') == item:
                continue
        if (parent.type not in ('parameter', 'catch_declaration', 'object_creation_expression', 'variable_declaration') or
                parent.child_by_field_name('type') != item):
            return False
        kind = bindings.reference(item, owner, method, raw, codec, aliases)
        if bindings.resolve(kind) != target:
            return False
        seen_type = True
    return seen_type


def static_ref_type_position_shadow(method, invocation, spelling, raw, codec, bindings, owner, aliases, reference):
    """Only known type roles and static receiver uses; require a direct explicit ref/out local."""
    if (method.type not in ('method_declaration', 'property_declaration') or method.has_error or invocation.has_error or
            not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', spelling) or bindings.static_imports(method)):
        return False
    target = bindings.resolve(reference)
    if target not in bindings.classes or target in bindings.external_types:
        return False
    args = invocation.child_by_field_name('arguments')
    rows = [c for c in args.named_children if c.type != 'comment'] if args else []
    refs = []
    for row in rows:
        parts = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or row.child_by_field_name('name') or not parts:
            return False
        if len(parts) == 2 and parts[0].type in ('ref', 'out') and parts[1].type == 'identifier':
            refs.append((parts[0].type, parts[1]))
        elif len(parts) != 1:
            return False
    if not refs:
        return False
    # A local must be declared directly before the call in its own block.
    # No field/property, captured variable or ref readonly storage.
    current = invocation.parent
    block = None
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                            'query_expression', 'switch_section', 'for_statement', 'foreach_statement',
                            'using_statement', 'catch_clause', 'labeled_statement'):
            return False
        if block is None and current.type == 'block':
            block = current
        current = current.parent
    if current != method or not block:
        return False
    for mode, operand in refs:
        name = raw[operand.start_byte:operand.end_byte].decode(codec).removeprefix('@')
        entry = bindings.local_declarations(block, raw, codec).get(name)
        if not entry:
            return False
        statement, declaration, variables, variable = entry
        kind = declaration.child_by_field_name('type')
        n = variable.child_by_field_name('name')
        if (statement.end_byte > invocation.start_byte or len(variables) != 1 or
                not kind or kind.type == 'implicit_type' or
                any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children) or
                mode == 'ref' and not any(c != n and c.type != 'comment' for c in variable.named_children)):
            return False
        value = bindings.value_type(kind, raw, codec, owner, method, aliases)
        ident = bindings.resolve((owner, value[1:])) if value and value.startswith('@global::') else None
        if ident not in bindings.classes and bindings.kinds.get(ident) != 'enum':
            return False
    locals_, scoped = local_names(method, raw, codec), anonymous_shadows(invocation, method, raw, codec)
    if locals_ is None or scoped is None or spelling in locals_ or spelling in scoped:
        return False
    pending, seen_type = [method], False
    while pending:
        item = pending.pop()
        pending.extend(item.named_children)
        if item.type not in ('identifier', 'implicit_parameter') or raw[item.start_byte:item.end_byte].decode(codec).removeprefix('@') != spelling:
            continue
        parent = item.parent
        if item.type != 'identifier' or raw[item.start_byte:item.end_byte].decode(codec) != spelling:
            return False
        if parent.type == 'member_access_expression' and (parent.child_by_field_name('expression') == item or
                                                         parent.child_by_field_name('name') == item):
            continue
        kind = item
        if parent.type == 'qualified_name' and parent.child_by_field_name('qualifier') == item:
            kind = parent
            parent = parent.parent
        if not ((parent.type in ('parameter','variable_declaration','object_creation_expression','catch_declaration') and
                 parent.child_by_field_name('type') == kind) or
                (parent.type == 'property_declaration' and parent.child_by_field_name('type') == kind)):
            return False
        resolved = bindings.resolve(bindings.reference(kind, owner, method, raw, codec, aliases))
        if resolved != target and not (resolved and resolved.startswith(target + '+')):
            return False
        seen_type = True
    return seen_type


@lru_cache(maxsize=4096)
def local_scope_ranges(method, raw, codec, excluded_query=None):
    """Index possible local shadows once; simple block declarations have ranges.

    A None value denotes an opaque/whole-body blocker. It deliberately keeps
    the previous conservative behavior for parameters, patterns, loops,
    query scopes, local functions and unsupported declaration forms.
    """
    scopes, pending = {}, [method]

    def add(name, block=None):
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if block is None:
            scopes[spelling] = None
        elif spelling not in scopes:
            scopes[spelling] = [(block.start_byte, block.end_byte)]
        elif scopes[spelling] is not None:
            scopes[spelling].append((block.start_byte, block.end_byte))

    while pending:
        node = pending.pop()
        if node == excluded_query:
            continue  # Only used for the initial, pre-range-variable from source.
        if node != method and node.type in ('lambda_expression', 'anonymous_method_expression'):
            continue
        if node.type == 'implicit_parameter':
            add(node)
            continue
        if node.type == 'parameter_list' and any(c.type == 'params' for c in node.children):
            name = node.child_by_field_name('name')
            if name:
                add(name)
        if node.type in ('query_expression', 'recursive_pattern', 'var_pattern',
                         'tuple_pattern', 'single_variable_designation'):
            scoped = [node]
            while scoped:
                part = scoped.pop()
                if part.type in ('identifier', 'implicit_parameter'):
                    add(part)
                scoped.extend(part.named_children)
            continue
        if node.type in ('parameter', 'variable_declarator', 'type_parameter', 'catch_declaration',
                         'declaration_expression', 'declaration_pattern', 'local_function_statement',
                         'foreach_statement'):
            name = node.child_by_field_name('left' if node.type == 'foreach_statement' else 'name')
            if node.type == 'foreach_statement' and (not name or name.type != 'identifier'):
                return None
            if name:
                block = None
                if node.type == 'variable_declarator' and node.parent and node.parent.type == 'variable_declaration':
                    statement = node.parent.parent
                    if (statement and statement.type == 'local_declaration_statement' and
                            statement.parent and statement.parent.type == 'block'):
                        block = statement.parent
                add(name, block)
        if node != method and node.type == 'local_function_statement':
            continue
        pending.extend(node.named_children)
    return {name: tuple(ranges) if ranges is not None else None for name, ranges in scopes.items()}


@scope_cache
def local_names(method, raw, codec):
    """Collect names that can shadow an instance member anywhere in the body."""
    ranges = local_scope_ranges(method, raw, codec)
    return set(ranges) if ranges is not None else None


def disjoint_local_shadow(method, node, spelling, raw, codec):
    """True only when every same-name blocker is a simple disjoint block local."""
    scopes = local_scope_ranges(method, raw, codec)
    ranges = scopes.get(spelling) if scopes else None
    return bool(ranges and all(not (begin <= node.start_byte < end) for begin, end in ranges))


@scope_cache
def anonymous_parent_shadows(current, method, raw, codec):
    """Cache identical parent paths without sharing mutable shadow sets."""
    names = set()
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression'):
            scoped = local_names(current, raw, codec)
            if scoped is None:
                return None
            names.update(scoped)
        current = current.parent
    return names


def anonymous_shadows(node, method, raw, codec):
    """Collect declarations in the anonymous functions enclosing this expression."""
    return anonymous_parent_shadows(node.parent, method, raw, codec)


@scope_cache
def enclosing_shadows(method, raw, codec):
    """Collect names in enclosing member and local-function scopes."""
    names, current = set(), method.parent
    while current and current.type not in ('class_declaration', 'struct_declaration',
                                           'record_declaration', 'interface_declaration'):
        if current.type == 'compilation_unit':
            names.add('args')
            pending = [c for c in current.named_children if c.type == 'global_statement']
            while pending:
                node = pending.pop()
                if node.type in ('local_function_statement', 'lambda_expression', 'anonymous_method_expression'):
                    if node.type == 'local_function_statement':
                        name = node.child_by_field_name('name')
                        if name:
                            names.add(raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))
                    continue
                if node.type in ('variable_declarator', 'declaration_expression', 'declaration_pattern'):
                    name = node.child_by_field_name('name')
                    if name:
                        names.add(raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))
                if node.type in ('query_expression', 'recursive_pattern', 'var_pattern', 'tuple_pattern',
                                 'single_variable_designation'):
                    parts = [node]
                    while parts:
                        part = parts.pop()
                        if part.type == 'identifier':
                            names.add(raw[part.start_byte:part.end_byte].decode(codec).removeprefix('@'))
                        parts.extend(part.named_children)
                    continue
                pending.extend(node.named_children)
        if current.type in ('method_declaration', 'constructor_declaration', 'local_function_statement',
                            'property_declaration', 'indexer_declaration'):
            scoped = local_names(current, raw, codec)
            if scoped is None:
                return None
            names.update(scoped)
            if current.type in ('property_declaration', 'indexer_declaration'):
                names.add('value')
        current = current.parent
    return names


@lru_cache(maxsize=4096)
def static_scope(method, raw, codec):
    # Instance field and auto-property initializers cannot reference this or
    # other instance members either; only their static context is supported.
    if method.type == 'variable_declarator' and method.parent.type == 'variable_declaration' and (
            method.parent.parent.type == 'field_declaration'):
        return True
    if method.type == 'property_declaration':
        value = method.child_by_field_name('value')
        if value and value.type != 'arrow_expression_clause':
            return True
    current = method
    while current and current.type not in ('class_declaration', 'struct_declaration',
                                           'record_declaration', 'interface_declaration'):
        if current.type in ('method_declaration', 'constructor_declaration', 'local_function_statement',
                            'property_declaration', 'indexer_declaration', 'event_declaration',
                            'conversion_operator_declaration') and any(
                c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                for c in current.named_children):
            return True
        current = current.parent
    return False


def scope_shadows(scope, name, raw, codec):
    """Return whether a simple loop, using or catch header declares the name."""
    body = scope.child_by_field_name('body')
    pending = [c for c in scope.named_children if c != body]
    while pending:
        node = pending.pop()
        if node.type in ('declaration_expression', 'declaration_pattern', 'recursive_pattern',
                         'var_pattern', 'tuple_pattern', 'single_variable_designation'):
            return None
        if node.type in ('variable_declarator', 'catch_declaration'):
            identifier = node.child_by_field_name('name')
            if identifier and raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@') == name:
                return True
        pending.extend(node.named_children)
    return False


def clear_scope_caches():
    for function in (possible_shadows, local_names, local_scope_ranges, enclosing_shadows, anonymous_parent_shadows, static_scope):
        function.cache_clear()


class ReceiverBindings:
    def __init__(self, types, implicit_collections=False, external_types=None):
        self.types = set(types)
        self.external_types = external_types or {}
        self.block_locals = {}
        self.block_pattern_guards = {}
        self.assigned_pattern_receivers = set()
        self.block_out_locals = {}
        self.block_deconstruction_locals = {}
        self.inferred_out_values = {}
        self.extension_bindings = None
        self.generic_result_cache = {}
        self.grouped_linq_cache = {}
        self.alias_receiver_depth = 0
        self.proven_nominal_arguments = {}
        self.proven_inherited_scalar_results = set()
        self.proven_constrained_action_calls = {}
        self.final_type_resolutions = None
        self.file_type_references = None
        self.field_delegate_bindings = {}
        self.contextual_parameters = {}
        self.attribute_action_parameters = {}
        self.contextual_event_parameters = {}
        self.qualified_types = {}
        for name in self.types:
            if '`' not in name and not name.startswith('file:'):
                self.qualified_types.setdefault(name.replace('+', '.'), set()).add(name)
        self.simple_type_names = {name.rsplit('.', 1)[-1].rsplit('+', 1)[-1].split('`')[0] for name in self.types}
        self.nested_names = {(name.rsplit('+', 1)[0], name.rsplit('+', 1)[1].split('`')[0])
                             for name in self.types if '+' in name}
        self.accessible_nested = set()
        self.protected_nested = set()
        self.protected_nested_checks = set()
        self.members = {}
        self.scalar_members = {}
        self.set_only_enum_properties = {}
        self.scalar_element_members = {}
        self.method_returns = {}
        self.bound_method_returns = {}
        self.inherited_method_returns = set()
        self.static_sequence_returns = {}
        self.source_zero_sequence_returns = {}
        self.grouped_source_returns = {}
        self.protected_virtual_list_returns = set()
        self.scalar_result_methods = {}
        self.nominal_result_methods = {}
        self.named_tuple_list_methods = {}
        self.named_tuple_member_names = set()
        self.own_external_nominal_returns = {}
        self.external_class_result_methods = {}
        self.closed_dictionary_result_methods = {}
        self.closed_dictionary_result_names = set()
        self.same_owner_static_nominal_methods = {}
        self.same_owner_static_external_methods = {}
        self.nominal_result_names = set()
        self.static_scalar_result_methods = {}
        self.callback_parameters = {}
        self.callback_parameter_groups = {}
        self.callback_exact_arity_groups = {}
        self.protected_required_source_overrides = {}
        self.source_copy_constructors = {}
        self.public_callback_parameters = set()
        self.source_extension_names = set()
        self.source_extension_inventory_complete = True
        self.source_action_methods = {}
        self.source_slot_callback_methods = {}
        self.proven_source_slot_callback_calls = {}
        self.source_out_methods = {}
        self.generic_source_methods = {}
        self.unconstrained_nested_types = set()
        self.source_indexers = {}
        self.public_members = set()
        self.instance_members = set()
        self.writable_members = set()
        self.mutable_instance_fields = {}
        self.writable_nominal_struct_members = {}
        self.public_writable_members = set()
        self.assembly_instance_readable = set()
        self.assembly_instance_writable = set()
        self.protected_instance_readable = set()
        self.protected_instance_writable = set()
        self.static_readable = set()
        self.static_member_types = {}
        self.static_writable = set()
        self.assembly_static_readable = set()
        self.assembly_static_writable = set()
        self.base_types = set()
        self.classes = set()
        self.require_source_overload = set()
        self.public_default_constructors = set()
        self.abstract_types = set()
        self.bases = {}
        self.global_aliases = {}
        self.global_namespaces = set()
        self.global_static_scopes = set()
        self.namespace_imports = {}
        self.scoped_types = {}
        self.type_parameters = {}
        self.class_interface_constraints = {}
        self.recursive_class_constraints = {}
        self.type_bases = {}
        self.incomplete_type_bases = set()
        self.user_conversions = set()
        self.namespaces = set()
        for name in self.types | self.external_types.keys():
            if name.startswith('file:'):
                continue
            namespace = name.split('+', 1)[0].rpartition('.')[0]
            while namespace:
                self.namespaces.add(namespace)
                namespace = namespace.rpartition('.')[0]
        self.global_static_import = False
        self.static_scopes = {}
        self.kinds = {}
        self.enum_members = {}
        self.nested_enum_members = {}
        self.implicit_collections = implicit_collections
        self.global_collections = False
        self.global_var_alias = False
        self.collection_scopes = set()
        self.linq_scopes = set()
        self.global_linq = False
        self.linq_methods = set()

    def global_imports(self, tree, raw, codec):
        for node in tree.root_node.named_children:
            if node.type == 'using_directive':
                spelling = raw[node.start_byte:node.end_byte].decode(codec)
                if re.match(r'global\s+using\s+static\b', spelling):
                    self.global_static_import = True
                    imported = re.fullmatch(r'global\s+using\s+static\s+((?:global::)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
                    if imported:
                        self.global_static_scopes.add(('', imported[1]))
                if re.fullmatch(r'global\s+using\s+(?:global::)?System\.Collections\.Generic\s*;', spelling):
                    self.global_collections = True
                if re.fullmatch(r'global\s+using\s+(?:global::)?System\.Linq\s*;', spelling):
                    self.global_linq = True
                imported = re.fullmatch(r'global\s+using\s+(?:global::)?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
                if imported:
                    self.global_namespaces.add(imported[1])
                alias = re.fullmatch(r'global\s+using\s+(@?\w+)\s*=\s*(global::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
                if alias:
                    self.global_aliases[alias[1].removeprefix('@')] = alias[2]
                if re.match(r'global\s+using\s+@?var\s*=', spelling):
                    self.global_var_alias = True

    def namespace_at(self, scope, root, offset, raw, codec):
        namespaces, current = [], scope
        while current:
            if current.type == 'namespace_declaration':
                name = current.child_by_field_name('name')
                namespaces.append(raw[name.start_byte:name.end_byte].decode(codec))
            current = current.parent
        if scope == root:
            namespace = next((c for c in root.named_children if c.type == 'file_scoped_namespace_declaration'), None)
            if namespace and offset > namespace.start_byte:
                name = namespace.child_by_field_name('name')
                namespaces.append(raw[name.start_byte:name.end_byte].decode(codec))
        return '.'.join(reversed(namespaces))

    def nested_same_name_alias(self, scope, namespace, name, aliases):
        """Resolve e.g. namespace N { using Match = Match; } via outer imports.

        RHS lookup excludes the alias declaration's own using directives.
        Only an unambiguous source/external type or known namespace is used.
        """
        if name in self.global_aliases or self.global_static_scopes:
            return None
        imports = {'': set(self.global_namespaces)}
        current = scope.parent
        while current:
            if name in aliases.get(current.id, {}) or self.static_scopes.get(current.id):
                return None
            for level, imported in self.namespace_imports.get(current.id, ()):
                imports.setdefault(level, set()).add(imported)
            current = current.parent

        def matches(qualified):
            found = set()
            if qualified in self.types and not qualified.startswith('file:'):
                found.add('global::' + qualified)
            if qualified in self.external_types:
                found.add('external::' + qualified)
            if qualified in self.namespaces:
                found.add('global::' + qualified)
            return found

        while True:
            found = matches((namespace + '.' if namespace else '') + name)
            if found:
                return next(iter(found)) if len(found) == 1 else None
            for imported in imports.get(namespace, ()):
                prefix = namespace
                while prefix and prefix + '.' + imported not in self.namespaces:
                    prefix = prefix.rpartition('.')[0]
                resolved = (prefix + '.' if prefix else '') + imported
                if resolved not in self.namespaces:
                    return None
                found.update(matches(resolved + '.' + name))
            if found:
                return next(iter(found)) if len(found) == 1 else None
            if not namespace:
                return None
            namespace = namespace.rpartition('.')[0]

    def enable_final_type_cache(self):
        """Enable memoization only once all type declarations/bases are collected.

        Resolution depends on the fixed source and external type catalog. The
        per-file syntax-reference cache is cleared with aliases; contextual
        receiver values and member bindings remain uncached.
        """
        self.final_type_resolutions = {}
        self.file_type_references = {}

    def aliases(self, tree, raw, codec):
        aliases, pending = {}, [tree.root_node]
        if self.file_type_references is not None:
            self.file_type_references.clear()
        self.block_locals = {}
        if hasattr(self, "external_foreach_cache"):
            self.external_foreach_cache.clear()
        if hasattr(self, "external_explicit_foreach_cache"):
            self.external_explicit_foreach_cache.clear()
        if hasattr(self, "external_scalar_expression_cache"):
            self.external_scalar_expression_cache.clear()
        self.block_pattern_guards = {}
        self.assigned_pattern_receivers.clear()
        self.block_out_locals = {}
        self.block_deconstruction_locals = {}
        self.inferred_out_values = {}
        self.generic_result_cache = {}
        self.grouped_linq_cache = {}
        self.proven_nominal_arguments = {}
        self.proven_constrained_action_calls = {}
        self.proven_source_slot_callback_calls = {}
        self.field_delegate_bindings = {}
        self.contextual_parameters = {}
        self.attribute_action_parameters = {}
        self.contextual_event_parameters = {}
        self.collection_scopes = set()
        self.linq_scopes = set()
        self.static_scopes = {}
        self.namespace_imports = {}
        self.scoped_types = {}
        while pending:
            scope = pending.pop()
            for node in scope.named_children:
                if node.type in ('namespace_declaration', 'file_scoped_namespace_declaration', 'declaration_list'):
                    pending.append(node)
                    continue
                if node.type != 'using_directive':
                    continue
                spelling = raw[node.start_byte:node.end_byte].decode(codec)
                imported = re.fullmatch(r'using\s+static\s+((?:global::)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
                if imported:
                    namespace = self.namespace_at(scope, tree.root_node, node.start_byte, raw, codec)
                    self.static_scopes.setdefault(scope.id, []).append((namespace + '.<scope>' if namespace else '', imported[1]))
                imported_namespace = re.fullmatch(
                    r'using\s+(?:global::)?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
                if imported_namespace:
                    namespace = self.namespace_at(scope, tree.root_node, node.start_byte, raw, codec)
                    self.namespace_imports.setdefault(scope.id, []).append((namespace, imported_namespace[1]))
                if re.fullmatch(r'(?:global\s+)?using\s+(?:global::)?System\.Collections\.Generic\s*;', spelling):
                    self.collection_scopes.add(scope.id)
                if re.fullmatch(r'(?:global\s+)?using\s+(?:global::)?System\.Linq\s*;', spelling):
                    self.linq_scopes.add(scope.id)
                alias = re.match(r'(?:global\s+)?using\s+(@?\w+)\s*=', spelling)
                if not alias:
                    continue
                name = alias[1].removeprefix('@')
                match = re.fullmatch(r'(?:global\s+)?using\s+(@?\w+)\s*=\s*(global::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
                if not match:
                    match = re.fullmatch(r'(?:global\s+)?using\s+(@?\w+)\s*=\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;', spelling)
                value = match[2] if match else None
                if value and not value.startswith('global::'):
                    namespace = self.namespace_at(scope, tree.root_node, node.start_byte, raw, codec)
                    if namespace and value == name:
                        value = self.nested_same_name_alias(scope, namespace, name, aliases)
                    else:
                        value = 'global::' + (namespace + '.' if namespace else '') + value
                local = aliases.setdefault(scope.id, {})
                local[name] = value if name not in local else None
                if re.match(r'global\s+using\b', spelling):
                    self.global_aliases[name] = value if name not in self.global_aliases or self.global_aliases[name] == value else None
        return aliases

    def static_imports(self, node):
        imports = list(self.global_static_scopes)
        while node:
            imports.extend(self.static_scopes.get(node.id, ()))
            node = node.parent
        return tuple(imports)

    def scoped_type(self, spelling, owner, context, arity=0, external=False):
        key = spelling, owner, context.id, arity, external
        if key not in self.scoped_types:
            self.scoped_types[key] = self.find_scoped_type(spelling, owner, context, arity, external)
        return self.scoped_types[key]

    def find_scoped_type(self, spelling, owner, context, arity, external):
        """Resolve source types in lexical namespace and using scopes."""
        suffix = chr(96) + str(arity) if arity else ''
        name = spelling + suffix
        if spelling.startswith('global::'):
            candidates = {spelling.removeprefix('global::') + suffix}
            return next(iter(candidates)) if candidates <= (self.external_types.keys() if external else self.types) else None
        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', spelling):
            return None
        enclosing = owner.split('+', 1)[0]
        namespace = enclosing.rpartition('.')[0]
        scope_ids, current = set(), context
        while current:
            scope_ids.add(current.id)
            current = current.parent
        imports = {}
        for scope_id in scope_ids:
            for scope_namespace, imported in self.namespace_imports.get(scope_id, ()):
                imports.setdefault(scope_namespace, set()).add(imported)
        imports.setdefault('', set()).update(self.global_namespaces)

        def matches(prefix):
            key = (prefix + '.' if prefix else '') + name
            if external:
                return {key} if key in self.external_types else set()
            if arity:
                return {key} if key in self.types else set()
            return self.qualified_types.get(key, set())

        while namespace:
            direct = matches(namespace)
            if direct:
                return self.visible_type(direct, owner)
            found = set()
            for imported in imports.get(namespace, ()):
                prefix = namespace
                while prefix and prefix + '.' + imported not in self.namespaces:
                    prefix = prefix.rpartition('.')[0]
                resolved = (prefix + '.' if prefix else '') + imported
                found.update(matches(resolved))
            if found:
                return self.visible_type(found, owner)
            namespace = namespace.rpartition('.')[0]
        direct = matches('')
        if direct:
            return self.visible_type(direct, owner)
        found = set()
        for imported in imports.get('', ()):
            found.update(matches(imported))
        return self.visible_type(found, owner)

    def constructed_reference(self, node, owner, context, raw, codec, aliases):
        name = node if node.type == 'generic_name' else node.child_by_field_name('name')
        if not name or name.type != 'generic_name':
            return None
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        arguments = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        if not identifier or not arguments:
            return None
        prefix = raw[node.start_byte:name.start_byte].decode(codec)
        spelling = prefix + raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
        if prefix and not prefix.endswith('.'):
            return None
        parts = [c for c in arguments.named_children if c.type != 'comment']
        definition = self.scoped_type(spelling.removesuffix('.'), owner, context, len(parts))
        if not definition or '+' in definition or not parts:
            return None
        values = []
        for part in parts:
            if part.type == 'predefined_type':
                values.append('#' + raw[part.start_byte:part.end_byte].decode(codec))
                continue
            reference = (scalar_tuple_reference(part, owner, raw, codec, allow_named_types=True)
                         if part.type == 'tuple_type' else self.reference(part, owner, context, raw, codec, aliases))
            if not reference:
                return None
            value = reference[1]
            if value.startswith(('!', 'global::', 'external::')) or (
                    value.startswith('tuple::<') and scalar_or_tuple_slot(value)):
                values.append(value)
            else:
                resolved = self.resolve(reference)
                if not resolved:
                    return None
                values.append('global::' + resolved.replace('+', '.'))
        return owner, 'global::' + definition + '<' + ','.join(values) + '>'

    def substitute(self, receiver, reference):
        if not receiver or not reference or '!' not in reference[1]:
            return reference
        parts = generic_parts(receiver[1])
        definition = self.resolve(receiver)
        parameters = self.type_parameters.get(definition, ())
        if not parts or len(parameters) != len(parts[1]):
            return None
        values = dict(zip(parameters, parts[1]))
        missing = False

        def replace(match):
            nonlocal missing
            value = values.get(match[1])
            if value is None:
                missing = True
            return value or match[0]

        spelling = re.sub(r'!([A-Za-z_]\w*)', replace, reference[1])
        return None if missing else (receiver[0], spelling)

    def external_nullable_underlying(self, value):
        """Return the exact external value type of a verified closed Nullable<T>."""
        parts = generic_parts(value) if value else None
        name = 'System.Nullable' + chr(96) + '1'
        if not parts or parts[0] != '@external::' + name or len(parts[1]) != 1:
            return None
        underlying = parts[1][0]
        if not underlying.startswith('external::'):
            return None
        info, element = self.external_types.get(name), self.external_types.get(underlying[10:])
        if (not info or info[0] != 'struct' or info[1][:1] != ('System.ValueType',) or name in self.types or
                not element or element[0] != 'struct' or element[1][:1] not in (('System.ValueType',), ('System.Enum',)) or
                underlying[10:] in self.types or underlying[10:] == name):
            return None
        return '@' + underlying

    def reference(self, node, owner, context, raw, codec, aliases):
        if self.file_type_references is None or node is None or context is None:
            return self._reference(node, owner, context, raw, codec, aliases)
        key = (node.id, owner, context.id)
        if key not in self.file_type_references:
            if len(self.file_type_references) >= 65536:
                self.file_type_references.clear()
            self.file_type_references[key] = self._reference(node, owner, context, raw, codec, aliases)
        return self.file_type_references[key]

    def _reference(self, node, owner, context, raw, codec, aliases):
        if node and node.type == 'tuple_type':
            return scalar_tuple_reference(node, owner, raw, codec)
        if node and node.type == 'predefined_type':
            from csharp_method_candidates import SCALAR_TYPES
            spelling = raw[node.start_byte:node.end_byte].decode(codec)
            return (owner, '#' + spelling) if spelling in SCALAR_TYPES or spelling == 'object' else None
        if node and node.type == 'nullable_type':
            from csharp_method_candidates import SCALAR_TYPES
            underlying = node.child_by_field_name('type')
            if underlying and underlying.type == 'predefined_type':
                spelling = raw[underlying.start_byte:underlying.end_byte].decode(codec)
                if spelling in ('string', 'object'):
                    return owner, '#' + spelling
                if spelling in SCALAR_TYPES - {'string'}:
                    return owner, '#' + spelling + '?'
            elif underlying and underlying.type != 'nullable_type':
                reference = self.reference(underlying, owner, context, raw, codec, aliases)
                if reference and '!' not in reference[1]:
                    target = self.resolve(reference)
                    if reference[1].endswith('[]') or self.kinds.get(target) in ('class', 'interface', 'record'):
                        return reference
                value = self.value_type(underlying, raw, codec, owner, context, aliases)
                if value and value.startswith('@external::'):
                    if self.reference_type(value):
                        return owner, value[1:]
                    nullable = '@external::System.Nullable' + chr(96) + '1<' + value[1:] + '>'
                    if self.external_nullable_underlying(nullable):
                        return owner, nullable[1:]
            return None
        if node and node.type in ('generic_name', 'qualified_name'):
            constructed = self.constructed_reference(node, owner, context, raw, codec, aliases)
            if constructed:
                return constructed
            name = node if node.type == 'generic_name' else node.child_by_field_name('name')
            if name and name.type == 'generic_name':
                identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
                arguments = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
                spelling = raw[identifier.start_byte:identifier.end_byte].decode(codec) if identifier else ''
                if spelling == 'KeyValuePair' and 'KeyValuePair' not in self.simple_type_names and arguments:
                    parts = [c for c in arguments.named_children if c.type != 'comment']
                    nominal = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
                    qualifier = raw[node.start_byte:identifier.start_byte].decode(codec) + spelling
                    if (len(parts) == 2 and all(c.type in ('predefined_type', 'tuple_type') for c in parts) and
                            self.scoped_type(qualifier, owner, context, 2, external=True) == nominal):
                        values = [self.reference(c, owner, context, raw, codec, aliases) for c in parts]
                        if all(value and scalar_or_tuple_slot(value[1]) for value in values):
                            return owner, 'external::' + nominal + '<' + ','.join(value[1] for value in values) + '>'
                if spelling == 'ConcurrentDictionary' and spelling not in self.simple_type_names:
                    value = self.external_value_type(node, raw, codec, owner, context, aliases)
                    if value and value.startswith('@external::System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2<'):
                        return owner, value[1:]
                if spelling == 'IEnumerator' and spelling not in self.simple_type_names:
                    value = self.external_value_type(node, raw, codec, owner, context, aliases)
                    enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
                    parts = generic_parts(value) if value else None
                    if (parts and parts[0] == '@external::' + enumerator and len(parts[1]) == 1 and
                            parts[1][0].startswith('global::') and self.exact_pair_slot(owner, parts[1][0])):
                        return owner, value[1:]
                if spelling == 'ConcurrentBag' and spelling not in self.simple_type_names:
                    value = self.external_value_type(node, raw, codec, owner, context, aliases, allow_open=True)
                    if value and value.startswith('@external::System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1<'):
                        return owner, value[1:]
                prefix = raw[node.start_byte:name.start_byte].decode(codec)
                arities = {'List': 1, 'IList': 1, 'IReadOnlyList': 1, 'Dictionary': 2,
                           'IDictionary': 2, 'IReadOnlyDictionary': 2}
                if spelling not in arities or not arguments or len(arguments.named_children) != arities[spelling]:
                    return None
                if prefix not in ('', 'global::System.Collections.Generic.'):
                    return None
                current, imported = context, self.implicit_collections or self.global_collections
                while current:
                    if any(c.type == 'type_parameter_list' for c in current.named_children):
                        return None
                    if not prefix and spelling in aliases.get(current.id, {}):
                        return None
                    imported = imported or current.id in self.collection_scopes
                    current = current.parent
                if not prefix and (not imported or spelling in self.simple_type_names):
                    return None
                reference = self.reference(arguments.named_children[-1], owner, context, raw, codec, aliases)
                suffix = '[key]' if arities[spelling] == 2 else '[]'
                return (reference[0], reference[1] + suffix) if reference else None
        if node and node.type == 'array_type':
            rank = node.child_by_field_name('rank')
            element = node.child_by_field_name('type')
            if not rank or raw[rank.start_byte:rank.end_byte].decode(codec) != '[]' or not element or element.type == 'array_type':
                return None
            reference = self.reference(element, owner, context, raw, codec, aliases)
            if not reference and element.type == 'predefined_type' and raw[element.start_byte:element.end_byte].decode(codec) == 'byte':
                reference = owner, '#byte'
            return (reference[0], reference[1] + '[]') if reference else None
        if not node or node.type not in ('identifier', 'qualified_name', 'alias_qualified_name', 'member_access_expression'):
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec)
        if GLOBAL_TYPE.fullmatch(spelling):
            return owner, spelling
        qualified = re.fullmatch(r'([A-Za-z_]\w*)(?:::|\.)([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)', spelling)
        if not (SIMPLE_TYPE.fullmatch(spelling) or qualified):
            return None
        if SIMPLE_TYPE.fullmatch(spelling):
            current = context
            while current:
                parameters = next((c for c in current.named_children if c.type == 'type_parameter_list'), None)
                if parameters and any(raw[c.start_byte:c.end_byte].decode(codec).removeprefix('@') == spelling
                                      for p in parameters.named_children
                                      if (c := p.child_by_field_name('name'))):
                    if current.type in ('class_declaration', 'struct_declaration', 'record_declaration',
                                        'interface_declaration') and '+' not in owner:
                        return owner, '!' + spelling
                    return None
                current = current.parent
        current = context
        alias_name = qualified[1] if qualified else spelling
        alias = None
        while current:
            if alias is None and alias_name in aliases.get(current.id, {}):
                alias = (aliases[current.id][alias_name],)
            current = current.parent
        if alias is not None:
            return (owner, alias[0] + ('.' + qualified[2] if qualified else '')) if alias[0] else None
        simple = SIMPLE_TYPE.fullmatch(spelling)
        if (simple or qualified and '::' not in spelling) and not owner.startswith('file:'):
            direct = self.resolve((owner, spelling))
            if simple and direct and '+' in direct:
                return owner, spelling
            resolved = self.scoped_type(spelling, owner, context)
            if resolved and resolved != direct:
                return owner, 'global::' + resolved.replace('+', '.')
        if self.external_types:
            external = self.scoped_type(spelling, owner, context, external=True)
            if external and not self.resolve((owner, spelling)):
                return owner, 'external::' + external
        return owner, spelling

    def resolve(self, reference, base=False):
        if self.final_type_resolutions is None or not reference:
            return self._resolve(reference, base)
        key = (tuple(reference), base)
        if key not in self.final_type_resolutions:
            if len(self.final_type_resolutions) >= 65536:
                self.final_type_resolutions.clear()
            self.final_type_resolutions[key] = self._resolve(reference, base)
        return self.final_type_resolutions[key]

    def _resolve(self, reference, base=False):
        if not reference:
            return None
        owner, spelling = reference
        constructed = generic_parts(spelling)
        if constructed:
            definition = constructed[0].removeprefix('global::')
            return definition if definition in self.types else None
        absolute = GLOBAL_TYPE.fullmatch(spelling)
        qualified = re.fullmatch(r'([A-Za-z_]\w*)(?:::|\.)([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)', spelling)
        if not absolute and qualified:
            alias = self.global_aliases.get(qualified[1])
            if not alias:
                if '::' in spelling:
                    return None
                target = self.resolve((owner, qualified[1]), base=base)
                if not target:
                    namespace = owner.rpartition('.')[0]
                    for prefix in ((namespace + '.') if namespace else '', ''):
                        matches = self.qualified_types.get(prefix + spelling, set())
                        if matches:
                            return self.visible_type(matches, owner)
                    return None
                for part in qualified[2].split('.'):
                    target = target + '+' + part if target else None
                    if target not in self.types or not self.nested_type_visible(target, owner):
                        return None
                return target
            spelling = alias + '.' + qualified[2]
            absolute = GLOBAL_TYPE.fullmatch(spelling)
        if not absolute and spelling in self.global_aliases:
            spelling = self.global_aliases[spelling]
            if not spelling:
                return None
            absolute = GLOBAL_TYPE.fullmatch(spelling)
        if absolute:
            return self.visible_type(self.qualified_types.get(absolute.group(1), set()), owner)
        else:
            scope = owner
            while scope:
                nested = scope + '+' + spelling
                if nested in self.types:
                    return nested
                if scope in self.base_types and not base:
                    current, seen = scope, set()
                    while current in self.base_types:
                        if current in seen:
                            return None
                        if (current, spelling) in self.nested_names:
                            nested = current + '+' + spelling
                            return nested if (current != scope and current in self.classes and
                                              (nested in self.accessible_nested or nested in self.protected_nested) and
                                              self.nested_type_visible(nested, scope)) else None
                        seen.add(current)
                        reference = self.bases.get(current)
                        parent = self.resolve(reference, base=True)
                        if not parent:
                            if self.external_nested_type_absent(reference, spelling):
                                break
                            return None
                        current = parent
                        if self.kinds.get(current) == 'interface':
                            break
                    if (current, spelling) in self.nested_names:
                        nested = current + '+' + spelling
                        return nested if (current != scope and current in self.classes and
                                          (nested in self.accessible_nested or nested in self.protected_nested) and
                                          self.nested_type_visible(nested, scope)) else None
                if (scope, spelling) in self.nested_names:
                    return None
                if '+' not in scope:
                    break
                scope = scope.rsplit('+', 1)[0]
            namespace = scope.rpartition('.')[0]
            target = (namespace + '.' if namespace else '') + spelling
        return target if target in self.types and '\x60' not in target and '+' not in target and not target.startswith('file:') else None

    def external_nested_type_absent(self, reference, name):
        """A complete external class path has no nested type with this name."""
        if not reference or not reference[1].startswith('external::'):
            return False
        parts = generic_parts(reference[1])
        current, arity = ((parts[0][10:], len(parts[1])) if parts else (reference[1][10:], 0))
        seen = set()
        while current and current not in seen:
            info = self.external_types.get(current)
            match = re.search(r'`(\d+)$', current)
            if (not info or current in self.types or info[0] != 'class' or len(info) <= 15 or
                    name in info[15] or (int(match.group(1)) if match else 0) != arity or len(seen) >= 64):
                return False
            seen.add(current)
            generic_base = info[7][0] if len(info) >= 8 and isinstance(info[7], (tuple, list)) and len(info[7]) == 2 else None
            if current == 'System.Object':
                return not info[1] and not generic_base
            if not info[1]:
                return False
            if info[1][0] is None:
                # A generic CLR base is encoded separately from the nominal
                # parent. Only a proved direct VAR substitution may continue
                # this nested-name absence search through its definition.
                if (not isinstance(generic_base, (tuple, list)) or len(generic_base) != 2 or
                        not isinstance(generic_base[0], str) or not isinstance(generic_base[1], (tuple, list)) or
                        not generic_base[1] or
                        not all(type(i) is int and 0 <= i < arity for i in generic_base[1])):
                    return False
                current, arity = generic_base[0], len(generic_base[1])
            elif generic_base:
                return False
            else:
                current, arity = info[1][0], 0
        return False

    def nested_type_visible(self, target, caller=None):
        if target in self.accessible_nested:
            return True
        parent = target.rsplit('+', 1)[0]
        if caller and (caller == parent or caller.startswith(parent + '+')):
            return True
        # A known source derived class may use a protected nested type
        # declared on its base. Do not broaden lexical nesting or accept
        # an opaque external base path. Guard recursive qualified-base
        # visibility lookups while proving the class ancestry.
        if target in self.protected_nested and caller and '+' not in caller and '+' not in parent:
            key = target, caller
            if key in self.protected_nested_checks:
                return False
            self.protected_nested_checks.add(key)
            try:
                return self.source_derives_from(caller, parent)
            finally:
                self.protected_nested_checks.remove(key)
        return False

    def visible_type(self, matches, caller=None):
        if len(matches) != 1:
            return None
        target = next(iter(matches))
        current = target
        while '+' in current:
            if not self.nested_type_visible(current, caller):
                return None
            current = current.rsplit('+', 1)[0]
        return target

    def add_member(self, owner, name, reference, public=False, readable_instance=False,
                   writable_instance=False, public_writable=False, static=False,
                   readable=False, writable=False, assembly_readable=False, assembly_writable=False,
                   protected_readable=False, protected_writable=False):
        key = owner, name
        self.members[key] = reference if key not in self.members and not static else None
        if static:
            self.static_member_types[key] = reference if key not in self.static_member_types else None
        if public:
            self.public_members.add(key)
        if readable_instance:
            self.instance_members.add(key)
        if writable_instance:
            self.writable_members.add(key)
        if public_writable:
            self.public_writable_members.add(key)
        if readable_instance:
            if assembly_readable:
                self.assembly_instance_readable.add(key)
            if protected_readable:
                self.protected_instance_readable.add(key)
        if writable_instance:
            if assembly_writable:
                self.assembly_instance_writable.add(key)
            if protected_writable:
                self.protected_instance_writable.add(key)
        if static:
            if readable:
                self.static_readable.add(key)
                if assembly_readable:
                    self.assembly_static_readable.add(key)
            if writable:
                self.static_writable.add(key)
                if assembly_writable:
                    self.assembly_static_writable.add(key)

    def source_derives_from(self, owner, parent):
        """Known class path, even when the declaring class has an external base."""
        seen = set()
        while owner in self.classes and owner not in seen:
            if owner == parent:
                return True
            seen.add(owner)
            owner = self.resolve(self.bases.get(owner), base=True)
        return False

    def instance_accessible(self, key, caller, receiver, write=False, base_access=False):
        declaring, _ = key
        members = self.writable_members if write else self.instance_members
        public = self.public_writable_members if write else self.public_members
        assembly = self.assembly_instance_writable if write else self.assembly_instance_readable
        protected = self.protected_instance_writable if write else self.protected_instance_readable
        if key not in members:
            return False
        return self.instance_visibility(declaring, caller, receiver, key in public,
                                        key in assembly, key in protected, base_access)

    def instance_visibility(self, declaring, caller, receiver, public, assembly, protected, base_access=False):
        # A private member is visible within the declaring type's lexical
        # body, including its nested types (but not sibling/containing types).
        if declaring == caller or (declaring and caller and caller.startswith(declaring + '+')) or public or assembly:
            return True
        # Protected access through an instance requires the receiver's static
        # type to be the accessing class or a subclass of it. Explicit base
        # access is permitted separately. All indexed declarations share the
        # same evaluated compilation (including private protected).
        return (protected and self.source_derives_from(caller, declaring) and
                (base_access or self.source_derives_from(receiver, caller)))

    def specialize(self, reference, declaring):
        pending, seen = [reference], set()
        while pending:
            current = pending.pop()
            if not current or current in seen:
                continue
            seen.add(current)
            owner = self.resolve(current)
            if owner == declaring:
                return current
            for base in self.type_bases.get(owner, ()):
                bound = self.substitute(current, base)
                if bound:
                    pending.append(bound)
        return None

    def bound_value(self, reference, owner, spelling):
        bound = self.substitute(self.specialize(reference, owner), (owner, spelling))
        if not bound:
            return None
        value = bound[1]
        if value.startswith('#'):
            return value[1:]
        if value.startswith('global::') and self.resolve(bound):
            return '@' + value
        if value.startswith('tuple::<') and scalar_or_tuple_slot(value):
            return '@' + value
        if value.startswith('external::'):
            parts = generic_parts(value[10:])
            name = parts[0] if parts else value[10:]
            if name in self.external_types and name not in self.types and '!' not in value:
                return '@' + value
        return None

    def scalar_member(self, owner, name, caller, static_only=None, receiver=None, base_access=False):
        """Read a scalar member only when its declaration and access are known."""
        receiver_owner = owner
        seen = set()
        while owner and owner not in seen:
            seen.add(owner)
            key = owner, name
            if key in self.scalar_members:
                member = self.scalar_members[key]
                if not member:
                    return None
                kind, static, readable, public, assembly, protected = member
                if not readable or static_only is not None and static != static_only:
                    return None
                if static:
                    # Protected static binding remains outside this pass.
                    if owner != caller and not public and not assembly:
                        return None
                elif not self.instance_visibility(owner, caller, receiver_owner, public, assembly,
                                                  protected, base_access):
                    return None
                if kind.startswith('!'):
                    if receiver is None and receiver_owner == caller and '`' not in caller:
                        receiver = (caller, 'global::' + caller.replace('+', '.'))
                    return self.bound_value(receiver, owner, kind)
                if (kind.startswith('@external::System.Collections.Generic.List' + chr(96) + '1<!') and
                        re.fullmatch(r'@external::System\.Collections\.Generic\.List' + chr(96) + r'1<![A-Za-z_]\w*>', kind)):
                    if receiver is None and receiver_owner == caller and '`' not in caller:
                        receiver = (caller, 'global::' + caller.replace('+', '.'))
                    return self.bound_value(receiver, owner, kind[1:])
                if kind.startswith('@external::System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1<') and '!' in kind:
                    if receiver is None and receiver_owner == caller and '`' not in caller:
                        receiver = (caller, 'global::' + caller.replace('+', '.'))
                    bound = self.substitute(self.specialize(receiver, owner), (owner, kind[1:]))
                    return '@' + bound[1] if bound and '!' not in bound[1] else None
                return kind
            if (owner, name) in self.nested_names or owner not in self.classes:
                return None
            owner = self.resolve(self.bases.get(owner), base=True)
        return None

    def exact_source_struct_assignment_target(self, node, method, caller, raw, codec, aliases, element):
        """A direct readable receiver and exact accessible mutable struct slot."""
        if (not node or node.type != 'member_access_expression' or not element.startswith('@external::') or
                self.external_types.get(element[11:], (None,))[0] != 'struct' or element[11:] in self.types):
            return False
        receiver, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier':
            return False
        root = self.receiver(receiver, method, caller, raw, codec, aliases)
        reference = self.receiver_reference(root, caller) if root and root[0] == 'type' else None
        if not reference:
            value = self.linq_source_member_value(receiver, method, caller, raw, codec, aliases)
            reference = (caller, value[1:]) if value and value.startswith('@global::') else None
        target = self.resolve(reference)
        if (target not in self.classes or self.type_parameters.get(target) or
                not self.conversion_safe([element])):
            return False
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        current, seen = target, set()
        while current in self.classes and current not in seen:
            seen.add(current)
            key = current, spelling
            if key in self.scalar_members:
                row = self.writable_nominal_struct_members.get(key)
                return bool(self.scalar_members[key] is not None and row and row[0] == element and
                            self.instance_visibility(current, caller, target, *row[1:]))
            if current in self.incomplete_type_bases or key in self.nested_names:
                return False
            current = self.resolve(self.bases.get(current), base=True)
        return False

    def declared_source_delegate_value(self, value, caller):
        """A non-generic source delegate declaration with verified lexical visibility."""
        if not value or not value.startswith('@global::') or any(c in value for c in ('!', '~', '<', '?')):
            return False
        target = self.resolve((caller, value[1:]))
        return bool(target and self.kinds.get(target) == 'delegate' and not self.type_parameters.get(target))

    def source_delegate_value_read(self, owner, name, static_context):
        """A readable source value of an exact declared source or CLR delegate type."""
        value = self.scalar_member(owner, name, owner, True if static_context else None)
        return self.external_delegate_value(value) or self.declared_source_delegate_value(value, owner)

    def qualified_source_delegate_value_receiver(self, receiver, name, method, caller, raw, codec, aliases):
        """Prove a readable instance delegate value on a statically known source receiver."""
        if receiver.type == 'this':
            if static_scope(method, raw, codec):
                return None
            root, target, reference = ('owner', caller), caller, None
        elif receiver.type == 'identifier':
            root = self.receiver(receiver, method, caller, raw, codec, aliases)
            reference = self.receiver_reference(root, caller) if root and root[0] == 'type' else None
            target = self.resolve(reference)
        else:
            return None
        if not target:
            return None
        value = self.scalar_member(target, name, caller, False, reference)
        return root if (self.external_delegate_value(value) or
                        self.declared_source_delegate_value(value, caller)) else None

    def external_delegate_value(self, value):
        if not value or not value.startswith('@external::'):
            return False
        parts = generic_parts(value)
        definition = (parts[0] if parts else value)[11:]
        info = self.external_types.get(definition)
        return bool(info and definition not in self.types and info[0] == 'class' and
                    info[1][:1] == ('System.MulticastDelegate',))

    def external_value_type(self, node, raw, codec, owner, context, aliases, allow_open=False):
        name = node if node.type == 'generic_name' else node.child_by_field_name('name')
        if not name or name.type != 'generic_name':
            return None
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        arguments = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        if not identifier or not arguments:
            return None
        parts = [c for c in arguments.named_children if c.type != 'comment']
        spelling = raw[node.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
        if self.scoped_type(spelling, owner, context, len(parts)):
            return None
        definition = self.scoped_type(spelling, owner, context, len(parts), external=True)
        if not definition:
            return None
        values = []
        for part in parts:
            value = self.value_type(part, raw, codec, owner, context, aliases)
            if not value and part.type == 'tuple_type':
                tuple_ref = scalar_tuple_reference(part, owner, raw, codec)
                value = '@' + tuple_ref[1] if tuple_ref else None
            values.append(value)
        if allow_open:
            for i, part in enumerate(parts):
                if not values[i]:
                    ref = self.reference(part, owner, context, raw, codec, aliases)
                    if ref and ref[1].startswith('!'):
                        values[i] = ref[1]
        if not all(values):
            return None
        args = [v[1:] if v.startswith('@') else v if v.startswith('!') else '#' + v for v in values]
        return '@external::' + definition + '<' + ','.join(args) + '>'

    def value_type(self, node, raw, codec, owner, context, aliases):
        if not node:
            return None
        if node.type == 'tuple_type':
            # Parameter and value identity ignores tuple element names.
            # Member lookup still uses the original stricter reference path.
            reference = scalar_tuple_reference(node, owner, raw, codec, allow_named_types=True)
            return '@' + reference[1] if reference else None
        if node.type in ('generic_name', 'qualified_name'):
            external = self.external_value_type(node, raw, codec, owner, context, aliases)
            if external:
                return external
        if node.type == 'nullable_type':
            # Nullable annotations on a closed CLI List<T> do not alter its
            # runtime identity. Keep the nominal value: the legacy reference
            # path intentionally encodes lists as T[] for older receiver
            # proofs, which otherwise loses the collection's real type here.
            underlying = node.child_by_field_name('type')
            if underlying and underlying.type in ('generic_name', 'qualified_name'):
                value = self.external_value_type(underlying, raw, codec, owner, context, aliases)
                parts = generic_parts(value) if value else None
                definition = 'System.Collections.Generic.List' + chr(96) + '1'
                if (parts and parts[0] == '@external::' + definition and len(parts[1]) == 1 and
                        definition not in self.types and self.reference_type(value)):
                    return value
        if node.type == 'array_type':
            rank = node.child_by_field_name('rank')
            element = node.child_by_field_name('type')
            if not rank or raw[rank.start_byte:rank.end_byte].decode(codec) != '[]':
                return None
            value = self.value_type(element, raw, codec, owner, context, aliases)
            if not value and element and element.type == 'predefined_type':
                spelling = raw[element.start_byte:element.end_byte].decode(codec)
                value = spelling if spelling in ARRAY_ONLY_PRIMITIVES else None
            return value + '[]' if value else None
        if node.type == 'predefined_type':
            from csharp_method_candidates import SCALAR_TYPES
            spelling = raw[node.start_byte:node.end_byte].decode(codec)
            return spelling if spelling in SCALAR_TYPES or spelling == 'object' else None
        reference = self.reference(node, owner, context, raw, codec, aliases)
        if not reference or '!' in reference[1]:
            return None
        spelling = reference[1]
        if spelling.startswith('#') and (spelling.endswith('?') or
                node.type == 'nullable_type' and spelling in ('#string', '#object')):
            return spelling[1:]
        if spelling.startswith('external::'):
            return '@' + spelling
        if spelling.startswith('global::') and spelling[8:] in self.external_types:
            return '@external::' + spelling[8:]
        target = self.resolve(reference)
        if not target:
            return None
        spelling = reference[1] if reference[1].startswith('global::') else 'global::' + target.replace('+', '.')
        return '@' + spelling

    def concurrent_bag_foreach_element(self, value):
        """A closed ConcurrentBag<T> with its verified generic enumerator."""
        bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
        enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        parts = generic_parts(value) if value else None
        if not parts or parts[0] != '@external::' + bag or len(parts[1]) != 1:
            return None
        info, current = self.external_types.get(bag), self.external_types.get(enumerator)
        if (not info or info[0] != 'class' or bag in self.types or 'GetEnumerator' not in info[2] or
                len(info) < 14 or not info[13] or info[13][0] != enumerator or tuple(info[13][1]) != (0,) or
                not current or current[0] != 'interface' or enumerator in self.types or len(current) < 9 or
                current[8].get('Current') != 0):
            return None
        element = parts[1][0]
        return element if element.startswith('global::') and self.resolve(('', element)) else None

    def string_collection_enumerable(self, source, operation=None):
        """Prove a supported closed string collection -> IEnumerable<string> conversion."""
        return self.nominal_sequence_element(source, operation) == '#string'

    def source_zero_sequence_result(self, receiver, caller):
        """Nominal collection result of a unique exact same-owner call."""
        if not receiver or receiver[0] != 'call_result':
            return None
        owner, name, _, _, count = receiver[1]
        if owner != caller or count != 0:
            return None
        entry = self.method_returns.get((owner, name))
        if not entry or entry[2] != (0, 0) or not self.receiver_reference(receiver, caller):
            return None
        # receiver_reference has already rejected shadows/static misuse and
        # competing inherited groups; do not recover a nominal collection
        # from an unrelated legacy array-shaped reference.
        return self.source_zero_sequence_returns.get((owner, name))

    def nominal_sequence_element(self, source, operation=None, allow_bag=False):
        """Prove a closed collection's unique IEnumerable<T> element from CLI ancestry."""
        prefix = 'System.Collections.Generic.'
        enumerable = prefix + 'IEnumerable' + chr(96) + '1'
        parts = generic_parts(source) if source else None
        if not parts or not parts[0].startswith('@external::') or len(parts[1]) != 1:
            return None
        collection = parts[0][11:]
        bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
        if collection not in STRING_COLLECTION_TYPES and not (allow_bag and collection == bag):
            return None
        info = self.external_types.get(collection)
        obj = self.external_types.get('System.Object')
        if (not info or info[0] != 'class' or info[1][:1] != ('System.Object',) or
                not obj or obj[0] != 'class' or operation in obj[2] or len(info) < 8 or info[7][0]):
            return None
        pending, seen, elements = [(collection, (0,))], set(), set()
        while pending:
            name, arguments = pending.pop()
            if (name, arguments) in seen:
                continue
            if len(seen) >= 64:
                return None
            seen.add((name, arguments))
            info = self.external_types.get(name)
            if (not info or info[0] != ('class' if name == collection else 'interface') or
                    name in self.types or operation in info[2]):
                return None
            if name == enumerable:
                if len(arguments) != 1:
                    return None
                elements.add(arguments[0])
                continue
            generic = info[7][1] if len(info) >= 8 else ()
            nominal = info[1][1:] if name == collection else info[1]
            if sum(base is None for base in nominal) != len(generic):
                return None
            for parent, positions in generic:
                if any(not isinstance(index, int) or not 0 <= index < len(arguments) for index in positions):
                    return None
                pending.append((parent, tuple(arguments[index] for index in positions)))
            pending.extend((name, ()) for name in nominal if name is not None)
        return parts[1][0] if elements == {0} else None

    def external_interface_sequence_element(self, reference, operation, allow_ordered=False):
        """Prove one closed framework collection element via generic interface ancestry."""
        prefix = 'System.Collections.Generic.'
        enumerable = prefix + 'IEnumerable' + chr(96) + '1'
        allowed = {prefix + name + chr(96) + '1' for name in
                   ('IEnumerable', 'IList', 'ICollection', 'IReadOnlyList', 'IReadOnlyCollection')}
        if allow_ordered:
            allowed.add('System.Linq.IOrderedEnumerable' + chr(96) + '1')
        parts = generic_parts(reference[1]) if reference else None
        if (not parts or not parts[0].startswith('external::') or parts[0][10:] not in allowed or
                len(parts[1]) != 1 or not self.exact_closed_nominal_slot(reference[0], parts[1][0])):
            return None
        pending, seen, elements = [(parts[0][10:], (0,))], set(), set()
        while pending:
            name, arguments = pending.pop()
            if (name, arguments) in seen:
                continue
            if len(seen) >= 64:
                return None
            seen.add((name, arguments))
            info = self.external_types.get(name)
            if not info or info[0] != 'interface' or name in self.types or operation in info[2]:
                return None
            if name == enumerable:
                if len(arguments) != 1:
                    return None
                elements.add(arguments[0])
            generic = info[7][1] if len(info) >= 8 else ()
            if sum(base is None for base in info[1]) != len(generic):
                return None
            for parent, positions in generic:
                if any(not isinstance(index, int) or not 0 <= index < len(arguments) for index in positions):
                    return None
                pending.append((parent, tuple(arguments[index] for index in positions)))
            pending.extend((name, ()) for name in info[1] if name is not None)
        return parts[1][0] if elements == {0} else None

    def impossible_external_array_conversion(self, source, target):
        """Exclude class/vector conversions after a full CLI operator scan."""
        from csharp_method_candidates import SCALAR_TYPES

        def primitive_vector(value):
            return value.endswith('[]') and value[:-2] in SCALAR_TYPES | ARRAY_ONLY_PRIMITIVES | {'object'}

        if source.startswith('@external::') and primitive_vector(target):
            name = source[11:]
        elif primitive_vector(source) and target.startswith('@external::') and target[11:] not in (
                'System.Object', 'System.Array'):
            name = target[11:]
        else:
            return False
        seen = set()
        while name and name not in seen:
            info = self.external_types.get(name)
            if (not info or info[0] != 'class' or name in self.types or
                    len(info) <= 14 or info[14] is not False):
                return False
            seen.add(name)
            if name == 'System.Object':
                return True
            name = info[1][0] if info[1] else None
        return False

    def impossible_external_class_conversion(self, source, target):
        """Disprove a nominal class conversion with complete operator-free base chains."""
        if (not source.startswith('@external::') or not target.startswith('@external::') or
                source == target or generic_parts(source[11:]) or generic_parts(target[11:])):
            return False

        def class_chain(name):
            seen = set()
            while name and name not in seen:
                info = self.external_types.get(name)
                if (not info or info[0] != 'class' or name in self.types or
                        len(info) <= 14 or info[14] is not False):
                    return None
                seen.add(name)
                if name == 'System.Object':
                    return seen
                name = info[1][0] if info[1] else None
            return None

        left, right = class_chain(source[11:]), class_chain(target[11:])
        return bool(left and right and target[11:] not in left)

    def impossible_scalar_external_nominal_conversion(self, source, target):
        """Disprove a proved intrinsic scalar conversion to an unrelated CLR nominal type."""
        # An interpolated string expression is not yet a static string
        # value: FormattableString and custom handler conversions need no
        # op_Implicit. The scalar binder carries that provenance using a
        # string-shaped subtype; ordinary string-conversion evidence alone
        # cannot establish the absence of those special conversions.
        from csharp_scalar_binding import InterpolatedStringValue
        interpolated = isinstance(source, InterpolatedStringValue)
        if (type(source) is not str and not interpolated or source not in ('string', 'int', 'long') or
                not target.startswith('@external::')):
            return False
        name = target[11:]
        if interpolated:
            # An interpolated expression may target FormattableString,
            # IFormattable or a handler even without a conversion operator.
            # Only a complete CLR non-handler, operator-free struct witness
            # allows the ordinary String conversion proof below.
            info = self.external_types.get(name)
            if (name in self.types or not info or info[0] != 'struct' or len(info) <= 44 or
                    info[44] != {'NonHandlerStruct': True} or info[14] is True or info[1][:1] != ('System.ValueType',) or
                    chr(96) in name or any(c in name for c in ('<','!','~','?','['))):
                return False
            source = 'string'
        parts = generic_parts(name)
        definition = parts[0] if parts else name
        if (definition in ('System.String', 'System.Object', 'System.ValueType', 'System.Enum',
                           'System.ReadOnlySpan' + chr(96) + '1') or
                any(c in name for c in ('!', '~', '?')) or '<' in name and not parts or
                chr(96) in definition and not parts):
            return False
        if parts:
            suffix = definition.rpartition(chr(96))[2]
            if not suffix.isascii() or not suffix.isdecimal() or int(suffix) != len(parts[1]):
                return False

        def known(name, kind):
            info = self.external_types.get(name)
            return info if (name not in self.types and info and info[0] == kind and len(info) > 14) else None

        obj = known('System.Object', 'class')
        if not obj or obj[1] or obj[14] is not False:
            return False
        value = known('System.ValueType', 'class')
        value_root = bool(value and value[1][:1] == ('System.Object',) and value[14] is False)
        if source == 'string':
            string = known('System.String', 'class')
            if not string or string[1][:1] != ('System.Object',):
                return False
            # String has either no user-defined implicit conversion or
            # exactly the verified String -> ReadOnlySpan<char> signature.
            # The span cannot convert to an unrelated class or non-generic
            # struct by a standard implicit conversion.
            if string[14] is not False and not (string[14] is True and len(string) > 23 and
                    isinstance(string[23], dict) and string[23].get('op_Implicit(string)') ==
                    '@external::System.ReadOnlySpan' + chr(96) + '1<#char>'):
                return False
        else:
            integral = known('System.Int32' if source == 'int' else 'System.Int64', 'struct')
            if not (integral and integral[1][:1] == ('System.ValueType',) and integral[14] is False and value_root):
                return False
        struct = known(definition, 'struct')
        if struct:
            # Integral expressions may have built-in numeric conversions.
            # Only String is proved incompatible with a non-generic struct.
            return bool(source == 'string' and not parts and struct[1][:1] == ('System.ValueType',) and
                        (struct[14] is False or interpolated and struct[44] == {'NonHandlerStruct': True}) and value_root)
        if interpolated:
            return False
        # Do not reject interfaces/boxing targets, generic inheritance
        # whose base is unproved, or an incompletely scanned target chain.
        seen = set()
        while definition and definition not in seen:
            info = known(definition, 'class')
            if not info or info[14] is not False or definition in ('System.String', 'System.ValueType', 'System.Enum'):
                return False
            seen.add(definition)
            if definition == 'System.Object':
                return True
            definition = info[1][0] if info[1] else None
        return False

    def string_vector_sequence_conversion(self):
        """Static CLR string[] implements IEnumerable<string> with exact identities."""
        expected = {'System.String': ('class', 'System.Object'), 'System.Array': ('class', 'System.Object'),
                    'System.Object': ('class', None),
                    'System.Collections.Generic.IEnumerable' + chr(96) + '1': ('interface', None)}
        for name, (kind, base) in expected.items():
            info = self.external_types.get(name, ())
            if (not info or info[0] != kind or name in self.types or
                    base and info[1][:1] != (base,)):
                return False
        return True

    def implicit_conversion(self, source, target):
        from csharp_method_candidates import SCALAR_TYPES, WIDENING
        if source == target or target in WIDENING.get(source, ()):
            return True
        if target.endswith('?') and target[:-1] in SCALAR_TYPES - {'string'}:
            underlying = source[:-1] if source.endswith('?') else source
            return source == 'null' or underlying == target[:-1] or target[:-1] in WIDENING.get(underlying, ())
        if target.startswith('@external::System.Nullable' + chr(96) + '1<'):
            underlying = self.external_nullable_underlying(target)
            return bool(underlying and source in ('null', underlying))
        if target == '@external::System.Collections.Generic.IEnumerable' + chr(96) + '1<#string>' and (
                self.string_collection_enumerable(source) or
                source == 'string[]' and self.string_vector_sequence_conversion()):
            return True
        if target == 'object':
            return source != 'void'
        if source == 'null':
            return self.reference_type(target)
        if source.endswith('[]') and target.endswith('[]'):
            left, right = source[:-2], target[:-2]
            return self.reference_type(left) and self.reference_type(right) and self.implicit_conversion(left, right)
        if not source.startswith('@') or not target.startswith('@'):
            return False
        pending, seen = [source[1:]], set()
        while pending:
            spelling = pending.pop()
            if spelling in seen:
                continue
            seen.add(spelling)
            if spelling == target[1:]:
                return True
            if spelling.startswith('external::'):
                name = spelling[10:]
                parts = generic_parts(name)
                definition = parts[0] if parts else name
                info = self.external_types.get(definition)
                if info and not parts:
                    pending.extend('external::' + base for base in info[1] if base)
                continue
            reference = ('', spelling)
            definition = self.resolve(reference)
            for base in self.type_bases.get(definition, ()):
                bound = self.substitute(reference, base)
                if bound:
                    value = bound[1] if bound[1].startswith(('global::', 'external::')) else None
                    if value:
                        pending.append(value)
        return False

    def reference_type(self, value):
        if value in ('string', 'object') or value and value.endswith('[]'):
            return True
        if not value or not value.startswith('@'):
            return False
        spelling = value[1:]
        if spelling.startswith('external::'):
            parts = generic_parts(spelling[10:])
            name = parts[0] if parts else spelling[10:]
            return self.external_types.get(name, (None,))[0] in ('class', 'interface')
        kind = self.kinds.get(self.resolve(('', spelling)))
        return kind in ('class', 'interface', 'record')

    def source_hierarchy(self, owner):
        """Return a complete source hierarchy, or None if a base is unknown."""
        if owner in self.classes:
            chain, current = set(), owner
            while current:
                if current in chain or current not in self.classes:
                    return None
                chain.add(current)
                if current not in self.base_types:
                    return chain
                current = self.resolve(self.bases.get(current), base=True)
                if not current:
                    return None
            return None
        pending, seen = [owner], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            if current not in self.kinds:
                return None
            seen.add(current)
            for base in self.type_bases.get(current, ()):
                parent = self.resolve(base, base=True)
                if not parent:
                    return None
                pending.append(parent)
        return seen

    @staticmethod
    def external_member_blocks(info, name, count=None):
        return name in info[2] and not (count and len(info) > 12 and name in info[12])

    def external_invocation_member_blocks(self, info, name, count):
        """A verified non-callable nominal property cannot shadow an extension call."""
        if not self.external_member_blocks(info, name, count):
            return False
        if count is None or len(info) <= 24 or not info[24]:
            return True
        value = info[24].get(name)
        if (not value or not value.startswith('@external::') or
                value == '@external::System.Object'):
            return True
        typename, seen = value[11:], set()
        while typename and typename not in seen:
            target = self.external_types.get(typename)
            if (not target or typename in self.types or typename in ('System.Delegate', 'System.MulticastDelegate') or
                    target[0] not in ('class', 'struct', 'interface')):
                return True
            if typename == 'System.Object' or target[0] == 'interface':
                return False
            seen.add(typename)
            typename = target[1][0] if target[1] else None
        return True

    def same_external_nominal_type(self, value, qualifier):
        """Exact same-name external value/type identity, excluding source collisions."""
        if not value or not qualifier:
            return None
        def nominal(reference):
            spelling = reference[1]
            if not spelling.startswith(('external::', 'global::')):
                return None
            target = spelling.split('::', 1)[1]
            return target if target not in self.types and target in self.external_types else None
        target = nominal(value)
        return target if target and target == nominal(qualifier) else None

    def same_external_value_member(self, value, qualifier, name, called=False, count=None, arguments=None):
        """Prove a same-name value is needed for an exact CLI instance member."""
        target = self.same_external_nominal_type(value, qualifier)
        if not target or not name:
            return False
        if not called and self.external_member((value[0], 'external::' + target), name):
            return True
        if called and count != 0:
            rectangle = '@external::System.Drawing.Rectangle'
            vector = (rectangle, 'int', 'bool', 'bool', 'bool', rectangle, 'bool', 'bool')
            if (name == 'Show' and count == 8 and isinstance(arguments, (tuple, list)) and
                    tuple(arguments) == vector):
                info = self.external_types.get(target, ())
                group = info[48].get(name) if len(info) > 48 and info[48] else None
                if (not info or info[0] != 'class' or name not in info[2] or not group or
                        len(info) <= 15 or name in info[15] or any(not isinstance(row, (tuple, list)) or len(row) != 2 or
                            not isinstance(row[0], str) or not isinstance(row[1], (tuple, list)) or
                            not all(isinstance(part, str) for part in row[1]) for row in group)):
                    return False
                signatures = [(result, tuple(formals)) for result, formals in group]
                # Identity on every argument wins over any conversion,
                # but duplicate exact overloads or unknown/static/base
                # declarations are not a proof of an instance receiver.
                if signatures.count(('void', vector)) != 1 or sum(formals == vector for _, formals in signatures) != 1:
                    return False
                current, seen = (info[1][0] if info[1] else None), {target}
                while current and current not in seen:
                    base = self.external_types.get(current)
                    if (not base or base[0] != 'class' or current in self.types or name in base[2] or
                            len(base) <= 15 or name in base[15]):
                        return False
                    if current == 'System.Object':
                        return not base[1]
                    seen.add(current)
                    current = base[1][0] if base[1] else None
                return False
            # A same-name source Type value is needed for these complete
            # CLR instance-only method groups. The operand need not have a
            # proved static type to identify the receiver: neither the
            # declaring type nor its base declares a same-name static member.
            if (target == 'System.Type' and count == 1 and arguments == ('ordinary-one-argument',) and
                    name in ('IsInstanceOfType', 'GetProperties')):
                info = self.external_types.get(target, ())
                if not info or info[0] != 'class' or name not in info[2]:
                    return False
                group = (info[11].get(name) if name == 'IsInstanceOfType' and len(info) > 11 else
                         info[5].get(name) if name == 'GetProperties' and len(info) > 5 else None)
                if not group or len(group) != 2:
                    return False
                expected = (('bool', {('object',)}) if name == 'IsInstanceOfType' else
                            ('@external::System.Reflection.PropertyInfo', {(), ('@external::System.Reflection.BindingFlags',)}))
                signatures = tuple(tuple(row) for row in group[1])
                if group[0] != expected[0] or len(signatures) != len(expected[1]) or set(signatures) != expected[1]:
                    return False
                current, seen = (info[1][0] if info[1] else None), {target}
                while current and current not in seen:
                    base = self.external_types.get(current, ())
                    if (not base or current in self.types or base[0] != 'class' or name in base[2] or
                            len(base) > 15 and name in base[15]):
                        return False
                    if current == 'System.Object':
                        return not base[1]
                    seen.add(current)
                    current = base[1][0] if base[1] else None
                return False
            # Exact DateTime formatting overload: all declared ToString
            # signatures are non-static CLI instance methods in slot 11.
            # Only the actual string argument and exact nominal identity
            # can prove that this qualifier denotes the value.
            return (target == 'System.DateTime' and name == 'ToString' and count == 1 and
                    arguments == ['string'] and
                    not any(getattr(arguments, 'names', ())) and not any(getattr(arguments, 'modes', ())) and
                    not getattr(arguments, 'type_arguments', ()) and
                    self.external_scalar_method_result((value[0], 'external::' + target), name, arguments) == 'string')
        if called and count == 0:
            # A complete chain of protected required overloads plus a
            # unique public zero-input overload proves the value receiver.
            # All opaque, static, optional or nested-name groups still block.
            current, seen, found, protected = target, set(), 0, False
            while current and current not in seen:
                seen.add(current)
                info = self.external_types.get(current)
                if (not info or current in self.types or info[0] != 'class' or len(info) <= 15 or
                        name in info[15]):
                    break
                if name in info[2]:
                    counts = info[41].get(name) if len(info) > 41 and info[41] else None
                    if counts and all(type(c) is int and c >= 0 for c in counts) and any(c > 0 for c in counts):
                        protected = True
                        found += counts.count(0)
                    else:
                        break
                    if found > 1:
                        break
                if current == 'System.Object':
                    if not info[1] and protected and found == 1:
                        return True
                    break
                current = info[1][0] if info[1] else None
        # Public instance zero-argument method or public instance event, as
        # proved by the existing CLI signature/MethodSemantics inventory.
        current, seen = target, set()
        while current and current not in seen:
            seen.add(current)
            info = self.external_types.get(current)
            if not info or current in self.types or info[0] not in ('class', 'struct'):
                return False
            if name in info[2]:
                if called:
                    if len(info) > 12 and name in info[12]:
                        return True
                    counts = info[33].get(name) if len(info) > 33 and info[33] else None
                    if (not counts or len(counts) < 2 or counts[0] != 0 or
                            any(type(count) is not int or count <= 0 for count in counts[1:])):
                        return False
                    # Unlike legacy all-zero metadata, these mixed groups
                    # prove only this zero-input call. Reject any further
                    # same-name declaration or opaque base before inferring
                    # that the qualifier must be an instance field/getter.
                    base_name = info[1][0] if info[1] else None
                    while base_name and base_name not in seen:
                        seen.add(base_name)
                        base = self.external_types.get(base_name)
                        if (not base or base_name in self.types or base[0] != 'class' or name in base[2]):
                            return False
                        if base_name == 'System.Object':
                            return True
                        base_name = base[1][0] if base[1] else None
                    return False
                return bool(len(info) > 18 and info[18].get(name))
            current = info[1][0] if info[1] else None
        return False

    def source_inherited_public_zero(self, owner, element, name):
        """Unique CLR public zero-input method behind exact required source overrides."""
        target = self.resolve((owner, element[1:])) if element.startswith('@global::') else None
        if target not in self.classes:
            return False
        seen, protected = set(), False
        while target in self.classes:
            key = target, name
            if (target in seen or target in self.incomplete_type_bases or self.type_parameters.get(target) or
                    key in self.members or key in self.nested_names):
                return False
            seen.add(target)
            if key in self.method_returns:
                rows = self.callback_parameter_groups.get(key, ())
                if not rows or self.protected_required_source_overrides.get(key, 0) != len(rows):
                    return False
                protected = True
            elif key in self.scalar_members:
                return False
            base = self.bases.get(target)
            if not base:
                return False
            if base[1].startswith('external::'):
                current = base[1][10:]
                break
            target = self.resolve(base, base=True)
        else:
            return False
        if not protected:
            return False
        found = 0
        while current and current not in seen:
            seen.add(current)
            info = self.external_types.get(current)
            if (not info or current in self.types or info[0] != 'class' or len(info) <= 15 or name in info[15]):
                return False
            if name in info[2]:
                counts = info[41].get(name) if len(info) > 41 and info[41] else None
                if (not counts or any(type(c) is not int or c < 0 for c in counts) or
                        not any(c > 0 for c in counts)):
                    return False
                found += counts.count(0)
                if found > 1:
                    return False
            if current == 'System.Object':
                return found == 1 and not info[1]
            current = info[1][0] if info[1] else None
        return False

    def external_extension_safe(self, reference, name, count=None):
        if not reference:
            return False
        spelling = reference[1]
        if spelling.startswith('external::'):
            spelling = spelling[10:]
        elif spelling.startswith('global::'):
            spelling = spelling[8:]
        else:
            return False
        if self.external_types.get(spelling, (None,))[0] not in ('class', 'interface', 'struct'):
            return False
        pending, seen = [spelling], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            info = self.external_types.get(current)
            if not info or self.external_invocation_member_blocks(info, name, count):
                return False
            seen.add(current)
            pending.extend(info[1][:1] if info[0] in ('class', 'struct') else info[1])
        return True

    def dictionary_indexer_reference(self, reference, key):
        """Substitute the verified VAR indexer signature on supported nominal dictionaries."""
        from csharp_method_candidates import SCALAR_TYPES

        parts = generic_parts(reference[1]) if reference else None
        if not parts or not parts[0].startswith('external::') or len(parts[1]) != 2:
            return None
        dictionary = parts[0][10:]
        if dictionary not in DICTIONARY_INDEXER_TYPES:
            return None
        info = self.external_types.get(dictionary)
        if not info or info[0] != 'class' or len(info) < 10 or not info[9] or len(info[9]) != 2:
            return None
        # A single public getter, proven from the full CLI signature. No
        # guessing from the old [key] value-only reference encoding.
        result, parameter = info[9]
        if result not in (0, 1) or parameter not in (0, 1):
            return None
        actual, value = parts[1][parameter], parts[1][result]
        if actual != key or not (scalar_or_tuple_slot(key) or
                                 key.startswith('global::') and self.resolve((reference[0], key)) in self.enum_members):
            return None
        if value.startswith('#') and value[1:] in SCALAR_TYPES | {'object'}:
            return reference[0], value
        candidate = reference[0], value
        if value.startswith('external::') and self.external_types.get(value[10:], (None,))[0] in ('class', 'interface', 'struct') and value[10:] not in self.types:
            return candidate
        return candidate if value.startswith('global::') and self.resolve(candidate) else None

    def source_enum_dictionary_local_reference(self, node, method, owner, raw, codec, aliases, scalar=False):
        """Exact CLR dictionary slot with a lexically typed source enum key."""
        from csharp_extension_binding import indexer_key_expression
        from csharp_method_candidates import SCALAR_TYPES

        shape = indexer_key_expression(node)
        if not shape or node.has_error:
            return None
        expression, key = shape
        if key.type != 'identifier':
            return None
        root = self.receiver(key, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        enum = self.resolve(reference)
        if enum not in self.enum_members:
            return None
        dictionary = self.declared_dictionary_reference(expression, method, owner, raw, codec, aliases)
        if not dictionary or not dictionary[1].startswith('external::System.Collections.Generic.Dictionary' + chr(96) + '2<'):
            return None
        value = self.dictionary_indexer_reference(dictionary, 'global::' + enum)
        if scalar:
            return value if value and value[1].startswith('#') and value[1][1:] in SCALAR_TYPES | {'object'} else None
        return value if value and value[1].startswith('global::') and self.resolve(value) in self.classes else None

    def source_type_qualifier_reference(self, qualifier, method, owner, raw, codec, aliases):
        """Resolve a simple source type name only when value shadows are excluded."""
        if (not qualifier or qualifier.type != 'identifier' or '+' in owner or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        locals_, anonymous = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if (locals_ is None or anonymous is None or spelling in locals_ or spelling in anonymous or
                self.receiver(qualifier, method, owner, raw, codec, aliases) or
                not self.unshadowed_qualifier(owner, spelling)):
            return None
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        return reference if self.resolve(reference) else None

    def source_enum_key_reference(self, node, method, owner, raw, codec, aliases):
        """Prove a source enum constant from an unshadowed simple qualifier."""
        if node.type != 'member_access_expression':
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not member or member.type != 'identifier':
            return None
        reference = self.source_type_qualifier_reference(qualifier, method, owner, raw, codec, aliases)
        target = self.resolve(reference)
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        return 'global::' + target if target in self.enum_members and name in self.enum_members[target] else None

    def absolute_static_member_owner(self, qualifier, member, owner, raw, codec):
        """Resolve an explicit global:: source type, never a value or using alias."""
        if (not qualifier or qualifier.type not in ('member_access_expression', 'alias_qualified_name') or
                not member or qualifier.has_error or member.type != 'identifier'):
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec)
        match = GLOBAL_TYPE.fullmatch(spelling)
        if not match:
            return None
        target = self.resolve((owner, spelling))
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if (not target or target in self.external_types or match[1] in self.external_types or
                (target, name) in self.nested_names):
            return None
        key = target, name
        # The declaration prepass knows source field/property names, while
        # static read/write accessibility can be collected later in another
        # file. The edge pass still requires exact static accessibility.
        return target if key in self.scalar_members or key in self.static_readable or key in self.static_writable else None

    def relative_static_member_owner(self, node, method, owner, raw, codec, aliases):
        """Prove an exact type qualified by a direct child namespace of the caller."""
        if (node.type != 'member_access_expression' or node.has_error or '+' in owner or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration',
                                    'variable_declarator', 'indexer_declaration')):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'member_access_expression' or not member or member.type != 'identifier':
            return None
        qualified = raw[qualifier.start_byte:qualifier.end_byte].decode(codec)
        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', qualified):
            return None
        namespace = owner.rpartition('.')[0]
        if not namespace:
            return None
        target = namespace + '.' + qualified
        spelling = qualified.split('.', 1)[0]
        root_namespace = namespace + '.' + spelling
        if (target not in self.types or target in self.external_types or root_namespace not in self.namespaces or
                root_namespace in self.types or root_namespace in self.external_types or
                self.resolve(self.reference(qualifier, owner, method, raw, codec, aliases)) != target or
                self.scoped_type(qualified, owner, method) != target):
            return None
        root = qualifier
        while root.type == 'member_access_expression':
            root = root.child_by_field_name('expression')
        if not root or root.type != 'identifier':
            return None
        names, scoped = local_names(method, raw, codec), anonymous_shadows(root, method, raw, codec)
        if (names is None or scoped is None or spelling in names or spelling in scoped or
                spelling in self.global_aliases or self.static_imports(method) or
                not self.unshadowed_qualifier(owner, spelling, require_type_name=False)):
            return None
        scope = method
        while scope:
            if spelling in aliases.get(scope.id, {}):
                return None
            scope = scope.parent
        reference = self.reference(root, owner, method, raw, codec, aliases)
        if (not reference or reference[1] != spelling or self.resolve(reference) or
                self.receiver(root, method, owner, raw, codec, aliases)):
            return None
        current, seen = owner, set()
        while current:
            if (current in seen or current in self.incomplete_type_bases or (current, spelling) in self.nested_names or
                    spelling in self.type_parameters.get(current, ())):
                return None
            seen.add(current)
            if current not in self.base_types:
                break
            base = self.bases.get(current)
            current = self.resolve(base, base=True)
            if not current and not self.external_nested_type_absent(base, spelling):
                return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        key = target, name
        return (target, spelling) if key in self.scalar_members and key not in self.nested_names else None

    def own_property_enum_attribute_constant(self, node, method, owner, raw, codec, aliases):
        """A direct enum constant in its same-name property's attribute argument."""
        if (node.type != 'member_access_expression' or node.has_error or
                method.type != 'property_declaration' or method.has_error):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        declared_name, declared_type = method.child_by_field_name('name'), method.child_by_field_name('type')
        if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
                not declared_name or declared_name.type != 'identifier' or not declared_type or
                declared_type.type != 'identifier' or
                any(c.type == 'explicit_interface_specifier' for c in method.named_children)):
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        if any(raw[c.start_byte:c.end_byte].decode(codec).removeprefix('@') != spelling
               for c in (declared_name, declared_type)):
            return None
        argument = node.parent
        if (not argument or argument.type != 'attribute_argument' or
                [c for c in argument.children if c.type != 'comment'] != [node]):
            return None
        current = argument
        for kind in ('attribute_argument_list', 'attribute', 'attribute_list'):
            current = current.parent
            if not current or current.type != kind:
                return None
        if (current.parent != method or any(c.type == 'attribute_target_specifier' for c in current.named_children) or
                self.static_imports(method)):
            return None
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if (target not in self.enum_members or name not in self.enum_members[target] or target in self.external_types or
                self.resolve(self.reference(declared_type, owner, method, raw, codec, aliases)) != target):
            return None
        direct = self.resolve((owner, spelling))
        if (direct and direct != target or direct != target and
                (self.scoped_type(spelling, owner, method) != target or
                 self.has_visible_external_type_name(spelling, owner, method))):
            return None
        # The attribute is outside the accessor body and the receiver has
        # the exact same source enum as its property declaration. The enum
        # constant is on the type, not a read of the instance property.
        return target

    def inherited_same_name_enum_constant(self, node, method, owner, raw, codec, aliases):
        """Prove a static enum member when an inherited value has the exact same type."""
        if (node.type != 'member_access_expression' or node.has_error or '+' in owner or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration',
                                    'indexer_declaration') or static_scope(method, raw, codec)):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        if target not in self.enum_members or name not in self.enum_members[target]:
            return None
        locals_, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if locals_ is None or scoped is None or spelling in locals_ or spelling in scoped:
            return None
        direct = self.resolve((owner, spelling))
        if (direct and direct != target or direct != target and
                (self.scoped_type(spelling, owner, method) != target or
                 self.has_visible_external_type_name(spelling, owner, method) or self.static_imports(method))):
            return None
        declaring = self.declared_value_member(owner, spelling)
        if not declaring or declaring == owner:
            return None
        # C# resolves the static enum constant on the type when an inherited
        # accessible instance member has exactly that enum type. Do not
        # interpret a hidden member of an unrelated type or an open generic.
        value = self.scalar_member(owner, spelling, owner, False)
        return target if value == '@global::' + target else None

    def same_name_enum_parameter_constant(self, node, method, owner, raw, codec, aliases):
        """Prove a static enum member with an explicit same-name enum parameter."""
        if (node.type != 'member_access_expression' or node.has_error or '+' in owner or
                method.type not in ('method_declaration', 'constructor_declaration')):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        parameters = method.child_by_field_name('parameters')
        matches = [parameter for parameter in parameters.named_children
                   if parameter.type == 'parameter' and
                   (parameter_name := parameter.child_by_field_name('name')) and
                   raw[parameter_name.start_byte:parameter_name.end_byte].decode(codec).removeprefix('@') == spelling
                   ] if parameters else []
        if len(matches) != 1:
            return None
        parameter = matches[0]
        kind = parameter.child_by_field_name('type')
        # Limit this proof to the actual Color Color declaration form.
        if (not kind or kind.type != 'identifier' or
                raw[kind.start_byte:kind.end_byte].decode(codec).removeprefix('@') != spelling or
                any(c.type == 'modifier' or c.type in ('ref', 'out', 'in', 'params', 'this')
                    for c in parameter.children)):
            return None
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        if (target not in self.enum_members or name not in self.enum_members[target] or
                target in self.external_types or self.static_imports(method) or
                self.resolve(self.reference(kind, owner, method, raw, codec, aliases)) != target):
            return None
        direct = self.resolve((owner, spelling))
        if (direct and direct != target or direct != target and
                (self.scoped_type(spelling, owner, method) != target or
                 self.has_visible_external_type_name(spelling, owner, method))):
            return None
        # Switch sections are handled by the exact receiver's lexical
        # lookup. A simple foreach may also preserve the parameter, but
        # its declared variable and any header shadows must be excluded.
        current = node.parent
        while current and current != method:
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                body = current.child_by_field_name('body')
                if (not variable or variable.type != 'identifier' or not body or
                        not body.start_byte <= node.start_byte < body.end_byte or
                        raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling or
                        scope_shadows(current, spelling, raw, codec) is not False):
                    return None
            elif current.type != 'switch_statement' and current.type in SCOPED_EXPRESSIONS:
                return None
            current = current.parent
        if current != method or local_names(method, raw, codec) is None:
            return None
        root = self.receiver(qualifier, method, owner, raw, codec, aliases)
        return target if root and root[0] == 'type' and self.resolve_receiver(root) == target else None

    def same_name_set_only_enum_constant(self, node, method, owner, raw, codec, aliases):
        """Resolve the type side of Color Color on a declared set-only property."""
        if (node.type != 'member_access_expression' or node.has_error or '+' in owner or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration',
                                    'indexer_declaration') or static_scope(method, raw, codec)):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        names, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if names is None or scoped is None or spelling in names or spelling in scoped:
            return None
        if method.type in ('property_declaration', 'indexer_declaration') and spelling == 'value':
            return None
        current = node.parent
        while current and current != method:
            if current.type != 'switch_statement' and current.type in SCOPED_EXPRESSIONS:
                return None
            current = current.parent
        if current != method:
            return None
        declaring = self.declared_value_member(owner, spelling)
        key = declaring, spelling
        entry = self.set_only_enum_properties.get(key)
        scalar = self.scalar_members.get(key)
        if (not entry or not scalar or scalar[1] or scalar[2] or key in self.method_returns or key in self.nested_names):
            return None
        kind, public, assembly, protected = entry
        if scalar[0] != kind or not self.instance_visibility(declaring, owner, owner, public, assembly, protected):
            return None
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        if (target not in self.enum_members or name not in self.enum_members[target] or
                target in self.external_types or kind != '@global::' + target):
            return None
        direct = self.resolve((owner, spelling))
        if (direct and direct != target or direct != target and
                (self.scoped_type(spelling, owner, method) != target or
                 self.has_visible_external_type_name(spelling, owner, method) or self.static_imports(method))):
            return None
        # Only the static enum member binds. Never mark the set-only value
        # readable or convert this property into a scalar receiver.
        return target

    def has_visible_external_type_name(self, spelling, owner, context):
        """Check external candidates even when multiple imports make lookup ambiguous."""
        namespace = owner.split('+', 1)[0].rpartition('.')[0]
        prefixes = {''}
        while namespace:
            prefixes.add(namespace)
            namespace = namespace.rpartition('.')[0]
        prefixes.update(self.global_namespaces)
        current = context
        while current:
            for scope, imported in self.namespace_imports.get(current.id, ()):
                prefixes.add(imported)
                while scope:
                    prefixes.add(scope + '.' + imported)
                    scope = scope.rpartition('.')[0]
            current = current.parent
        return any((prefix + '.' if prefix else '') + spelling in self.external_types
                   for prefix in prefixes)

    def static_field_type_qualifier(self, node, method, owner, raw, codec, aliases):
        """Prove an exact simple source type in a static field value expression."""
        if (node.type != 'member_access_expression' or node.has_error or method.type != 'variable_declarator' or '+' in owner or
                method.parent.type != 'variable_declaration' or method.parent.parent.type != 'field_declaration' or
                not any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                        for c in method.parent.parent.named_children)):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
            return None
        spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        direct = self.resolve((owner, spelling))
        if not target or direct and direct != target:
            return None
        names, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if names is None or scoped is None or spelling in names or spelling in scoped:
            return None
        if direct != target:
            # A using-imported type needs an exact lexical namespace match.
            # Do not accept an unresolved inherited nested type or a static
            # import as evidence that the simple name denotes this type.
            if (not reference[1].startswith('global::') or
                    self.scoped_type(spelling, owner, method) != target or
                    self.has_visible_external_type_name(spelling, owner, method) or self.static_imports(method)):
                return None
            current, seen = owner, set()
            while current:
                if current in seen or current in self.incomplete_type_bases or (current, spelling) in self.nested_names:
                    return None
                seen.add(current)
                if current not in self.base_types:
                    break
                base = self.bases.get(current)
                current = self.resolve(base, base=True)
                if not current and not self.external_nested_type_absent(base, spelling):
                    return None
        return target, spelling, name

    def static_field_enum_constant(self, node, method, owner, raw, codec, aliases):
        """Read a simple source enum constant in a static field initializer."""
        qualifier = self.static_field_type_qualifier(node, method, owner, raw, codec, aliases)
        if not qualifier:
            return None
        target, spelling, name = qualifier
        if target not in self.enum_members or name not in self.enum_members[target]:
            return None
        # C# permits the type and a same-name (instance) value with exactly
        # that type. An enum constant is static: the static field initializer
        # cannot use the instance property as its receiver.
        key = owner, spelling
        if key in self.scalar_members:
            value = self.scalar_members[key]
            if not value or value[1] or value[0] != '@global::' + target:
                return None
        elif not self.unshadowed_qualifier(owner, spelling):
            return None
        return target

    def static_field_source_member_owner(self, node, method, owner, raw, codec, aliases):
        """A direct declared static source scalar read in a field value initializer."""
        qualifier = self.static_field_type_qualifier(node, method, owner, raw, codec, aliases)
        if not qualifier:
            return None
        target, spelling, name = qualifier
        if (target not in self.classes or self.static_imports(method) or
                not self.unshadowed_qualifier(owner, spelling) or (target, name) in self.nested_names):
            return None
        member = self.scalar_members.get((target, name))
        if (not member or not member[1] or not member[2] or
                target != owner and not member[3] and not member[4]):
            return None
        return target

    def qualified_source_enum_constant(self, node, method, owner, raw, codec, aliases):
        """Prove an absolute namespace-qualified source enum, excluding value/type shadows."""
        if (node.type != 'member_access_expression' or node.has_error or '+' in owner or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration',
                                    'variable_declarator', 'indexer_declaration')):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'member_access_expression' or not member or member.type != 'identifier':
            return None
        qualified = raw[qualifier.start_byte:qualifier.end_byte].decode(codec)
        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', qualified) or qualified not in self.enum_members:
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if name not in self.enum_members[qualified]:
            return None
        target = self.resolve(self.reference(qualifier, owner, method, raw, codec, aliases))
        if target != qualified:
            return None
        root = qualifier
        while root and root.type == 'member_access_expression':
            root = root.child_by_field_name('expression')
        if not root or root.type != 'identifier':
            return None
        spelling = raw[root.start_byte:root.end_byte].decode(codec)
        names, scoped = local_names(method, raw, codec), anonymous_shadows(root, method, raw, codec)
        if (names is None or scoped is None or spelling in names or spelling in scoped or
                spelling not in self.namespaces or spelling in self.global_aliases or
                not self.unshadowed_qualifier(owner, spelling, require_type_name=False)):
            return None
        # Inherited nested types can also hide the namespace. The ordinary
        # type resolver deliberately returns no answer for an opaque CLR base;
        # require complete nested-name absence evidence in that case.
        current, seen = owner, set()
        while current:
            if current in seen or (current, spelling) in self.nested_names:
                return None
            seen.add(current)
            if current not in self.base_types:
                break
            base = self.bases.get(current)
            current = self.resolve(base, base=True)
            if not current and not self.external_nested_type_absent(base, spelling):
                return None
        reference = self.reference(root, owner, method, raw, codec, aliases)
        if (not reference or reference[1] != spelling or self.resolve(reference) or
                self.receiver(root, method, owner, raw, codec, aliases)):
            return None
        # A nearer namespace or type can hide the global namespace even if
        # that nearer namespace does not contain the requested enum. Only
        # accept the literal absolute namespace path when no such prefix exists.
        namespace = owner.split('+', 1)[0].rpartition('.')[0]
        while namespace:
            candidate = namespace + '.' + spelling
            if candidate in self.namespaces or candidate in self.types or candidate in self.external_types:
                return None
            namespace = namespace.rpartition('.')[0]
        scope = method
        while scope:
            if spelling in aliases.get(scope.id, {}):
                return None
            for _, imported in self.namespace_imports.get(scope.id, ()):
                candidate = imported + '.' + spelling
                if candidate in self.namespaces or candidate in self.types or candidate in self.external_types:
                    return None
            scope = scope.parent
        if any(imported + '.' + spelling in self.namespaces or imported + '.' + spelling in self.types or
               imported + '.' + spelling in self.external_types for imported in self.global_namespaces):
            return None
        return target

    def nested_source_enum_constant(self, node, method, owner, raw, codec, aliases):
        """Prove a nested source enum constant without interpreting a value chain as a type."""
        if (node.type != 'member_access_expression' or node.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration',
                                    'variable_declarator', 'indexer_declaration')):
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or not member or member.type != 'identifier':
            return None
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if target not in self.nested_enum_members or name not in self.nested_enum_members[target]:
            return None
        root = qualifier
        while root and root.type == 'member_access_expression':
            part = root.child_by_field_name('name')
            if not part or part.type != 'identifier':
                return None
            root = root.child_by_field_name('expression')
        if not root or root.type != 'identifier':
            return None
        spelling = raw[root.start_byte:root.end_byte].decode(codec).removeprefix('@')
        names, scoped = local_names(method, raw, codec), anonymous_shadows(root, method, raw, codec)
        if (names is None or scoped is None or spelling in names or spelling in scoped or
                spelling == 'value' and method.type in ('property_declaration', 'indexer_declaration')):
            return None
        # A nested enum declared by the current type wins before inherited
        # members are considered, even when the external base is incomplete.
        lexical = qualifier == root and target == owner + '+' + spelling
        if lexical:
            if (owner, spelling) in self.scalar_members:
                return None
        else:
            root_type = self.resolve(self.reference(root, owner, method, raw, codec, aliases))
            if (not root_type or target == root_type or not target.startswith(root_type + '+') or
                    not self.unshadowed_qualifier(owner, spelling) or
                    self.receiver(root, method, owner, raw, codec, aliases)):
                return None
        return target

    def declared_dictionary_reference(self, node, method, owner, raw, codec, aliases, foreach_collection=False, allow_dictionary_creation=False, allow_loop_index=False):
        """Keep supported nominal dictionary declarations without changing legacy [key] references."""
        reference = self.declared_nominal_collection_reference(node, method, owner, raw, codec, aliases,
                                                                DICTIONARY_INDEXER_TYPES,
                                                                foreach_collection=foreach_collection, allow_dictionary_creation=allow_dictionary_creation,
                                                                allow_loop_index=allow_loop_index)
        if reference:
            return reference
        # A source field/property may preserve its closed external Dictionary
        # type even when the legacy receiver encoding does not. Lexical
        # member lookup must already have ruled out local/parameter shadows.
        value = self.linq_source_member_value(node, method, owner, raw, codec, aliases)
        parts = generic_parts(value) if value else None
        if parts and parts[0].startswith('@external::') and parts[0][11:] in DICTIONARY_INDEXER_TYPES:
            return owner, value[1:]
        return None

    def explicit_external_cast_reference(self, node, method, owner, raw, codec, aliases, object_only=False):
        """Prove the nominal static type of a simple explicit external reference cast."""
        while node and node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if len(children) != 1:
                return None
            node = children[0]
        if not node or node.type != 'cast_expression' or node.has_error:
            return None
        kind, value = node.child_by_field_name('type'), node.child_by_field_name('value')
        if not kind or not value or value.type != 'identifier':
            return None
        root = self.receiver(value, method, owner, raw, codec, aliases)
        operand = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not root and self.linq_source_member_value(value, method, owner, raw, codec, aliases) == 'object':
            # A readable unqualified source getter/field with exact Object
            # type also proves the explicit external reference conversion.
            # Unknown, shadowed and other nominal values stay unsupported.
            operand = owner, '#object'
        if not operand:
            return None
        if object_only:
            # The indexer-chain proof only accepts a known System.Object
            # operand. Arbitrary reference casts require a conversion proof.
            if (operand[1] != '#object' and (operand[1] not in ('external::System.Object', 'global::System.Object') or
                    'System.Object' not in self.external_types or 'System.Object' in self.types)):
                return None
        elif not (operand[1] == '#object' or self.reference_type('@' + operand[1])):
            return None
        target = self.value_type(kind, raw, codec, owner, method, aliases)
        if (not target or not target.startswith('@external::') or target[11:] in self.types or
                self.external_types.get(target[11:], (None,))[0] not in ('class', 'interface')):
            return None
        return owner, target[1:]

    def source_as_reference(self, node, method, owner, raw, codec, aliases):
        """An as conversion from a proven object operand to a closed source reference."""
        if not node or node.type != 'as_expression' or node.has_error:
            return None
        value, kind = node.child_by_field_name('left'), node.child_by_field_name('right')
        if not value or not kind:
            return None
        reference = self.reference(kind, owner, method, raw, codec, aliases)
        # Only the exact CLR DataTable conversion is admitted here; it
        # requires a proved object-valued getter/field or identifier.
        if (reference and reference[1] in ('external::System.Data.DataTable', 'global::System.Data.DataTable') and
                'System.Data.DataTable' not in self.types and
                self.external_types.get('System.Data.DataTable', (None,))[0] == 'class' and
                value.type in ('identifier', 'member_access_expression')):
            operand = self.external_expression_reference(value, method, owner, raw, codec, aliases)
            if (operand and operand[1] == '#object' or
                    self.linq_source_member_value(value, method, owner, raw, codec, aliases) == 'object'):
                return owner, 'external::System.Data.DataTable'
        target = self.resolve(reference)
        if (not target or target.startswith('file:') or chr(96) in target or self.kinds.get(target) not in ('class', 'record', 'interface') or
                '!' in reference[1] or '~' in reference[1] or self.type_parameters.get(target)):
            return None
        reference = owner, 'global::' + target.replace('+', '.')
        if value.type == 'identifier':
            root = self.receiver(value, method, owner, raw, codec, aliases)
            operand = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if operand and operand[1] == '#object':
                return reference
        elif value.type == 'invocation_expression':
            if self.source_instance_scalar_result(value, method, owner, raw, codec, aliases) == 'object':
                return reference
        return None

    def explicit_source_cast_reference(self, node, method, owner, raw, codec, aliases):
        """A typed identifier explicitly cast to a known nominal source type."""
        while node and node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if len(children) != 1:
                return None
            node = children[0]
        if not node or node.type != 'cast_expression' or node.has_error:
            return None
        kind, value = node.child_by_field_name('type'), node.child_by_field_name('value')
        if not kind or not value or value.type not in ('identifier', 'member_access_expression', 'invocation_expression'):
            return None
        if value.type == 'identifier':
            root = self.receiver(value, method, owner, raw, codec, aliases)
            operand = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        elif value.type == 'invocation_expression':
            from csharp_extension_binding import static_callback_requires_element
            args = value.child_by_field_name('arguments')
            rows = [c for c in args.named_children if c.type != 'comment'] if args else []
            parts = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
            arg = parts[0] if len(parts) == 1 and parts[0].type == 'identifier' else None
            root = self.receiver(arg, method, owner, raw, codec, aliases) if arg else None
            actual = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            parameter = raw[arg.start_byte:arg.end_byte].decode(codec).removeprefix('@') if arg else None
            # Exact static Activator.CreateInstance(Type) returns object.
            # A contextual Type argument is only installed after the
            # containing array Action overload has been proved.
            operand = ((owner, '#object') if actual and actual[1] == 'external::System.Type' and
                       static_callback_requires_element(value, parameter, '@external::System.Type', method,
                                                        owner, raw, codec, self, aliases) else None)
            if operand is None:
                # A complete source method group may prove a declared CLR
                # reference return. Validate the downcast below against the
                # exact target source class's known base chain.
                result = self._source_instance_result(value, method, owner, raw, codec, aliases,
                                                      nominal=True, external_class=True)
                if result:
                    operand = owner, result[1:]
        else:
            # A direct static source getter/field can supply the cast's
            # nominal reference operand. Its qualifier and visibility have
            # already been proved by the declaration prepass.
            nominal = self.static_source_member_value(value, method, owner, raw, codec, aliases)
            operand = ((owner, '#object') if nominal == 'object' else
                       (owner, nominal[1:]) if nominal and nominal.startswith(('@global::', '@external::')) else None)
            if operand is None and method.type == 'variable_declarator':
                # A typed field delegate (including a proven dictionary
                # initializer) can establish the exact CLR object getter
                # chain of a cast operand without guessing callback types.
                params = self.field_lambda_context(value, method, owner, raw, codec, aliases)
                root = value
                while root and root.type == 'member_access_expression':
                    root = root.child_by_field_name('expression')
                name = raw[root.start_byte:root.end_byte].decode(codec).removeprefix('@') if root and root.type == 'identifier' else None
                ref = params.get(name) if params and name else None
                if ref and ref[1].startswith('external::'):
                    proof = self.external_expression_reference(value, method, owner, raw, codec, aliases, root=(name, ref))
                    if proof and proof[1] == '#object':
                        operand = proof
        # An explicit nominal cast makes even a declared dynamic operand's
        # *result* statically typed. Do not infer a bare dynamic receiver.
        dynamic = (operand and operand[1] == 'dynamic' and 'dynamic' not in self.simple_type_names and
                   not self.scoped_type('dynamic', owner, method, external=True))
        if not operand or not (dynamic or operand[1] == '#object' or self.reference_type('@' + operand[1])):
            return None
        reference = self.reference(kind, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        if not target or self.kinds.get(target) not in ('class', 'interface', 'record', 'struct'):
            return None
        if value.type == 'invocation_expression' and operand[1] != '#object':
            # Only an exact non-generic source class subclass of the
            # returned CLR class is admitted. The cast itself does not
            # prove that an arbitrary source class is related.
            if (target not in self.classes or self.type_parameters.get(target) or
                    target in self.incomplete_type_bases or not operand[1].startswith('external::') or
                    not self.implicit_conversion('@global::' + target.replace('+', '.'), '@' + operand[1])):
                return None
        if value.type == 'member_access_expression' and operand[1] != '#object':
            if any(marker in operand[1] or marker in reference[1] for marker in ('<', '!')):
                return None
            # For the new static-member path, require a proved nominal
            # identity/upcast/downcast (or object conversion), not an
            # arbitrary cast between unrelated reference classes.
            actual = '@' + operand[1]
            target_value = '@' + reference[1] if reference[1].startswith('global::') else '@global::' + target.replace('+', '.')
            source = self.resolve(operand)
            related = bool(source and (self.source_derives_from(source, target) or self.source_derives_from(target, source)))
            # A source class may reach the operand's external class through
            # simple-name source base steps, not just canonical references.
            current, seen = target, set()
            while not related and current in self.classes and current not in seen:
                seen.add(current)
                base = self.bases.get(current)
                if base and base[1].startswith('external::'):
                    related = self.implicit_conversion('@' + base[1], actual)
                    break
                current = self.resolve(base, base=True)
            if not (related or actual in ('@external::System.Object', '@global::System.Object') and
                    'System.Object' in self.external_types and 'System.Object' not in self.types or
                    self.implicit_conversion(actual, target_value) or self.implicit_conversion(target_value, actual)):
                return None
        return reference

    def source_indexer_instance_type(self, node, method, owner, raw, codec, aliases):
        """Exact source indexer receiver from a local or a readable source member."""
        if node.type == 'this':
            return None if static_scope(method, raw, codec) else owner
        if node.type in ('cast_expression', 'parenthesized_expression'):
            # An explicit cast of an exactly declared object operand has
            # a nominal static source receiver even inside a nested class.
            # Keep the cast path separate from ordinary expression guessing.
            cast = node
            while cast.type == 'parenthesized_expression':
                children = [c for c in cast.named_children if c.type != 'comment']
                if len(children) != 1:
                    return None
                cast = children[0]
            operand = cast.child_by_field_name('value') if cast.type == 'cast_expression' else None
            if not operand or operand.type != 'identifier':
                return None
            root = self.receiver(operand, method, owner, raw, codec, aliases)
            actual = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if not actual or actual[1] != '#object':
                return None
            reference = self.explicit_source_cast_reference(cast, method, owner, raw, codec, aliases)
            target = self.resolve(reference)
            return (target if target in self.classes and not self.type_parameters.get(target) and
                    target not in self.incomplete_type_bases else None)
        if node.type == 'identifier':
            root = self.receiver(node, method, owner, raw, codec, aliases)
            if root:
                return self.resolve_receiver(root) if root[0] == 'type' else None
        if node.type not in ('identifier', 'member_access_expression'):
            return None
        value = self.linq_source_member_value(node, method, owner, raw, codec, aliases)
        return self.resolve((owner, value[1:])) if value and value.startswith('@global::') else None

    def own_indexer_type(self, target):
        """A declared exact indexer may hide inherited overloads.

        Require the direct source/external class base to be known; this is
        only about choosing an exact declaration on target, not inheriting
        an indexer from a base or selecting a conversion-based overload.
        """
        if (target not in self.classes or not target or target in self.incomplete_type_bases):
            return False
        if target not in self.base_types:
            return True
        reference = self.bases.get(target)
        if not reference:
            return False
        base = self.resolve(reference, base=True)
        if base in self.classes:
            return True
        parts = generic_parts(reference[1])
        definition = parts[0] if parts else reference[1]
        return (definition.startswith('external::') and
                self.external_types.get(definition[10:], (None,))[0] == 'class')

    def source_vector_index_reference(self, node, method, owner, raw, codec, aliases):
        """Exact source vector element from a proven rank-one array declaration."""
        from csharp_extension_binding import declared_array_element, indexer_key_expression, primitive_receiver
        shape = indexer_key_expression(node)
        if not shape or node.has_error:
            return None
        expression, index = shape
        if expression.type != 'identifier' or index.type not in ('identifier', 'integer_literal'):
            return None
        value = declared_array_element(expression, method, owner, raw, codec, self, aliases)
        if not value or not value.startswith('@global::') or '!' in value or '~' in value:
            return None
        reference = owner, value[1:]
        if self.resolve(reference) not in self.classes:
            return None
        if index.type == 'identifier':
            exact = self.receiver(index, method, owner, raw, codec, aliases) == ('type', (owner, '#int'))
        else:
            exact = primitive_receiver(index, method, owner, raw, codec, self, aliases) == 'int'
        return reference if exact else None

    def closed_list_array_value(self, node, method, owner, raw, codec, aliases):
        """Exact instance List<T>.ToArray() CLR class vector result in argument position."""
        function = node.child_by_field_name('function') if node and node.type == 'invocation_expression' else None
        receiver, name = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if (
            function and function.type == 'member_access_expression') else (None, None)
        args = node.child_by_field_name('arguments') if function else None
        if (not receiver or receiver.type not in ('identifier','member_access_expression') or
                not name or name.type != 'identifier' or node.has_error or
                raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') != 'ToArray' or
                not args or any(c.type != 'comment' for c in args.named_children)):
            return None
        definition = 'System.Collections.Generic.List' + chr(96) + '1'
        info, obj = self.external_types.get(definition), self.external_types.get('System.Object')
        if (not info or info[0] != 'class' or info[1][:1] != ('System.Object',) or definition in self.types or
                len(info) <= 49 or type(info[49].get('ToArray')) is not int or info[49]['ToArray'] != 0 or
                'ToArray' not in info[2] or len(info) <= 15 or 'ToArray' in info[15] or
                not obj or obj[0] != 'class' or obj[1] or 'System.Object' in self.types or
                'ToArray' in obj[2] or len(obj) <= 15 or 'ToArray' in obj[15]):
            return None
        reference = self.declared_nominal_collection_reference(receiver, method, owner, raw, codec, aliases,
                                                               {definition}, allow_nominal=True)
        if not reference:
            value = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            reference = (owner, value[1:]) if value and value.startswith('@external::') else None
        parts = generic_parts(reference[1]) if reference else None
        if not parts or parts[0] != 'external::' + definition or len(parts[1]) != 1:
            return None
        slot = parts[1][0]
        if (not slot.startswith('external::') or not self.exact_pair_slot(owner, slot) or
                self.external_types.get(slot[10:], (None,))[0] != 'class'):
            return None
        # A public instance method with exact zero formals wins over any
        # visible source or CLR extension of the same spelling.
        return '@' + slot + '[]'

    def generic_integer_indexer_reference(self, node, method, owner, raw, codec, aliases):
        """Exact List<T> indexer from a constructed receiver and CLI VAR/int proof."""
        from csharp_scalar_binding import scalar_arguments
        from csharp_method_candidates import SCALAR_TYPES

        if node.type != 'element_access_expression' or node.has_error:
            return None
        expression = node.child_by_field_name('expression')
        if not expression:
            return None
        root = self.receiver(expression, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference:
            value = self.linq_source_member_value(expression, method, owner, raw, codec, aliases)
            reference = (owner, value[1:]) if value and value.startswith('@external::') else None
        if not reference and expression.type == 'member_access_expression':
            from csharp_extension_binding import dictionary_element_reference
            instance, member = expression.child_by_field_name('expression'), expression.child_by_field_name('name')
            if instance and instance.type == 'element_access_expression' and member and member.type == 'identifier':
                element = dictionary_element_reference(instance, method, owner, raw, codec, self, aliases)
                target = self.resolve(element)
                if target in self.classes and element and element[1].startswith('global::'):
                    name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                    value = self.scalar_member(target, name, owner, False, element)
                    if value and value.startswith('@external::'):
                        reference = owner, value[1:]
        parts = generic_parts(reference[1]) if reference else None
        definition = 'System.Collections.Generic.List' + chr(96) + '1'
        # Legacy simple List<T> references encode as T[]. Recover the
        # explicit nominal declaration, but only for an exact indexed
        # access provably inside its for-loop scope.
        if (not parts and root and root[0] == 'type' and reference and
                reference[1].endswith('[]') and expression.type == 'identifier'):
            reference = self.declared_nominal_collection_reference(
                expression, method, owner, raw, codec, aliases, {definition}, allow_for_index=True)
            parts = generic_parts(reference[1]) if reference else None
        if not parts or parts[0] != 'external::' + definition or len(parts[1]) != 1:
            return None
        info = self.external_types.get(definition)
        if (not info or definition in self.types or info[0] != 'class' or len(info) <= 17 or
                type(info[17]) is not int or info[17] != 0):
            return None
        arguments = scalar_arguments(node, method, raw, codec, self, owner, aliases)
        if arguments is None:
            from csharp_extension_binding import indexer_key_expression
            shape = indexer_key_expression(node)
            index = shape[1] if shape else None
            if index and index.type == 'identifier':
                # No broad scoped argument fallback: this must be a
                # direct, explicitly declared int loop-index variable.
                spelling = raw[index.start_byte:index.end_byte].decode(codec).removeprefix('@')
                current = index.parent
                while current and current != method:
                    if current.type in ('lambda_expression', 'anonymous_method_expression',
                                        'local_function_statement', 'query_expression'):
                        break
                    if current.type == 'for_statement':
                        initializer = current.child_by_field_name('initializer')
                        kind = initializer.child_by_field_name('type') if initializer and initializer.type == 'variable_declaration' else None
                        if (kind and kind.type == 'predefined_type' and raw[kind.start_byte:kind.end_byte].decode(codec) == 'int' and
                                any(c.type == 'variable_declarator' and
                                    (name := c.child_by_field_name('name')) and
                                    raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == spelling
                                    for c in initializer.named_children)):
                            index_receiver = self.receiver(index, method, owner, raw, codec, aliases)
                            if index_receiver == ('type', (owner, '#int')):
                                arguments = ['int']
                        break
                    current = current.parent
        if arguments != ['int'] or any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())):
            return None
        slot = parts[1][0]
        if slot.startswith('#') and slot[1:] in SCALAR_TYPES | {'object'}:
            return owner, slot
        if slot.startswith('global::') and self.resolve((owner, slot)):
            return owner, slot
        if slot.startswith('external::') and slot[10:] in self.external_types and slot[10:] not in self.types:
            return owner, slot
        return None

    def closed_source_indexer_receiver(self, expression, method, owner, raw, codec, aliases):
        """Prove the exact closed source class receiver and its direct base."""
        if expression.type not in ('identifier', 'member_access_expression'):
            return None
        root = self.receiver(expression, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference:
            value = (self.linq_source_member_value(expression, method, owner, raw, codec, aliases) or
                     (None if self.static_imports(method) else
                      self.static_source_member_value(expression, method, owner, raw, codec, aliases)))
            reference = (owner, value[1:]) if value and value.startswith('@global::') else None
        target = self.resolve(reference)
        parts = generic_parts(reference[1]) if reference else None
        if (not parts or not target or target not in self.classes or '+' in target or
                target.startswith('file:') or '!' in reference[1] or target in self.incomplete_type_bases or
                len(parts[1]) != len(self.type_parameters.get(target, ()))):
            return None
        if target in self.base_types:
            base = self.substitute(reference, self.bases.get(target))
            base_parts = generic_parts(base[1]) if base else None
            external = base_parts[0] if base_parts else base[1] if base else ''
            if (self.resolve(base, base=True) not in self.classes and
                    (not external.startswith('external::') or
                     self.external_types.get(external[10:], (None,))[0] != 'class')):
                return None
        return reference

    def closed_source_indexer_match(self, reference, rows, arguments, access, caller):
        """Substitute direct class slots in every competing indexer signature."""
        definition = self.resolve(reference)
        parts = generic_parts(reference[1]) if reference else None
        parameters = self.type_parameters.get(definition, ())
        if not parts or len(parameters) != len(parts[1]) or '!' in reference[1] or not rows:
            return None
        slots = dict(zip(parameters, parts[1]))
        substituted = []
        for row in rows:
            signature = row[1]
            if signature is not None:
                values = []
                for kind in signature:
                    if '!' in kind:
                        slot = slots.get(kind[1:]) if re.fullmatch(r'![A-Za-z_]\w*', kind) else None
                        if not slot or not self.exact_pair_slot(caller, slot):
                            signature = None
                            break
                        kind = slot[1:] if slot.startswith('#') else '@' + slot
                    values.append(kind)
                else:
                    signature = values
            substituted.append((row[0], signature, *row[2:]))
        return source_indexer_match(substituted, arguments, access, definition == caller)

    def closed_source_generic_indexer_reference(self, expression, node, method, owner, raw, codec, aliases):
        """Substitute a direct source indexer's result on a proved closed receiver."""
        from csharp_scalar_binding import closed_source_indexer_arguments
        reference = self.closed_source_indexer_receiver(expression, method, owner, raw, codec, aliases)
        if not reference:
            return None
        target = self.resolve(reference)
        values = closed_source_indexer_arguments(node, method, owner, raw, codec, self, aliases)
        match = self.closed_source_indexer_match(reference, self.source_indexers.get(target), values, 1, owner)
        result = self.substitute(reference, match[4]) if match else None
        return (result if result and '!' not in result[1] else
                self.keyed_source_indexer_result(reference, values, owner))

    def keyed_source_indexer_result(self, reference, arguments, caller):
        """Exact inherited numeric indexers of a closed source KeyedCollection."""
        if (not reference or arguments not in (['long'], ['int']) or
                any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ()))):
            return None
        target = self.resolve(reference)
        base = self.bases.get(target)
        if (target not in self.classes or target in self.incomplete_type_bases or not base or
                self.type_bases.get(target) != [base]):
            return None
        # Every direct source indexer must have a known string-only
        # parameter, which cannot accept an Int32 or Int64 key. Keep other
        # source overloads and unsupported signatures excluded.
        rows = self.source_indexers.get(target, ())
        if not rows or any(row[1] != ['string'] for row in rows):
            return None
        specialized = self.substitute(reference, base)
        parts = generic_parts(specialized[1]) if specialized else None
        keyed = 'System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2'
        collection = 'System.Collections.ObjectModel.Collection' + chr(96) + '1'
        info, coll, obj = (self.external_types.get(name) for name in (keyed, collection, 'System.Object'))
        if (not parts or parts[0] != 'external::' + keyed or len(parts[1]) != 2 or
                parts[1][0] != '#long' or any(name in self.types for name in (keyed, collection, 'System.Object')) or
                not all(row and row[0] == 'class' for row in (info, coll, obj)) or
                len(info) <= 9 or len(coll) <= 17 or tuple(info[9] or ()) != (1, 0) or
                type(coll[17]) is not int or coll[17] != 0 or not info[7][0] or
                info[7][0][0] != collection or tuple(info[7][0][1]) != (1,) or
                coll[1][:1] != ('System.Object',) or coll[7][0] or obj[1] or
                obj[3] != ''):
            return None
        # Int64 uses the exact keyed getter; Int32 can use the inherited
        # positional getter. Both return the same substituted TItem.
        result = caller, parts[1][1]
        return (result if result[1].startswith('global::') and not any(c in result[1] for c in '<!~?[') and
                self.resolve(result) in self.classes else None)

    def source_indexer_result_reference(self, node, method, owner, raw, codec, aliases):
        """Return the selected readable source indexer result using prepass declarations."""
        from csharp_scalar_binding import indexer_scalar_arguments

        if node.type != 'element_access_expression' or node.has_error:
            return None
        receiver = node.child_by_field_name('expression')
        if not receiver:
            return None
        closed = self.closed_source_generic_indexer_reference(receiver, node, method, owner, raw, codec, aliases)
        if closed:
            return closed
        target = self.source_indexer_instance_type(receiver, method, owner, raw, codec, aliases)
        if not target and receiver.type == 'member_access_expression':
            qualifier, name = receiver.child_by_field_name('expression'), receiver.child_by_field_name('name')
            if not name or name.type != 'identifier':
                return None
            ref = self.source_type_qualifier_reference(qualifier, method, owner, raw, codec, aliases)
            declaring = self.resolve(ref)
            if (declaring not in self.classes or '+' in declaring or declaring.startswith('file:') or
                    declaring in self.base_types or declaring in self.incomplete_type_bases):
                return None
            spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
            if (declaring, spelling) not in self.scalar_members:
                return None
            result = self.scalar_member(declaring, spelling, owner, True, ref)
            if result and result.startswith('@global::'):
                target = self.resolve((owner, result[1:]))
        if (not self.own_indexer_type(target) or '+' in target or target.startswith('file:') or
                self.type_parameters.get(target)):
            return None
        values = indexer_scalar_arguments(node, method, owner, raw, codec, self, aliases)
        match = source_indexer_match(self.source_indexers.get(target), values, 1, target == owner)
        return match[4] if match else None

    def source_instance_scalar_result(self, node, method, owner, raw, codec, aliases):
        """Resolve a scalar return from applicable overloads on an exact source receiver."""
        return self._source_instance_result(node, method, owner, raw, codec, aliases, nominal=False)

    def source_instance_nominal_result(self, node, method, owner, raw, codec, aliases):
        """Resolve a closed source nominal result after exact overload applicability."""
        return self._source_instance_result(node, method, owner, raw, codec, aliases, nominal=True)

    def closed_dictionary_value(self, value):
        """Exact closed CLR Dictionary<K,V> value, not a lossy [key] reference."""
        parts = generic_parts(value) if value else None
        definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        return bool(parts and parts[0] == '@external::' + definition and len(parts[1]) == 2 and
                    '!' not in value and '~' not in value and definition not in self.types and
                    self.external_types.get(definition, (None,))[0] == 'class')

    def source_instance_dictionary_result(self, node, method, owner, raw, codec, aliases):
        """Prove an exact closed Dictionary instance result with identity arguments."""
        return self._source_instance_result(node, method, owner, raw, codec, aliases, nominal=True, dictionary=True)

    def inherited_closed_scalar_declaring(self, reference, name):
        """Unique scalar-result group through exact closed source class ancestry."""
        seen, declaring = set(), None
        while reference:
            current = self.resolve(reference)
            if (current in seen or current not in self.classes or current in self.incomplete_type_bases or
                    (current, name) in self.members or (current, name) in self.nested_names):
                return None
            seen.add(current)
            parameters = self.type_parameters.get(current, ())
            if parameters:
                parts = generic_parts(reference[1])
                if (not parts or len(parts[1]) != len(parameters) or
                        not all(self.exact_closed_nominal_slot(reference[0], slot) for slot in parts[1])):
                    return None
            key = current, name
            if key in self.method_returns:
                if declaring is not None or parameters or key not in self.scalar_result_methods:
                    return None
                declaring = current
            elif key in self.scalar_members:
                return None
            if current not in self.base_types:
                return declaring
            base = self.substitute(reference, self.bases.get(current))
            if not base:
                return None
            if base[1].startswith('external::'):
                return declaring if self.external_extension_safe(base, name) else None
            reference = base
        return None

    def _source_instance_result(self, node, method, owner, raw, codec, aliases, nominal, dictionary=False, external_class=False):
        from csharp_scalar_binding import scalar_arguments, select_overload, known_enum
        from csharp_method_candidates import SCALAR_TYPES

        if method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration'):
            return None
        function = node.child_by_field_name('function')
        if not function or function.type != 'member_access_expression' or node.has_error:
            return None
        receiver, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not member or member.type != 'identifier':
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if nominal and not external_class and name not in (self.closed_dictionary_result_names if dictionary else self.nominal_result_names):
            return None
        reference = None
        constructed = not nominal and receiver.type == 'object_creation_expression'
        if receiver.type == 'identifier' or constructed:
            root = self.receiver(receiver, method, owner, raw, codec, aliases)
            reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        elif receiver.type == 'element_access_expression':
            from csharp_extension_binding import dictionary_element_reference
            reference = (self.source_indexer_result_reference(receiver, method, owner, raw, codec, aliases) or
                         dictionary_element_reference(receiver, method, owner, raw, codec, self, aliases))
        if nominal and not reference and receiver.type in ('identifier', 'member_access_expression'):
            value = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            reference = (owner, value[1:]) if value and value.startswith('@global::') else None
        target = self.resolve(reference)
        if (target not in self.classes or '+' in target or target.startswith('file:') or
                target in self.incomplete_type_bases or self.type_parameters.get(target)):
            return None
        # A direct source group may have a base class. Require the whole
        # base path and no same-name competing declaration before inferring
        # its scalar result. Unknown external inheritance remains opaque.
        current, seen = target, set()
        declaring = target
        inherited_scalar = False
        if constructed:
            # An explicit source construction fixes the compile-time
            # receiver. Admit a single declaring scalar-result method group
            # along its complete non-generic source ancestry; any additional
            # same-name source group or value/nested member blocks inference.
            declaring = None
            while current:
                if (current in seen or current not in self.classes or current in self.incomplete_type_bases or
                        self.type_parameters.get(current) or (current, name) in self.members or
                        (current, name) in self.nested_names):
                    return None
                seen.add(current)
                if (current, name) in self.method_returns:
                    if declaring is not None or (current, name) not in self.scalar_result_methods:
                        return None
                    declaring = current
                elif (current, name) in self.scalar_members:
                    return None
                if current not in self.base_types:
                    break
                base = self.bases.get(current)
                parent = self.resolve(base, base=True)
                if not parent:
                    if base and base[1].startswith('external::') and self.external_extension_safe(base, name):
                        break
                    return None
                current = parent
            if declaring is None:
                return None
        elif not nominal and receiver.type == 'identifier' and (target, name) not in self.scalar_result_methods:
            declaring = self.inherited_closed_scalar_declaring(reference, name)
            if declaring is None:
                return None
            inherited_scalar = True
        else:
            while current in self.base_types:
                if current in seen or current in self.incomplete_type_bases:
                    return None
                seen.add(current)
                base = self.bases.get(current)
                parent = self.resolve(base, base=True)
                if not parent:
                    if base and base[1].startswith('external::') and self.external_extension_safe(base, name):
                        break
                    return None
                if (parent not in self.classes or parent in self.incomplete_type_bases or
                        (parent, name) in self.method_returns or (parent, name) in self.scalar_members or
                        (parent, name) in self.nested_names):
                    return None
                current = parent
        key = declaring, name
        rows = (self.closed_dictionary_result_methods if dictionary else
                self.external_class_result_methods if external_class else
                self.nominal_result_methods if nominal else self.scalar_result_methods).get(key)
        # Every overload must be represented by an exact closed-result
        # signature. Unknown, generic, params and non-dictionary results
        # remain blockers, even if another overload is easy to identify.
        if (dictionary or external_class) and len(rows or ()) != len(self.nominal_result_methods.get(key, ())):
            return None
        if not rows or key in self.nested_names or key in self.members or any(row is None for row in rows):
            return None
        # Do not discard an inaccessible or unsupported competing signature:
        # an unproved overload set is not a proof of its return type.
        if any(not accessible and declaring != owner for _, _, accessible in rows):
            return None
        values = scalar_arguments(node, method, raw, codec, self, owner, aliases, nominal_context=nominal)
        if nominal and values is None:
            current, scoped = node.parent, False
            while current and current != method:
                if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                    'query_expression'):
                    return None
                scoped |= current.type in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause')
                current = current.parent
            if current != method or not scoped:
                return None
            # Using/loop scopes ordinarily restrict argument inference.
            # For this already-proved source method group, accept only
            # exact positional literal, declared receiver or getter types.
            from csharp_scalar_binding import positional_literal_arguments
            def typed_operand(operand):
                if operand.type == 'identifier':
                    root = self.receiver(operand, method, owner, raw, codec, aliases)
                    ref = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
                    if ref and ref[1].startswith('#') and ref[1][1:] in SCALAR_TYPES | {'object'}:
                        return ref[1][1:]
                value = self.linq_source_member_value(operand, method, owner, raw, codec, aliases)
                if value in SCALAR_TYPES | {'object'}:
                    return value
                # A nested Dictionary<K,V>[key].List<T>[index] result
                # has a separate exact CLI getter proof. Preserve its
                # primitive slot here; the ordinary external chain helper
                # intentionally does not infer arbitrary generic indexers.
                if operand.type == 'element_access_expression':
                    ref = self.generic_integer_indexer_reference(operand, method, owner, raw, codec, aliases)
                    if ref and ref[1].startswith('#') and ref[1][1:] in SCALAR_TYPES | {'object'}:
                        return ref[1][1:]
                ref = self.external_expression_reference(operand, method, owner, raw, codec, aliases)
                if ref and ref[1].startswith('#') and ref[1][1:] in SCALAR_TYPES | {'object'}:
                    return ref[1][1:]
                return None
            values = positional_literal_arguments(node, raw, codec, scoped_value=typed_operand, allow_element=True)
        def exact_argument(value):
            if value in SCALAR_TYPES | {'object', 'null'} or known_enum(value, self):
                return True
            return bool(dictionary and isinstance(value, str) and value.startswith('@external::') and value[11:] not in self.types and
                        self.external_types.get(value[11:], (None,))[0] in ('class', 'struct', 'interface'))

        if (values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or getattr(values, 'type_arguments', ()) or
                any(not exact_argument(value) for value in values)):
            return None
        signatures = {i: row[0] for i, row in enumerate(rows)}
        selected = select_overload(values, list(signatures), signatures, require_scalar=True, bindings=self)
        value = rows[selected][1] if selected is not None else None
        if dictionary:
            if (selected is not None and list(signatures[selected]) == list(values) and
                    self.closed_dictionary_value(value)):
                self.proven_nominal_arguments[node.id] = tuple(values)
                return value
            return None
        if external_class:
            return value if (value and value.startswith('@external::') and
                             value[11:] not in self.types and
                             self.external_types.get(value[11:], (None,))[0] == 'class') else None
        if nominal:
            if value and self.resolve(('', value[1:])) in self.classes:
                # Reuse the exact positional argument types only after the
                # complete source group and overload have been selected.
                # The inner invocation is indexed separately from its use
                # as a nominal-valued outer argument.
                self.proven_nominal_arguments[node.id] = tuple(values)
                return value
            return None
        if inherited_scalar and value:
            self.proven_inherited_scalar_results.add(node.id)
        return value

    def own_static_external_result(self, node, method, owner, raw, codec, aliases):
        """Exact unique same-owner ordinary static source call returning a CLR class."""
        from csharp_scalar_binding import scalar_arguments
        function = node.child_by_field_name('function')
        if (not function or function.type != 'identifier' or node.has_error or
                owner not in self.classes or owner in self.base_types or owner in self.incomplete_type_bases or
                self.type_parameters.get(owner) or self.static_imports(method)):
            return None
        name = raw[function.start_byte:function.end_byte].decode(codec).removeprefix('@')
        key = owner, name
        row = self.same_owner_static_external_methods.get(key)
        if not row or len(self.nominal_result_methods.get(key, ())) != 1 or key in self.members or key in self.nested_names:
            return None
        shadows, scoped = possible_shadows(method, raw, codec), anonymous_shadows(function, method, raw, codec)
        if shadows is None or scoped is None or name in shadows or name in scoped:
            return None
        signature, value = row
        values = scalar_arguments(node, method, raw, codec, self, owner, aliases)
        if (values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or
                getattr(values, 'type_arguments', ()) or tuple(values) != tuple(signature)):
            return None
        return owner, value[1:]

    def regex_match_reference(self, node, method, owner, raw, codec, aliases):
        """One exact string operand on the complete CLR Regex.Match overload family."""
        from csharp_scalar_binding import scalar_arguments
        function = node.child_by_field_name('function')
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        member = function.child_by_field_name('name') if receiver else None
        if (not receiver or not member or member.type != 'identifier' or node.has_error or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'Match'):
            return None
        name, result = 'System.Text.RegularExpressions.Regex', 'System.Text.RegularExpressions.Match'
        info, obj = self.external_types.get(name, ()), self.external_types.get('System.Object', ())
        if (name in self.types or result in self.types or len(info) <= 50 or info[50].get('MatchString') is not True or
                info[0] != 'class' or info[1][:1] != ('System.Object',) or 'Match' not in info[2] or
                not obj or obj[0] != 'class' or 'Match' in obj[2] or 'System.Object' in self.types or
                self.external_types.get(result, (None,))[0] != 'class'):
            return None
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        if not root or root[0] != 'type' or root[1][1] != 'external::' + name:
            return None
        values = scalar_arguments(node, method, raw, codec, self, owner, aliases)
        if (values is None or tuple(values) != ('string',) or any(getattr(values, 'names', ())) or
                any(getattr(values, 'modes', ())) or getattr(values, 'type_arguments', ())):
            return None
        return owner, 'external::' + result

    def static_source_scalar_result(self, node, method, owner, raw, codec, aliases):
        """Resolve a source static scalar return on an unshadowed exact type."""
        from csharp_scalar_binding import scalar_arguments, select_overload, known_enum
        from csharp_method_candidates import SCALAR_TYPES
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function = node.child_by_field_name('function')
        if not function or function.type != 'member_access_expression':
            return None
        qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not member or member.type != 'identifier':
            return None
        reference = self.source_type_qualifier_reference(qualifier, method, owner, raw, codec, aliases)
        target = self.resolve(reference)
        if (target not in self.classes or '+' in target or target.startswith('file:') or
                target in self.base_types or target in self.incomplete_type_bases or self.type_parameters.get(target)):
            return None
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        key = target, spelling
        rows = self.static_scalar_result_methods.get(key)
        if not rows or key in self.nested_names or key in self.members or any(row is None for row in rows):
            return None
        if any(not accessible and target != owner for _, _, accessible in rows):
            return None
        values = scalar_arguments(node, method, raw, codec, self, owner, aliases)
        if (values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or
                getattr(values, 'type_arguments', ()) or any(value not in SCALAR_TYPES | {'object', 'null'} and
                    not known_enum(value, self) for value in values)):
            return None
        signatures = {i: row[0] for i, row in enumerate(rows)}
        selected = select_overload(values, list(signatures), signatures, require_scalar=True, bindings=self)
        return rows[selected][1] if selected is not None else None

    def static_string_sequence_result(self, node, method, owner, raw, codec, aliases):
        """Prove the nominal return of a unique accessible source static parameterless method."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if (not function or function.type != 'member_access_expression' or not arguments or
                any(c.type != 'comment' for c in arguments.named_children)):
            return None
        qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not member or member.type != 'identifier':
            return None
        reference = self.source_type_qualifier_reference(qualifier, method, owner, raw, codec, aliases)
        target = self.resolve(reference)
        if (target not in self.classes or '+' in target or target.startswith('file:') or
                target in self.base_types or target in self.incomplete_type_bases):
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        key = target, name
        result = self.static_sequence_returns.get(key)
        if not result or not self.method_returns.get(key) or key in self.nested_names or key in self.members:
            return None
        value, accessible = result
        return (owner, value[1:]) if (accessible or target == owner) and self.string_collection_enumerable(value) else None

    def declared_string_sequence_reference(self, node, method, owner, raw, codec, aliases):
        reference = self.declared_nominal_collection_reference(node, method, owner, raw, codec, aliases,
                                                               STRING_COLLECTION_TYPES)
        value = '@' + reference[1] if reference else None
        return value if self.string_collection_enumerable(value) else None

    def declared_nominal_collection_reference(self, node, method, owner, raw, codec, aliases, definitions, allow_nominal=False, allow_for_index=False, foreach_collection=False, allow_dictionary_creation=False, allow_loop_index=False):
        """Prove a local/parameter or static source member nominal collection declaration."""
        if method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration'):
            return None
        def nominal(value):
            parts = generic_parts(value) if value else None
            return (parts and parts[0].startswith('@external::') and
                    parts[0][11:] in definitions)
        if node.type == 'invocation_expression' and definitions == STRING_COLLECTION_TYPES:
            return self.static_string_sequence_result(node, method, owner, raw, codec, aliases)
        if node.type == 'member_access_expression':
            qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if not member or member.type != 'identifier':
                return None
            reference = self.source_type_qualifier_reference(qualifier, method, owner, raw, codec, aliases)
            target = self.resolve(reference)
            name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
            value = self.scalar_member(target, name, owner, True, reference) if target else None
            return (owner, value[1:]) if nominal(value) else None
        if node.type != 'identifier':
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        current, kind, declared_block, for_scope = node.parent, None, None, False
        while current != method:
            if not current:
                return None
            if current.type in SCOPED_EXPRESSIONS:
                if (foreach_collection and current.type == 'foreach_statement' and
                        current.child_by_field_name('right') == node and
                        scope_shadows(current, spelling, raw, codec) is False):
                    # The collection is evaluated before declaring the
                    # foreach element. This does not permit captures from
                    # the foreach body or arbitrary outer scoped expressions.
                    current = current.parent
                    continue
                if (allow_loop_index and definitions == DICTIONARY_INDEXER_TYPES and
                        current.type in ('for_statement', 'foreach_statement') and
                        scope_shadows(current, spelling, raw, codec) is False):
                    if current.type == 'foreach_statement':
                        variable = current.child_by_field_name('left')
                        if (not variable or variable.type != 'identifier' or
                                raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling):
                            return None
                    current = current.parent
                    continue
                if (not allow_for_index or current.type != 'for_statement' or
                        scope_shadows(current, spelling, raw, codec) is not False):
                    return None
                for_scope = True
            if current.type == 'switch_section' and definitions == DICTIONARY_INDEXER_TYPES and not allow_for_index:
                # A direct explicit dictionary declaration in the same
                # section has a fixed nominal type. Do not carry it across
                # sections or infer a var/assignment result here.
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, _ = entry
                    kind = declaration.child_by_field_name('type')
                    if (statement.end_byte > node.start_byte or not kind or
                            kind.type not in ('generic_name', 'qualified_name') or len(variables) != 1 or
                            current.has_error or any(c.type not in ('variable_declaration', ';')
                                                     for c in statement.children)):
                        return None
                    declared_block = current
                    break
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, _, _ = entry
                    if (statement.end_byte > node.start_byte or
                            any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                        return None
                    kind = declaration.child_by_field_name('type')
                    declared_block = current
                    if not kind:
                        return None
                    if kind.type == 'implicit_type':
                        if (len(entry[2]) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                                any('var' in scope for scope in aliases.values())):
                            return None
                        initializer = next((c for c in entry[3].named_children if c.type not in ('identifier', 'comment')), None)
                        if definitions == STRING_COLLECTION_TYPES:
                            return self.static_string_sequence_result(initializer, method, owner, raw, codec, aliases)
                        if (definitions != DICTIONARY_INDEXER_TYPES or not allow_dictionary_creation or
                                not initializer or initializer.type != 'object_creation_expression' or initializer.has_error):
                            return None
                        # The projection path may preserve the exact declared
                        # CLR generic constructor type, never an arbitrary
                        # inferred return or target-typed new expression.
                        kind = initializer.child_by_field_name('type')
                    break
            current = current.parent
        if kind is None:
            parameters = method.child_by_field_name('parameters')
            matches = [p for p in parameters.named_children if p.type == 'parameter' and
                       (name := p.child_by_field_name('name')) and
                       raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == spelling] if parameters else []
            if len(matches) != 1:
                return None
            kind = matches[0].child_by_field_name('type')
        if (allow_for_index and not for_scope or not kind or
                kind.type not in ('generic_name', 'qualified_name')):
            return None
        value = self.value_type(kind, raw, codec, owner, method, aliases)
        if not nominal(value):
            return None
        root = self.receiver(node, method, owner, raw, codec, aliases)
        legacy = self.reference(kind, owner, method, raw, codec, aliases)
        if root and root[0] == 'type' and root[1] == legacy:
            return owner, value[1:]
        if allow_nominal and root is None and legacy is None:
            # Some exact CLI interfaces (IEnumerable<T>) deliberately have
            # no legacy receiver encoding. The declaration is sufficient
            # only in an ordinary, unshadowed local/parameter scope.
            scopes = local_scope_ranges(method, raw, codec)
            anonymous = anonymous_shadows(node, method, raw, codec)
            if scopes is None or anonymous is None or spelling in anonymous:
                return None
            if declared_block:
                ranges = scopes.get(spelling)
                visible = [r for r in ranges or () if r[0] <= node.start_byte < r[1]]
                if visible != [(declared_block.start_byte, declared_block.end_byte)]:
                    return None
            return owner, value[1:]
        return None

    def external_indexer(self, reference, key_type=None):
        if not reference:
            return None
        spelling = reference[1]
        if spelling.startswith('external::'):
            spelling = spelling[10:]
        elif spelling.startswith('global::'):
            spelling = spelling[8:]
        else:
            return None
        pending, seen, declarations = [spelling], set(), []
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            info = self.external_types.get(current)
            if not info:
                return None
            if info[3] != '':
                if key_type is not None:
                    signatures = info[6] if len(info) > 6 else ()
                    if sum(tuple(signature) == (key_type,) for signature in signatures) != 1:
                        return None
                declarations.append(info[3])
            else:
                pending.extend(info[1][:1] if info[0] == 'class' else info[1])
        # A diamond reaching the same CLI declaration is harmless (seen),
        # but identical results from distinct inherited interface indexers do
        # not prove a unique C# member; reject the ambiguous selection.
        return declarations[0] if len(declarations) == 1 else None

    def external_scalar_method_result(self, reference, name, arguments):
        """Prove an exact public instance scalar return from reference metadata."""
        from csharp_method_candidates import SCALAR_TYPES

        if not reference or arguments is None:
            return None
        spelling = reference[1]
        if spelling.startswith('external::'):
            spelling = spelling[10:]
        elif spelling.startswith('global::'):
            spelling = spelling[8:]
        else:
            return None
        info = self.external_types.get(spelling)
        if (not info or spelling in self.types or info[0] not in ('class', 'struct') or
                name not in info[2] or len(info) < 12):
            return None
        entry = info[11].get(name)
        if (not entry or entry[0] not in SCALAR_TYPES | {'object'} or
                sum(tuple(arguments) == tuple(signature) for signature in entry[1]) != 1):
            return None
        return entry[0]

    def external_indexed_scalar_method_result(self, node, method, owner, raw, codec, aliases):
        """A scalar instance call with one exactly typed external indexer argument."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if spelling not in ('GetCellValue', 'IsNull'):
            return None
        arguments = [c for c in args.named_children if c.type != 'comment']
        if (len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name') or
                any(c.type in ('ref', 'out', 'in') for c in arguments[0].children)):
            return None
        values = [c for c in arguments[0].named_children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'element_access_expression':
            return None
        reference = self.external_expression_reference(receiver, method, owner, raw, codec, aliases)
        argument = self.external_expression_reference(values[0], method, owner, raw, codec, aliases)
        if (not reference or not reference[1].startswith('external::') or
                not argument or not argument[1].startswith('external::') or
                argument[1][10:] not in self.external_types or argument[1][10:] in self.types):
            return None
        current, seen = reference[1][10:], set()
        while current and current not in seen:
            seen.add(current)
            info = self.external_types.get(current)
            if not info or current in self.types or info[0] not in ('class', 'struct'):
                return None
            if spelling in info[2]:
                return self.external_scalar_method_result((owner, 'external::' + current), spelling,
                                                          ['@' + argument[1]])
            current = info[1][0] if info[0] == 'class' and info[1] else None
        return None

    def external_nominal_method_result(self, reference, name, arguments):
        """Exact nominal return and unique applicable positional scalar signature."""
        from csharp_method_candidates import SCALAR_TYPES, WIDENING

        if (not reference or not reference[1].startswith('external::') or arguments is None or
                any(arg not in SCALAR_TYPES | {'object'} for arg in arguments)):
            return None
        typename = reference[1][10:]
        info = self.external_types.get(typename)
        if (not info or typename in self.types or info[0] not in ('class', 'struct') or name not in info[2] or len(info) < 12):
            return None
        entry = info[11].get(name)
        if not entry or not entry[0].startswith('@external::'):
            return None
        target = entry[0][11:]
        if target not in self.external_types or target in self.types:
            return None
        applicable = [signature for signature in entry[1] if len(signature) == len(arguments) and
                      all(a == b or b in WIDENING.get(a, ()) for a, b in zip(arguments, signature))]
        return (reference[0], entry[0][1:]) if len(applicable) == 1 else None

    def external_array_overloads(self, reference, name):
        """Find a visible external overload set with a common vector result."""
        if not reference or not reference[1].startswith('external::'):
            return None
        spelling, seen = reference[1][10:], set()
        while spelling and spelling not in seen:
            seen.add(spelling)
            info = self.external_types.get(spelling)
            if not info or info[0] not in ('class', 'struct'):
                return None
            if name in info[2]:
                return info[5].get(name) if len(info) > 5 else None
            spelling = info[1][0] if info[0] == 'class' and info[1] else None
        return None

    def external_array_result(self, reference, name, arguments):
        entry = self.external_array_overloads(reference, name)
        if not entry or not any(tuple(arguments) == tuple(signature) for signature in entry[1]):
            return None
        element = entry[0]
        if element.startswith('@external::') and element[11:] not in self.external_types:
            return None
        return element

    def exact_pair_slot(self, owner, value):
        """A closed scalar/tuple or exact named source/external pair slot."""
        if scalar_or_tuple_slot(value):
            return True
        if not value or any(c in value for c in '<>![]'):
            return False
        if value.startswith('global::'):
            return bool(self.resolve((owner, value)))
        if value.startswith('external::'):
            name = value[10:]
            return name not in self.types and self.external_types.get(name, (None,))[0] in (
                'class', 'struct', 'interface')
        return False

    def exact_closed_nominal_slot(self, owner, value, depth=0):
        """Exact nested external generic identities, never open class/method slots."""
        if self.exact_pair_slot(owner, value):
            return True
        if depth >= 8 or not value or not value.startswith('external::') or any(c in value for c in '!~?[]'):
            return False
        parts = generic_parts(value[10:])
        if not parts:
            return False
        definition, slots = parts
        _, tick, arity = definition.rpartition(chr(96))
        info = self.external_types.get(definition)
        return bool(tick and arity.isascii() and arity.isdecimal() and int(arity) == len(slots) and
                    0 < len(slots) <= 16 and info and definition not in self.types and
                    info[0] in ('class', 'interface', 'struct') and
                    all(self.exact_closed_nominal_slot(owner, slot, depth + 1) for slot in slots))

    def concurrent_dictionary_slots(self, reference):
        if not reference or not self.exact_closed_nominal_slot(reference[0], reference[1]):
            return None
        parts = generic_parts(reference[1])
        definition = 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2'
        info = self.external_types.get(definition)
        if parts and parts[0] == 'external::' + definition and len(parts[1]) == 2 and info and info[0] == 'class':
            return parts[1]
        return None

    def concurrent_dictionary_projection_reference(self, reference, name):
        slots = self.concurrent_dictionary_slots(reference)
        if not slots or name not in ('Values', 'Keys'):
            return None
        definition = 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2'
        collection = 'System.Collections.Generic.ICollection' + chr(96) + '1'
        info = self.external_types[definition]
        proof = info[27].get(name) if len(info) > 27 and info[27] else None
        position = 1 if name == 'Values' else 0
        if (not proof or proof[0] != collection or tuple(proof[1]) != (position,) or
                self.external_types.get(collection, (None,))[0] != 'interface' or collection in self.types):
            return None
        return reference[0], 'external::' + collection + '<' + slots[position] + '>'

    def concurrent_dictionary_call_key(self, node, name, method, owner, raw, codec, aliases):
        """A positional two-argument concurrent dictionary call with exact key identity."""
        from csharp_extension_binding import dictionary_key_reference
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        receiver, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if (not receiver or not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != name):
            return None
        rows = [c for c in args.named_children if c.type != 'comment']
        if len(rows) != 2 or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows):
            return None
        key = [c for c in rows[0].children if c.type != 'comment']
        if len(key) != 1 or not key[0].is_named:
            return None
        reference = self.external_expression_reference(receiver, method, owner, raw, codec, aliases)
        slots = self.concurrent_dictionary_slots(reference)
        definition = 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2'
        info = self.external_types.get(definition)
        proof = info[27].get(name) if info and len(info) > 27 and info[27] else None
        if not slots or not proof or tuple(proof) != (0, 1):
            return None
        identity = dictionary_key_reference(key[0], method, owner, raw, codec, self, aliases, None)
        if identity is None and key[0].type == 'identifier':
            exact = self.receiver(key[0], method, owner, raw, codec, aliases)
            if exact and exact[0] == 'type' and exact[1][1].startswith('#'):
                identity = exact[1][1]
        if identity != slots[0]:
            return None
        return slots[1], rows[1]

    def concurrent_dictionary_out_value(self, node, declaration, method, owner, raw, codec, aliases):
        match = self.concurrent_dictionary_call_key(node, 'TryGetValue', method, owner, raw, codec, aliases)
        if not match:
            return None
        slot, argument = match
        values = [c for c in argument.children if c.type != 'comment']
        if (len(values) != 2 or values[0].type != 'out' or values[1] != declaration or
                declaration.type != 'declaration_expression'):
            return None
        return slot[1:] if slot.startswith('#') else '@' + slot

    def concurrent_dictionary_factory_reference(self, node, method, owner, raw, codec, aliases):
        match = self.concurrent_dictionary_call_key(node, 'GetOrAdd', method, owner, raw, codec, aliases)
        if not match:
            return None
        slot, argument = match
        # For a closed concurrent-dictionary TValue, the lambda cannot be
        # the competing TValue argument. Its exact new type proves the
        # factory overload without speculative delegate inference.
        if not self.concurrent_dictionary_slots((owner, slot)):
            return None
        values = [c for c in argument.children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'lambda_expression':
            return None
        expression = values[0]
        parameter = expression.child_by_field_name('parameters')
        body = expression.child_by_field_name('body')
        if (not parameter or parameter.type != 'implicit_parameter' or not body or
                body.type != 'object_creation_expression' or body.has_error or
                any(c.type == 'async' for c in expression.children)):
            return None
        kind = body.child_by_field_name('type')
        if not kind or self.value_type(kind, raw, codec, owner, method, aliases) != '@' + slot:
            return None
        return owner, slot

    def concrete_dictionary_projection_element(self, node, operation, method, owner, raw, codec, aliases):
        """Exact Dictionary Keys/Values getter, optionally through a source class base."""
        if node.type != 'member_access_expression' or node.has_error:
            return None
        receiver, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier':
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if name not in ('Keys', 'Values'):
            return None
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        target = self.resolve(reference)
        if not target:
            value = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            if value and value.startswith('@global::'):
                reference = owner, value[1:]
                target = self.resolve(reference)
        if target in self.classes:
            # Only a complete single source class path, and no nearer member
            # of any kind hiding the external Dictionary getter.
            seen = set()
            while target in self.classes:
                key = target, name
                if (target in seen or target in self.incomplete_type_bases or
                        self.type_parameters.get(target) or key in self.members or
                        key in self.scalar_members or key in self.method_returns or key in self.nested_names):
                    return None
                seen.add(target)
                bases = self.type_bases.get(target, ())
                if len(bases) != 1:
                    return None
                reference = bases[0]
                target = self.resolve(reference)
        else:
            reference = self.declared_dictionary_reference(receiver, method, owner, raw, codec, aliases, allow_dictionary_creation=True)
        definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        parts = generic_parts(reference[1]) if reference else None
        info = self.external_types.get(definition)
        if (not parts or parts[0] != 'external::' + definition or len(parts[1]) != 2 or
                not self.exact_closed_nominal_slot(reference[0], reference[1]) or
                not info or info[0] != 'class' or definition in self.types or
                info[1][:1] != ('System.Object',) or
                not self.external_extension_safe((owner, 'external::System.Object'), operation)):
            return None
        proof = info[27].get('Dictionary' + name) if len(info) > 27 and info[27] else None
        position = 0 if name == 'Keys' else 1
        if (not proof or len(proof) != 2 or proof[0] != position or
                not isinstance(proof[1], (tuple, list)) or operation in proof[1]):
            return None
        return name, parts[1][position]

    def interface_dictionary_foreach_reference(self, reference):
        """Exact IDictionary<K,V> foreach through CLI IEnumerable<KeyValuePair<K,V>>."""
        prefix = 'System.Collections.Generic.'
        dictionary, collection, enumerable, enumerator, pair = (
            prefix + name + chr(96) + arity for name, arity in
            (('IDictionary', '2'), ('ICollection', '1'), ('IEnumerable', '1'),
             ('IEnumerator', '1'), ('KeyValuePair', '2')))
        parts = generic_parts(reference[1]) if reference else None
        if (not parts or parts[0] != 'external::' + dictionary or len(parts[1]) != 2 or
                not self.exact_closed_nominal_slot(reference[0], reference[1])):
            return None
        # Only the ordinary known interface chain may participate. A
        # different declared enumeration method could hide the generic
        # IEnumerable method; its projection alone would not prove foreach.
        ancestry = self.framework_receiver_definitions(reference, None)
        if ancestry != {dictionary, collection, enumerable, 'System.Collections.IEnumerable'}:
            return None
        if any('GetEnumerator' in self.external_types[name][2] for name in (dictionary, collection)):
            return None
        sequence = self.external_types[enumerable]
        current = self.external_types.get(enumerator)
        proof = sequence[13] if len(sequence) > 13 else None
        if (not proof or proof[0] != enumerator or tuple(proof[1]) != (0,) or
                'GetEnumerator' not in sequence[2] or not current or current[0] != 'interface' or
                enumerator in self.types or len(current) < 9 or current[8].get('Current') != 0 or
                'Current' not in current[2] or self.external_types.get(pair, (None,))[0] != 'struct' or
                pair in self.types):
            return None
        element = self.dictionary_linq_element(reference, None, allow_nominal_slots=True)
        expected = 'external::' + pair + '<' + ','.join(parts[1]) + '>'
        return (reference[0], expected) if element == expected else None

    def concrete_dictionary_foreach_reference(self, reference):
        if not reference or not self.exact_closed_nominal_slot(reference[0], reference[1]):
            return None
        definition = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        parts = generic_parts(reference[1])
        info = self.external_types.get(definition)
        if (not parts or parts[0] != 'external::' + definition or len(parts[1]) != 2 or
                not info or info[0] != 'class' or definition in self.types or
                self.external_types.get(pair, (None,))[0] != 'struct' or pair in self.types):
            return None
        proof = info[27].get('ForeachCurrent') if len(info) > 27 and info[27] else None
        if not proof or proof[0] != pair or tuple(proof[1]) != (0, 1):
            return None
        return reference[0], 'external::' + pair + '<' + ','.join(parts[1]) + '>'

    def concurrent_dictionary_foreach_reference(self, reference):
        slots = self.concurrent_dictionary_slots(reference)
        if not slots:
            return None
        definition = 'System.Collections.Concurrent.ConcurrentDictionary' + chr(96) + '2'
        enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        info = self.external_types[definition]
        proof = info[27].get('GetEnumerator') if len(info) > 27 and info[27] else None
        current = self.external_types.get(enumerator)
        if (not proof or proof[0] != enumerator or len(proof[1]) != 1 or not
                isinstance(proof[1][0], (tuple, list)) or len(proof[1][0]) != 2 or
                proof[1][0][0] != pair or tuple(proof[1][0][1]) != (0, 1) or
                not current or current[0] != 'interface' or enumerator in self.types or
                len(current) < 9 or current[8].get('Current') != 0 or
                self.external_types.get(pair, (None,))[0] != 'struct' or pair in self.types):
            return None
        return reference[0], 'external::' + pair + '<' + ','.join(slots) + '>'

    def source_enumerator_current_reference(self, node, method, owner, raw, codec, aliases):
        """An explicit closed IEnumerator<SourceType> with exact CLI Current slot 0."""
        if not node or node.type != 'member_access_expression':
            return None
        receiver, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if (not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier' or
                raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') != 'Current'):
            return None
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference or not reference[1].startswith('external::'):
            return None
        enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        parts = generic_parts(reference[1][10:])
        info = self.external_types.get(enumerator)
        if (not parts or parts[0] != enumerator or len(parts[1]) != 1 or not info or
                info[0] != 'interface' or enumerator in self.types or 'Current' not in info[2] or
                len(info) < 9 or info[8].get('Current') != 0):
            return None
        element = parts[1][0]
        return (owner, element) if element.startswith('global::') and self.exact_pair_slot(owner, element) else None

    def key_value_pair_getter_reference(self, reference, name):
        if not reference or not reference[1].startswith('external::'):
            return None
        constructed = generic_parts(reference[1][10:])
        pair = 'System.Collections.Generic.KeyValuePair' + chr(96) + '2'
        if not constructed or constructed[0] != pair or len(constructed[1]) != 2:
            return None
        info = self.external_types.get(pair)
        if (not info or info[0] != 'struct' or name not in info[2] or len(info) < 9 or
                not all(self.exact_closed_nominal_slot(reference[0], value) for value in constructed[1])):
            return None
        position = info[8].get(name)
        return (reference[0], constructed[1][position]) if position in (0, 1) else None

    def contextual_pair_member(self, node, parameter, reference, raw, codec):
        """A direct contextual KeyValuePair getter, never an outer capture."""
        if not node or node.type != 'member_access_expression':
            return None
        receiver, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if (not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier' or
                raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') != parameter):
            return None
        return self.key_value_pair_getter_reference(reference, raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))

    def external_member(self, reference, name):
        if not reference or not reference[1].startswith('external::'):
            return None
        spelling, seen = reference[1][10:], set()
        bound = self.key_value_pair_getter_reference(reference, name)
        if bound:
            return bound[1][1:] if bound[1].startswith('#') else None
        while spelling and spelling not in seen:
            seen.add(spelling)
            info = self.external_types.get(spelling)
            if not info:
                return None
            if name in info[2]:
                return info[4].get(name) if len(info) > 4 else None
            spelling = info[1][0] if info[0] == 'class' and info[1] else None
        return None

    def external_interface_reference(self, reference):
        """A verified external interface, including its generic definition."""
        if not reference or not reference[1].startswith('external::'):
            return False
        spelling = reference[1][10:]
        parts = generic_parts(spelling)
        if parts:
            spelling = parts[0]
            _, separator, arity = spelling.rpartition(chr(96))
            if not separator or not arity.isdecimal() or int(arity) != len(parts[1]):
                return False
        elif chr(96) in spelling:
            return False
        return (spelling not in self.types and
                self.external_types.get(spelling, (None,))[0] == 'interface')

    def constructed_cli_base_qualifier_safe(self, reference, name):
        """A known closed CLI class directly based on Object has no qualifier shadow."""
        if (not reference or not reference[1].startswith('external::') or
                name not in self.simple_type_names or not self.exact_closed_nominal_slot(reference[0], reference[1])):
            return False
        parts = generic_parts(reference[1])
        if not parts:
            return False
        definition = parts[0][10:]
        info = self.external_types.get(definition)
        obj = self.external_types.get('System.Object')
        # The indexed simple source type names are requested from the CLI
        # member inventory. Type substitutions cannot introduce new member
        # names; both complete nested-name tables must also exclude this name.
        return bool(info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                    definition not in self.types and len(info) > 15 and isinstance(info[15], (set, frozenset, list, tuple)) and
                    name not in info[2] and name not in info[15] and
                    obj and obj[0] == 'class' and not obj[1] and 'System.Object' not in self.types and
                    len(obj) > 15 and isinstance(obj[15], (set, frozenset, list, tuple)) and
                    name not in obj[2] and name not in obj[15])

    def unshadowed_qualifier(self, owner, name, methods=None, nonmethods=None, require_type_name=True):
        """Check inherited members, using the declaration prepass when needed."""
        pending, seen = [owner], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            if methods is None or nonmethods is None:
                if (current, name) in self.scalar_members:
                    return False
            elif (current, '.' + name) in methods or (current, '.' + name) in nonmethods:
                return False
            if current in self.incomplete_type_bases or current in self.base_types and not self.type_bases.get(current):
                return False
            for base in self.type_bases.get(current, ()):
                # Implementing an external interface does not introduce
                # its members into ordinary class member lookup. Only the
                # compiler-proved interface definition can bypass a shadow
                # check; generic class and unknown bases remain blockers.
                if (current in self.classes and self.external_interface_reference(base) and
                        (not require_type_name or name in self.simple_type_names)):
                    continue
                parent = self.resolve(base, base=True)
                if parent:
                    pending.append(parent)
                elif (require_type_name and (current, name) not in self.nested_names and
                      self.constructed_cli_base_qualifier_safe(base, name)):
                    continue
                elif (require_type_name and name not in self.simple_type_names) or not self.external_extension_safe(base, name):
                    return False
        return True

    def exact_callback_parameter(self, owner, name, method, raw, codec):
        """A unique same-class method whose base lookup cannot add candidates."""
        row = self.callback_parameters.get((owner, name))
        if not row or owner not in self.classes or (static_scope(method, raw, codec) and not row[1]):
            return None
        return row[0] if self.callback_group_safe(owner, name, method) else None

    def callback_group_safe(self, owner, name, method):
        if owner not in self.classes:
            return False
        # Reject an unknown base/member group. Source classes with no explicit
        # base still inherit Object, whose existing members cannot prove this.
        from csharp_extension_binding import OBJECT_MEMBERS
        # An unqualified simple-name lookup stops at the enclosing class's
        # declared method group; using-static members do not augment it.
        if name in OBJECT_MEMBERS or (owner, name) not in self.callback_parameter_groups and self.static_imports(method):
            return False
        pending, seen = [owner], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            if (current != owner and (current, name) in self.scalar_members or
                    current in self.incomplete_type_bases or
                    current in self.base_types and not self.type_bases.get(current)):
                return False
            for base in self.type_bases.get(current, ()):
                parent = self.resolve(base, base=True)
                if parent:
                    pending.append(parent)
                elif not self.external_extension_safe(base, name):
                    return False
        return True

    def simple_nameof_operand(self, invocation, method, owner, raw, codec, qualified=False):
        """Prove the contextual operator, not a user-defined method/delegate."""
        if owner not in self.kinds or invocation is None or invocation.type != 'invocation_expression' or method.type not in (
                'method_declaration', 'constructor_declaration', 'property_declaration', 'indexer_declaration'):
            return None
        function = invocation.child_by_field_name('function')
        if (not function or function.type != 'identifier' or
                raw[function.start_byte:function.end_byte].decode(codec) != 'nameof'):
            return None
        arguments = invocation.child_by_field_name('arguments')
        items = [item for item in arguments.named_children if item.type != 'comment'] if arguments else []
        values = [item for item in items[0].named_children if item.type != 'comment'] if len(items) == 1 and items[0].type == 'argument' else []
        if len(values) != 1 or values[0].type != ('member_access_expression' if qualified else 'identifier') or any(
                c.type in ('ref', 'out', 'in', ':') for c in items[0].children):
            return None
        lexical = local_names(method, raw, codec)
        anonymous = anonymous_shadows(invocation, method, raw, codec)
        if (lexical is None or anonymous is None or 'nameof' in lexical or 'nameof' in anonymous or
                self.static_imports(method)):
            return None
        current = owner
        while current:
            if ((current, 'nameof') in self.nested_names or 'nameof' in self.type_parameters.get(current, ()) or
                    not self.unshadowed_qualifier(current, 'nameof', require_type_name=False)):
                return None
            current = current.rpartition('+')[0]
        return values[0]

    def qualified_nameof_member_receiver(self, node, invocation, method, owner, raw, codec, aliases):
        """A direct source Type.Member symbol name, not a runtime static access."""
        if self.simple_nameof_operand(invocation, method, owner, raw, codec, qualified=True) != node:
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
            return None
        reference = self.source_type_qualifier_reference(qualifier, method, owner, raw, codec, aliases)
        target = self.resolve(reference)
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        key = target, spelling
        if (target not in self.classes or target in self.incomplete_type_bases or self.type_parameters.get(target) or
                key in self.nested_names or key in self.method_returns):
            return None
        value = self.scalar_members.get(key)
        if not value or not value[2] or not value[3]:
            return None
        # A public directly-declared member is accessible by nameof even
        # when it is not static. Preserve the existing read-edge policy.
        return ('static_field_constant', target) if value[1] else ('type', reference)

    def conversion_safe(self, values):
        for value in values:
            if not value or not value.startswith('@'):
                continue
            pending, seen = [self.resolve(('', value[1:]))], set()
            while pending:
                owner = pending.pop()
                if not owner or owner in seen:
                    continue
                if owner in self.user_conversions:
                    return False
                seen.add(owner)
                pending.extend(self.resolve(base) for base in self.type_bases.get(owner, ()))
        return True

    def add_type(self, owner, kind, base_list, reference, modifiers=(), parameters=()):
        self.type_parameters[owner] = tuple(parameters)
        self.kinds[owner] = kind
        if '+' in owner and ('public' in modifiers or 'internal' in modifiers) and 'private' not in modifiers:
            self.accessible_nested.add(owner)
        if '+' in owner and 'protected' in modifiers and 'private' not in modifiers:
            self.protected_nested.add(owner)
        if kind == 'class':
            self.classes.add(owner)
            if base_list:
                self.base_types.add(owner)
                self.bases[owner] = reference if owner not in self.bases else None
        elif base_list:
            self.base_types.add(owner)

    def add_class_interface_constraints(self, owner, node, raw, codec, aliases):
        """Record a single exact source type constraint per class parameter."""
        if owner not in self.classes or '+' in owner:
            return
        for clause in node.named_children:
            if clause.type != 'type_parameter_constraints_clause':
                continue
            parameter = next((c for c in clause.named_children if c.type == 'identifier'), None)
            constraints = [c for c in clause.named_children if c.type == 'type_parameter_constraint']
            if not parameter:
                continue
            name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
            if name not in self.type_parameters.get(owner, ()):
                continue
            # C<T> where T : C<T>, new() has a single effective class
            # bound. A constructor constraint introduces no member group.
            if (not clause.has_error and self.type_parameters.get(owner, ()) == (name,) and
                    len(constraints) in (1, 2) and
                    (len(constraints) == 1 or [c.type for c in constraints[1].named_children
                                               if c.type != 'comment'] == ['constructor_constraint'])):
                candidate = self.reference(constraints[0].child_by_field_name('type'), owner, node, raw, codec, aliases)
                expected = 'global::' + owner + '<!' + name + '>'
                key = owner, name
                if candidate and candidate[1] == expected and self.resolve(candidate) == owner:
                    self.recursive_class_constraints[key] = (
                        candidate if key not in self.recursive_class_constraints or
                        self.recursive_class_constraints[key] == candidate else None)
                else:
                    self.recursive_class_constraints[key] = None
            else:
                self.recursive_class_constraints[owner, name] = None
            kind = constraints[0].child_by_field_name('type') if len(constraints) == 1 and not clause.has_error else None
            reference = self.reference(kind, owner, node, raw, codec, aliases)
            target = self.resolve(reference)
            key = owner, name
            if target and not self.type_parameters.get(target) and '`' not in target and '+' not in target:
                self.class_interface_constraints[key] = target if key not in self.class_interface_constraints or self.class_interface_constraints[key] == target else None
            else:
                self.class_interface_constraints[key] = None

    def constrained_interface_member_receiver(self, receiver, caller):
        """Type of a direct class-slot receiver only for source member references."""
        if not receiver or receiver[0] != 'type':
            return None
        owner, spelling = receiver[1]
        if owner != caller or not re.fullmatch(r'![A-Za-z_]\w*', spelling):
            return None
        target = self.class_interface_constraints.get((owner, spelling[1:]))
        return target if target and self.kinds.get(target) == 'interface' and target not in self.base_types else None

    def finalize_class_bases(self):
        """A class listing an interface first has no explicit class base."""
        for owner in self.classes & self.base_types:
            reference = self.bases.get(owner)
            if not reference:
                continue
            if (self.external_interface_reference(reference) or
                    self.kinds.get(self.resolve(reference, base=True)) == 'interface'):
                self.base_types.remove(owner)
                self.bases.pop(owner, None)

    def add_method_return(self, owner, name, reference, static, supported, parameter_range, inherited=False):
        key = owner, name
        self.method_returns[key] = ((reference, static, parameter_range)
                                    if supported and parameter_range and key not in self.method_returns else None)
        if inherited and self.method_returns[key] is not None:
            self.inherited_method_returns.add(key)
        else:
            self.inherited_method_returns.discard(key)

    def inherited_call_return(self, owner, name):
        """A unique source method group along an otherwise unshadowed class chain."""
        current, seen, found = owner, set(), None
        while current:
            if current in seen or current not in self.classes or current in self.incomplete_type_bases:
                return None
            seen.add(current)
            key = current, name
            if key in self.method_returns:
                entry = self.method_returns[key]
                if found is not None or entry is None or (current != owner and key not in self.inherited_method_returns):
                    return None
                if current != owner and '!' in entry[0][1]:
                    return None
                found = entry
            elif key in self.scalar_members or key in self.nested_names:
                return None
            if current not in self.base_types:
                break
            reference = self.bases.get(current)
            parent = self.resolve(reference, base=True)
            if not parent:
                if reference and reference[1].startswith('external::') and self.external_extension_safe(reference, name):
                    break
                return None
            current = parent
        return found

    def nearest_source_method_group(self, owner, name, methods, nonmethods):
        """Find the first declared group along a proved direct source class path."""
        current, seen = owner, set()
        while current and current not in seen and current in self.classes:
            seen.add(current)
            if (current, name) in nonmethods or (current, name.removeprefix('.')) in self.nested_names:
                return None
            if (current, name) in methods:
                return current
            if current not in self.base_types:
                return None
            current = self.resolve(self.bases.get(current), base=True)
        return None

    def constructed_external_class_name_absent(self, reference, name):
        """A complete CLI generic class ancestry cannot hide a source group."""
        parts = generic_parts(reference[1]) if reference else None
        if not parts or not parts[0].startswith('external::'):
            return False
        current = parts[0][10:]
        arity = len(parts[1])
        seen = set()
        while current and current not in seen:
            if len(seen) >= 64:
                return False
            seen.add(current)
            info = self.external_types.get(current)
            match = re.search(r'`(\d+)$', current)
            if (not info or info[0] != 'class' or current in self.types or
                    (int(match.group(1)) if match else 0) != arity or
                    self.external_invocation_member_blocks(info, name, None)):
                return False
            generic_base = info[7][0] if len(info) >= 8 else None
            if current == 'System.Object':
                return not info[1] and not generic_base
            if not info[1]:
                return False
            if info[1][0] is None:
                if (not isinstance(generic_base, (tuple, list)) or len(generic_base) != 2 or
                        not isinstance(generic_base[0], str) or not isinstance(generic_base[1], (tuple, list)) or
                        not generic_base[1] or
                        not all(type(i) is int and 0 <= i < arity for i in generic_base[1])):
                    return False
                current, arity = generic_base[0], len(generic_base[1])
            elif generic_base:
                return False
            else:
                current, arity = info[1][0], 0
        return False

    def method_owner(self, owner, name, methods, nonmethods, mode, nearest_known_group=False):
        """Find a source declaration when the remaining base cannot hide it."""
        chain, seen = [], set()
        current = owner
        while current:
            if (current in seen or current not in self.kinds or nearest_known_group and (
                    current not in self.classes or current in self.incomplete_type_bases or
                    self.type_parameters.get(current))):
                return None
            seen.add(current)
            chain.append(current)
            if current not in self.base_types:
                break
            if current not in self.classes:
                return None
            reference = self.bases.get(current)
            base = self.resolve(reference, base=True)
            if not base:
                if (not nearest_known_group and mode in ('unqualified', 'this', 'typed') and
                        any((item, name) in methods for item in chain) and
                        not any(item in self.incomplete_type_bases for item in chain) and
                        self.constructed_external_class_name_absent(reference, name.removeprefix('.'))):
                    # New generic-base evidence permits lookup, not arity
                    # guessing. Full source signature applicability is required.
                    self.require_source_overload.update((item, name) for item in chain if (item, name) in methods)
                    break
                if reference and reference[1].startswith('external::') and self.external_extension_safe(reference, name.removeprefix('.')):
                    break
                if (reference and reference[1].startswith('external::') and
                        reference[1][10:] in self.external_types and
                        any((item, name) in methods for item in chain)):
                    # A viable source method takes precedence over external base methods.
                    self.require_source_overload.update((item, name) for item in chain if (item, name) in methods)
                    break
                return None
            if self.kinds.get(base) == 'interface':
                break
            if base not in self.classes:
                return None
            current = base
        if mode == 'base':
            chain = chain[1:]
        found = []
        for current in chain:
            if (current, name) in nonmethods or nearest_known_group and (
                    current, name.removeprefix('.')) in self.nested_names:
                return None
            if (current, name) in methods:
                found.append(current)
        # Multiple source groups need applicability proof from the caller.
        # Expose the nearest group only to the exact typed-call fallback,
        # after the same known receiver/base path has been established.
        return found[0] if len(found) == 1 or found and nearest_known_group and mode == 'typed' else None

    def declared_value_member(self, owner, name):
        """Find a known source value declaration before the full member pass."""
        seen = set()
        while owner and owner not in seen:
            seen.add(owner)
            key = owner, name
            if key in self.scalar_members:
                return owner
            if key in self.method_returns or key in self.nested_names or owner not in self.classes:
                return None
            owner = self.resolve(self.bases.get(owner), base=True)
        return None

    def member_owner(self, owner, name, methods, nonmethods):
        """Find the first source declaration, stopping at hidden or unknown members."""
        seen = set()
        while owner and owner not in seen:
            seen.add(owner)
            if (owner, name) in nonmethods:
                return owner
            if (owner, name) in methods or owner not in self.classes:
                return None
            owner = self.resolve(self.bases.get(owner), base=True)
            if owner not in self.classes:
                return None
        return None

    def local_declarations(self, block, raw, codec):
        """Index declarations once per block in source order."""
        if block not in self.block_locals:
            names = {}
            for statement in block.named_children:
                if statement.type != 'local_declaration_statement':
                    continue
                declaration = next((c for c in statement.named_children if c.type == 'variable_declaration'), None)
                if not declaration:
                    continue
                variables = [c for c in declaration.named_children if c.type == 'variable_declarator']
                for variable in variables:
                    name = variable.child_by_field_name('name')
                    if name:
                        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        names.setdefault(spelling, (statement, declaration, variables, variable))
            self.block_locals[block] = names
        return self.block_locals[block]

    def assigned_cross_section_local_reference(self, node, switch, blocks, method, owner, raw, codec, aliases):
        """A direct explicit switch local assigned in another section before use.

        The switch body shares local declaration scope across case sections.
        Only a plain nominal declaration and an unconditional earlier
        assignment in the receiver's innermost block participate; do not
        infer a declaration from an assignment or carry a preceding case's
        initialization into another case.
        """
        if (not blocks or switch.has_error or node.type != 'identifier' or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        block = blocks[0]
        if block.type != 'block' or block.has_error:
            return None
        # A direct statement assignment is unconditional for a later
        # statement reached in this block. No label can bypass it.
        assigned = False
        for statement in block.named_children:
            if statement.type == 'labeled_statement':
                return None
            if statement.end_byte > node.start_byte:
                continue
            if statement.type != 'expression_statement':
                continue
            values = [c for c in statement.named_children if c.type != 'comment']
            if len(values) != 1 or values[0].type != 'assignment_expression' or values[0].has_error:
                continue
            expression = values[0]
            lhs, rhs = expression.child_by_field_name('left'), expression.child_by_field_name('right')
            operator = expression.child_by_field_name('operator')
            if (lhs and lhs.type == 'identifier' and rhs and operator and operator.type == '=' and
                    raw[lhs.start_byte:lhs.end_byte].decode(codec).removeprefix('@') == spelling):
                assigned = True
        if not assigned:
            return None
        # Only a normal block/foreach/switch-section path is admitted. In
        # particular, a nested callback, pattern or query cannot borrow
        # this declaration proof from an enclosing switch.
        current, section = node.parent, None
        while current and current != switch:
            if current.type == 'switch_section':
                if section is not None:
                    return None
                section = current
            elif current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                body = current.child_by_field_name('body')
                if (not variable or variable.type != 'identifier' or not body or
                        not body.start_byte <= node.start_byte < body.end_byte or
                        raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling or
                        scope_shadows(current, spelling, raw, codec) is not False):
                    return None
            elif current.type in SCOPED_EXPRESSIONS or current.type == 'labeled_statement':
                return None
            current = current.parent
        if current != switch or not section or not section.parent or section.parent.type != 'switch_body':
            return None
        sibling_sections = [c for c in section.parent.named_children if c.type == 'switch_section']
        declaration_entry, declaration_section = None, None
        for sibling in sibling_sections:
            entry = self.local_declarations(sibling, raw, codec).get(spelling)
            if entry:
                if (declaration_entry is not None or sibling == section or sibling.end_byte > section.start_byte):
                    return None
                declaration_entry, declaration_section = entry, sibling
            else:
                names = local_names(sibling, raw, codec)
                if names is None or spelling in names:
                    return None
        if not declaration_entry:
            return None
        statement, declaration, variables, variable = declaration_entry
        kind = declaration.child_by_field_name('type')
        if (not kind or kind.type not in ('identifier', 'qualified_name', 'alias_qualified_name') or
                len(variables) != 1 or any(c.type not in ('variable_declaration', ';') for c in statement.children)):
            return None
        # Exclude other declaration forms in the declaring section, too.
        for child in declaration_section.named_children:
            if child == statement:
                continue
            names = local_names(child, raw, codec)
            if names is None or spelling in names:
                return None
        reference = self.reference(kind, owner, method, raw, codec, aliases)
        if not reference:
            return None
        target = reference[1]
        if target.startswith('external::'):
            info = self.external_types.get(target[10:])
            return reference if (info and info[0] in ('class', 'interface', 'struct') and
                                 target[10:] not in self.types) else None
        declared = self.resolve(reference)
        return reference if (declared and not self.type_parameters.get(declared) and
                             self.kinds.get(declared) in ('class', 'interface', 'record', 'struct')) else None

    def inherited_external_getter_reference(self, node, method, owner, raw, codec):
        """Read an implicit/this or explicit base public external getter."""
        if (not node or owner not in self.base_types or method.type not in (
                'method_declaration', 'constructor_declaration', 'property_declaration') or static_scope(method, raw, codec)):
            return None
        if node.type == 'identifier':
            shadows = local_names(method, raw, codec)
            if shadows is None or not self.implicit_member(node, method, owner, raw, codec, shadows):
                return None
            member = node
        elif node.type == 'member_access_expression':
            expression, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if not expression or expression.type not in ('this', 'base') or not member or member.type != 'identifier':
                return None
            if expression.type == 'base':
                # Explicit base lookup skips members declared by the current
                # class. Only a verified direct CLI class base is admitted;
                # unknown, generic and source bases use the ordinary resolver.
                if owner not in self.classes or owner in self.incomplete_type_bases:
                    return None
                current = node
                while current and current != method:
                    if current.type in ('lambda_expression', 'anonymous_method_expression') and any(
                            c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                            for c in current.named_children):
                        return None
                    current = current.parent
                if current != method:
                    return None
                base = self.bases.get(owner)
                if not base or not base[1].startswith('external::'):
                    return None
                name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                current, seen = base[1][10:], set()
                while current and current not in seen:
                    if current in self.types:
                        return None
                    seen.add(current)
                    info = self.external_types.get(current)
                    if not info or info[0] != 'class':
                        return None
                    if name in info[2]:
                        from csharp_method_candidates import SCALAR_TYPES
                        value = info[4].get(name) if len(info) > 4 else None
                        return (owner, '#' + value) if value in SCALAR_TYPES | {'object'} else None
                    current = info[1][0] if info[1] else None
                return None
        else:
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        return self.source_class_external_getter(owner, name, owner)

    def source_class_external_getter(self, current, name, caller):
        """Public CLI getter reached through an unhidden source class chain."""
        from csharp_method_candidates import SCALAR_TYPES
        seen = set()
        while current and current not in seen and current in self.classes:
            if (current in self.incomplete_type_bases or (current, name) in self.scalar_members or
                    (current, name) in self.members or (current, name) in self.method_returns or
                    (current, name) in self.nested_names or current not in self.base_types):
                return None
            seen.add(current)
            base = self.bases.get(current)
            if not base:
                return None
            if base[1].startswith('external::'):
                metadata = self.external_types.get(base[1][10:])
                if not metadata or metadata[0] != 'class':
                    return None
                value = self.external_member(base, name)
                if value in SCALAR_TYPES | {'object'}:
                    return caller, '#' + value
                if value and value.startswith('@external::') and value[11:] in self.external_types:
                    return caller, value[1:]
                return None
            current = self.resolve(base, base=True)
        return None

    def source_class_external_member_info(self, current, name):
        """Nearest unhidden CLI member declaration through a source class chain."""
        seen = set()
        while current and current not in seen and current in self.classes:
            if (current in self.incomplete_type_bases or (current, name) in self.scalar_members or
                    (current, name) in self.members or (current, name) in self.method_returns or
                    (current, name) in self.nested_names or current not in self.base_types):
                return None
            seen.add(current)
            base = self.bases.get(current)
            if not base:
                return None
            if base[1].startswith('external::'):
                target = base[1][10:]
                while target and target not in seen:
                    seen.add(target)
                    info = self.external_types.get(target)
                    if not info or target in self.types or info[0] != 'class':
                        return None
                    if name in info[2]:
                        return target, info
                    target = info[1][0] if info[1] else None
                return None
            current = self.resolve(base, base=True)
        return None

    def source_class_external_nominal_getter_exists(self, current, name):
        """Prove only an inherited instance property read, not its return type."""
        found = self.source_class_external_member_info(current, name)
        if not found:
            return False
        _, info = found
        # Exact PropertyMap/MethodSemantics proof of a unique public
        # instance nominal getter. Its nested return may be absent from
        # the public type catalog; do not infer that return type.
        value = info[24].get(name) if len(info) > 24 and info[24] else None
        return bool(value and value.startswith('@external::') and len(info) > 4 and info[4].get(name) == value)

    def source_class_point_to_client_value_read(self, current, name, argument):
        point = '@external::System.Drawing.Point'
        if (name != 'PointToClient' or argument != point or 'System.Drawing.Point' in self.types or
                self.external_types.get('System.Drawing.Point', (None,))[0] != 'struct'):
            return False
        found = self.source_class_external_member_info(current, name)
        if not found or found[0] != 'System.Windows.Forms.Control':
            return False
        info = found[1]
        shape = info[11].get(name) if len(info) > 11 and info[11] else None
        return bool(shape and shape[0] == point and tuple(tuple(row) for row in shape[1]) == ((point,),))

    def exact_external_getter_chain(self, node, method, owner, raw, codec, aliases, depth=0):
        """Prove a bounded external property chain through actual associated getters."""
        if not node or depth > 4 or node.has_error:
            return None
        if node.type == 'identifier':
            root = self.receiver(node, method, owner, raw, codec, aliases)
            ref = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            return ref if ref and ref[1].startswith('external::') and ref[1][10:] not in self.types else None
        if node.type != 'member_access_expression':
            return None
        receiver, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not member or member.type != 'identifier':
            return None
        base = self.exact_external_getter_chain(receiver, method, owner, raw, codec, aliases, depth + 1)
        if not base:
            return None
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        current, seen = base[1][10:], set()
        while current and current not in seen:
            seen.add(current)
            info = self.external_types.get(current)
            if (not info or current in self.types or info[0] not in ('class', 'struct') or
                    len(info) <= 15 or spelling in info[15]):
                return None
            if spelling in info[2]:
                value = info[24].get(spelling) if len(info) > 24 and info[24] else None
                if (value and value.startswith('@external::') and info[4].get(spelling) == value and
                        value[11:] in self.external_types and value[11:] not in self.types):
                    return owner, value[1:]
                return None
            current = info[1][0] if info[0] == 'class' and info[1] else None
        return None

    def rectangle_show_arguments(self, invocation, method, owner, raw, codec, aliases):
        """Prove RectangleToScreen(getter chain), int, booleans and Rectangle.Empty."""
        from csharp_scalar_binding import numeric_literal_type

        rectangle = '@external::System.Drawing.Rectangle'
        if invocation.has_error or method.type != 'method_declaration' or static_scope(method, raw, codec):
            return None
        args = invocation.child_by_field_name('arguments')
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        if len(rows) != 8 or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows):
            return None
        values = [[c for c in row.children if c.type != 'comment'] for row in rows]
        if any(len(value) != 1 or not value[0].is_named for value in values):
            return None
        values = [row[0] for row in values]
        first, width, empty = values[0], values[1], values[5]
        if (first.type != 'invocation_expression' or first.has_error or width.type != 'integer_literal' or
                numeric_literal_type(width.type, raw[width.start_byte:width.end_byte].decode(codec)) != 'int' or
                any(values[i].type != 'boolean_literal' for i in (2, 3, 4, 6, 7)) or
                empty.type != 'member_access_expression'):
            return None
        name = first.child_by_field_name('function')
        if (not name or name.type != 'identifier' or
                raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') != 'RectangleToScreen'):
            return None
        locals_, scoped = local_names(method, raw, codec), anonymous_shadows(name, method, raw, codec)
        if locals_ is None or scoped is None or 'RectangleToScreen' in locals_ or 'RectangleToScreen' in scoped:
            return None
        inner = first.child_by_field_name('arguments')
        entries = [c for c in inner.named_children if c.type != 'comment'] if inner else []
        if len(entries) != 1 or entries[0].type != 'argument' or entries[0].child_by_field_name('name'):
            return None
        operands = [c for c in entries[0].children if c.type != 'comment']
        if len(operands) != 1 or operands[0].type != 'member_access_expression':
            return None
        reference = self.exact_external_getter_chain(operands[0], method, owner, raw, codec, aliases)
        if not reference or '@' + reference[1] != rectangle:
            return None
        found = self.source_class_external_member_info(owner, 'RectangleToScreen')
        if not found or found[0] != 'System.Windows.Forms.Control':
            return None
        # The nearest external method proof also needs complete nested-
        # name absence through the derived external path.
        current, seen = owner, set()
        while current in self.classes and current not in seen:
            seen.add(current)
            base = self.bases.get(current)
            if not base:
                return None
            if base[1].startswith('external::'):
                current = base[1][10:]
                break
            current = self.resolve(base, base=True)
        while current and current not in seen:
            seen.add(current)
            row = self.external_types.get(current)
            if (not row or row[0] != 'class' or current in self.types or len(row) <= 15 or
                    'RectangleToScreen' in row[15]):
                return None
            if current == 'System.Windows.Forms.Control':
                break
            current = row[1][0] if row[1] else None
        if current != 'System.Windows.Forms.Control':
            return None
        info = found[1]
        group = info[48].get('RectangleToScreen') if len(info) > 48 and info[48] else None
        if (not group or len(group) != 1 or group[0][0] != rectangle or tuple(group[0][1]) != (rectangle,)):
            return None
        member = empty.child_by_field_name('name')
        if (not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'Empty' or
                self.static_external_member_value(empty, method, owner, raw, codec, aliases) != rectangle or
                'System.Drawing.Rectangle' in self.types or
                self.external_types.get('System.Drawing.Rectangle', (None,))[0] != 'struct'):
            return None
        return (rectangle, 'int', 'bool', 'bool', 'bool', rectangle, 'bool', 'bool')

    def exact_source_cli_class_upcast(self, source, formal):
        """Prove a direct source/CLR class ancestry conversion, not an operator."""
        prefix = '@external::'
        if (not source.startswith('@global::') or not formal.startswith(prefix) or
                any(c in source + formal for c in '<!~?[\x60')):
            return False
        target = formal[len(prefix):]
        if target in self.types or self.external_types.get(target, (None,))[0] != 'class':
            return False
        current, seen = self.resolve(('', source[1:])), set()
        while current in self.classes and current not in seen:
            if current in self.incomplete_type_bases or self.type_parameters.get(current) or current.startswith('file:'):
                return False
            seen.add(current)
            base = self.bases.get(current)
            if not base:
                return False
            if base[1].startswith('external::'):
                current = base[1][10:]
                break
            current = self.resolve(base, base=True)
        while current and current not in seen:
            info = self.external_types.get(current)
            if not info or current in self.types or info[0] != 'class':
                return False
            if current == target:
                return True
            seen.add(current)
            current = info[1][0] if info[1] else None
        return False

    def source_control_point_screen_result(self, invocation, method, owner, raw, codec, aliases):
        """Exact inherited Control.PointToScreen(Point) result with getter operand."""
        point = '@external::System.Drawing.Point'
        name = invocation.child_by_field_name('function') if invocation.type == 'invocation_expression' else None
        args = invocation.child_by_field_name('arguments') if name else None
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        parts = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') != 'PointToScreen' or
                len(parts) != 1 or parts[0].type != 'member_access_expression' or
                static_scope(method, raw, codec) or invocation.has_error or
                'System.Drawing.Point' in self.types or self.external_types.get('System.Drawing.Point', (None,))[0] != 'struct'):
            return None
        names, scoped = local_names(method, raw, codec), anonymous_shadows(name, method, raw, codec)
        if names is None or scoped is None or 'PointToScreen' in names or 'PointToScreen' in scoped:
            return None
        argument = self.exact_external_getter_chain(parts[0], method, owner, raw, codec, aliases)
        if not argument or '@' + argument[1] != point:
            return None
        found = self.source_class_external_member_info(owner, 'PointToScreen')
        if not found or found[0] != 'System.Windows.Forms.Control':
            return None
        # Prove nested name absence on every external class through Control.
        current, seen = owner, set()
        while current in self.classes and current not in seen:
            seen.add(current)
            base = self.bases.get(current)
            if not base:
                return None
            if base[1].startswith('external::'):
                current = base[1][10:]
                break
            current = self.resolve(base, base=True)
        while current and current not in seen:
            seen.add(current)
            row = self.external_types.get(current)
            if (not row or row[0] != 'class' or current in self.types or len(row) <= 15 or 'PointToScreen' in row[15]):
                return None
            if current == 'System.Windows.Forms.Control':
                break
            current = row[1][0] if row[1] else None
        if current != 'System.Windows.Forms.Control':
            return None
        info = found[1]
        group = info[48].get('PointToScreen') if len(info) > 48 and info[48] else None
        return point if group and len(group) == 1 and group[0][0] == point and tuple(group[0][1]) == (point,) else None

    def point_to_client_argument(self, invocation, method, owner, raw, codec, aliases):
        """One exact Cursor.Position point, including a same-name inherited Cursor getter."""
        args = invocation.child_by_field_name('arguments')
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        if len(rows) != 1 or rows[0].type != 'argument' or invocation.has_error:
            return None
        values = [c for c in rows[0].children if c.type != 'comment']
        value = values[0] if len(values) == 1 else None
        if not value or value.type != 'member_access_expression':
            return None
        point = '@external::System.Drawing.Point'
        if self.static_external_member_value(value, method, owner, raw, codec, aliases) == point:
            return point
        receiver, member = value.child_by_field_name('expression'), value.child_by_field_name('name')
        if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
                raw[receiver.start_byte:receiver.end_byte].decode(codec) != 'Cursor' or
                raw[member.start_byte:member.end_byte].decode(codec) != 'Position' or
                static_scope(method, raw, codec)):
            return None
        names, scoped = local_names(method, raw, codec), anonymous_shadows(receiver, method, raw, codec)
        cursor = 'System.Windows.Forms.Cursor'
        ref = self.reference(receiver, owner, method, raw, codec, aliases)
        inherited = self.source_class_external_getter(owner, 'Cursor', owner)
        info = self.external_types.get(cursor)
        if (names is None or scoped is None or 'Cursor' in names or 'Cursor' in scoped or
                not ref or ref[1] not in ('external::' + cursor, 'global::' + cursor) or
                inherited != (owner, 'external::' + cursor) or
                not self.source_class_external_nominal_getter_exists(owner, 'Cursor') or cursor in self.types or not info or
                info[0] != 'class' or 'Position' not in info[2] or len(info) <= 21 or
                info[21].get('Position') != point):
            return None
        return point

    def source_resource_reference(self, node, method, owner, raw, codec, aliases):
        """Exact using-var CLR class result from a sole named-argument source group."""
        from csharp_scalar_binding import scalar_arguments
        if node.type != 'identifier':
            return None
        called = self.local_bound_call_initializer(node, method, raw, codec, aliases)
        if not called or called.parent.type != 'member_access_expression':
            return None
        function = called.parent
        call = function.parent
        variable = call.parent if call and call.type == 'invocation_expression' else None
        declaration = variable.parent if variable and variable.type == 'variable_declarator' else None
        statement = declaration.parent if declaration and declaration.type == 'variable_declaration' else None
        if (not statement or statement.type != 'local_declaration_statement' or
                not any(c.type == 'using' for c in statement.children) or statement.has_error):
            return None
        # A resource declaration fixes the static type throughout its scope;
        # exclude captures, ambiguous/opaque declarations and aliases.
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        scopes = local_scope_ranges(method, raw, codec)
        shadow = anonymous_shadows(node, method, raw, codec)
        block = statement.parent
        if (not block or block.type != 'block' or scopes is None or shadow is None or spelling in shadow or
                [r for r in scopes.get(spelling, ()) if r[0] <= node.start_byte < r[1]] !=
                [(block.start_byte, block.end_byte)]):
            return None
        receiver = function.child_by_field_name('expression')
        if not receiver or receiver.type not in ('identifier','member_access_expression'):
            return None
        route = self.receiver(receiver, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(route, owner) if route and route[0] == 'type' else None
        if not reference:
            value = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            reference = (owner, value[1:]) if value and value.startswith('@global::') else None
        target = self.resolve(reference)
        name = raw[called.start_byte:called.end_byte].decode(codec).removeprefix('@')
        if (target not in self.classes or target in self.base_types or target in self.incomplete_type_bases or
                self.type_parameters.get(target) or target.startswith('file:') or '+' in target or
                (target,name) in self.members or (target,name) in self.nested_names):
            return None
        key = target,name
        rows = self.external_class_result_methods.get(key,())
        if len(rows) != 1 or len(self.nominal_result_methods.get(key,())) != 1:
            return None
        signature, value, accessible = rows[0]
        if (not accessible and target != owner or signature.generic_arity or signature.params or
                signature.constraints or any(signature.modes) or not value.startswith('@external::')):
            return None
        # A single named identity argument, all omitted parameters truly
        # optional; no dynamic, conversion, overload or extension speculation.
        values = scalar_arguments(call, method, raw, codec, self, owner, aliases)
        if (values is None or len(values) != 1 or len(values.names) != 1 or not values.names[0] or
                any(values.modes) or values.type_arguments or signature.names.count(values.names[0]) != 1):
            return None
        index = signature.names.index(values.names[0])
        if (signature[index] != values[0] or not values[0].startswith('@') or
                not self.exact_closed_nominal_slot(owner, values[0][1:]) or not all(optional for i,optional in enumerate(signature.optional) if i != index)):
            return None
        typename = value[11:]
        if typename in self.types or self.external_types.get(typename,(None,))[0] != 'class':
            return None
        # Prove the actual CLR resource contract, not merely the use of
        # using syntax. Complete metadata includes its implemented interfaces.
        ancestry = self.grouped_linq_ancestry(typename)
        if not ancestry or 'System.IDisposable' not in ancestry:
            return None
        return owner,value[1:]

    def external_expression_reference(self, node, method, owner, raw, codec, aliases, root=None):
        """Infer a known external value, optionally rooted in a contextual parameter."""
        from csharp_extension_binding import PRIMITIVES, captured_index_type
        from csharp_scalar_binding import numeric_literal_type

        if not node:
            return None
        if node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            return self.external_expression_reference(children[0], method, owner, raw, codec, aliases, root) if len(children) == 1 else None
        if root is None and node.type == 'cast_expression':
            return self.explicit_external_cast_reference(node, method, owner, raw, codec, aliases, object_only=True)
        if root is None and node.type == 'binary_expression':
            operator = node.child_by_field_name('operator')
            if not operator or operator.type != '-' or node.has_error:
                return None
            left = self.external_expression_reference(node.child_by_field_name('left'), method, owner, raw, codec, aliases)
            right = self.external_expression_reference(node.child_by_field_name('right'), method, owner, raw, codec, aliases)
            if not left or not right or left[1] != right[1] or not left[1].startswith('external::'):
                return None
            typename = left[1][10:]
            info = self.external_types.get(typename)
            if not info or info[0] != 'struct' or typename in self.types or len(info) <= 20:
                return None
            actual = '@' + left[1]
            matches = [result for result, args in info[20].get('op_Subtraction', ()) if tuple(args) == (actual, actual)]
            if len(matches) == 1:
                value = matches[0]
                if value.startswith('@external::') and value[11:] in self.external_types and value[11:] not in self.types:
                    return owner, value[1:]
            return None
        if root is None:
            inherited = self.inherited_external_getter_reference(node, method, owner, raw, codec)
            if inherited:
                return inherited
            if node.type in ('identifier', 'member_access_expression'):
                # Prepass nominal external field/property references do not
                # depend on the source-member maps being populated yet.
                nominal = self.linq_source_member_value(node, method, owner, raw, codec, aliases)
                if nominal and nominal.startswith('@external::') and (
                        nominal[11:] in self.external_types or self.concurrent_dictionary_slots((owner, nominal[1:]))):
                    return owner, nominal[1:]
            if node.type == 'member_access_expression':
                # Reuse the complete static nominal getter/type-qualifier
                # proof as a receiver root, including struct properties.
                static = self.static_external_member_value(node, method, owner, raw, codec, aliases)
                if static:
                    return owner, static[1:]
                receiver, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
                if receiver and member and member.type == 'identifier':
                    instance = self.receiver(receiver, method, owner, raw, codec, aliases)
                    ref = self.receiver_reference(instance, owner) if instance else None
                    target = self.resolve(ref)
                    if instance and instance[0] == 'iteration' and target and ref:
                        # The same proved foreach element type used for
                        # scalar getters also determines a closed nominal
                        # source member return type.
                        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                        value = self.scalar_member(target, name, owner, False, ref)
                        if value and value.startswith('@external::') and value[11:] in self.external_types:
                            return owner, value[1:]
                    if not target:
                        value = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
                        target = self.resolve((owner, value[1:])) if value and value.startswith('@global::') else None
                    if target in self.classes:
                        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
                        inherited = self.source_class_external_getter(target, name, owner)
                        if inherited:
                            return inherited
        if root is None and node.type == 'invocation_expression':
            factory = self.concurrent_dictionary_factory_reference(node, method, owner, raw, codec, aliases)
            if factory:
                return factory
            from csharp_scalar_binding import scalar_arguments
            from csharp_extension_binding import contextual_scalar_arguments
            function = node.child_by_field_name('function')
            if function and function.type == 'member_access_expression':
                receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
                operation = raw[name.start_byte:name.end_byte].decode(codec) if name and name.type == 'identifier' else ''
                if receiver and operation in ('AddDays', 'AddHours', 'AddYears'):
                    reference = self.external_expression_reference(receiver, method, owner, raw, codec, aliases)
                    if not reference or not reference[1].startswith('external::'):
                        value = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
                        reference = (owner, value[1:]) if value and value.startswith('@external::') else None
                    if operation != 'AddDays' and (not reference or reference[1] != 'external::System.DateTime'):
                        return None
                    values = scalar_arguments(node, method, raw, codec, self, owner, aliases)
                    if values is None and reference:
                        values = contextual_scalar_arguments(node, method, owner, raw, codec, self, aliases)
                    if (values is not None and not any(getattr(values, 'names', ())) and
                            not any(getattr(values, 'modes', ())) and not getattr(values, 'type_arguments', ())):
                        return self.external_nominal_method_result(reference, operation, values)
            return None
        if node.type == 'identifier':
            if root:
                return root[1] if raw[node.start_byte:node.end_byte].decode(codec) == root[0] else None
            receiver = self.receiver(node, method, owner, raw, codec, aliases)
            if (not receiver and node.parent and node.parent.type == 'member_access_expression' and
                    node.parent.child_by_field_name('expression') == node):
                resource = self.source_resource_reference(node, method, owner, raw, codec, aliases)
                if resource:
                    return resource
            if receiver and receiver[0] == 'iteration':
                # A proved nominal DataRow vector supplies the row type in
                # ordinary foreach scope. This retains [] provenance instead
                # of treating a keyed dictionary's value as an element.
                vector = receiver[1][0]
                reference = self.receiver_reference(vector, owner) if vector and vector[0] == 'type' else None
                if (reference and reference[1] == 'external::System.Data.DataRow[]' and
                        'System.Data.DataRow' not in self.types and
                        self.external_types.get('System.Data.DataRow', (None,))[0] == 'class'):
                    return owner, 'external::System.Data.DataRow'
            return receiver[1] if receiver and receiver[0] == 'type' else None
        if node.type not in ('member_access_expression', 'element_access_expression'):
            return None
        if root is None and node.type == 'element_access_expression':
            # A selected source indexer retains its declared CLR result type.
            # This is not an external indexer inferred from its key spelling.
            selected = self.source_indexer_result_reference(node, method, owner, raw, codec, aliases)
            if (selected and selected[1].startswith('external::') and
                    selected[1][10:] in self.external_types and selected[1][10:] not in self.types):
                return selected
            from csharp_extension_binding import dictionary_element_reference
            nominal = dictionary_element_reference(node, method, owner, raw, codec, self, aliases)
            if nominal and nominal[1].startswith(('external::', '#')):
                return nominal
        expression = node.child_by_field_name('expression')
        if (root is None and node.type == 'member_access_expression' and expression and
                expression.type == 'element_access_expression'):
            # Source indexer selection and property access must both be
            # proved before exposing an external class to extension binding.
            reference = self.source_indexer_result_reference(expression, method, owner, raw, codec, aliases)
            target = self.resolve(reference)
            name = node.child_by_field_name('name')
            if (target in self.classes and target not in self.incomplete_type_bases and
                    name and name.type == 'identifier'):
                spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                if (target, spelling) in self.scalar_members:
                    value = self.scalar_member(target, spelling, owner, False, reference)
                    if value and value.startswith('@external::') and value[11:] in self.external_types:
                        return owner, value[1:]
        base = self.external_expression_reference(node.child_by_field_name('expression'),
                                                  method, owner, raw, codec, aliases, root)
        if not base or not base[1].startswith('external::'):
            return None
        if node.type == 'member_access_expression':
            name = node.child_by_field_name('name')
            if not name or name.type != 'identifier':
                return None
            spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
            projected = self.concurrent_dictionary_projection_reference(base, spelling)
            if projected:
                return projected
            value = self.external_member(base, spelling)
        else:
            subscript = node.child_by_field_name('subscript')
            args = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
            if len(args) != 1 or args[0].type != 'argument' or args[0].child_by_field_name('name'):
                return None
            expressions = [c for c in args[0].named_children if c.type != 'comment']
            if len(expressions) != 1:
                return None
            key = expressions[0]
            spelling = raw[key.start_byte:key.end_byte].decode(codec)
            if key.type == 'integer_literal':
                kind = numeric_literal_type(key.type, spelling)
            elif key.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal'):
                kind = 'string' if not spelling.endswith('u8') else None
            else:
                kind = captured_index_type(key, method, owner, raw, codec, self, aliases)
            if kind not in ('int', 'string') and root is None:
                from csharp_scalar_binding import indexer_scalar_arguments
                values = indexer_scalar_arguments(node, method, owner, raw, codec, self, aliases)
                kind = values[0] if values and len(values) == 1 else None
            if kind not in ('int', 'string'):
                return None
            value = self.external_indexer(base, kind)
        if value in PRIMITIVES:
            return owner, '#' + value
        if value and value.startswith('@external::'):
            reference = owner, value[1:]
            if value[11:] in self.external_types or self.external_interface_sequence_element(reference, None):
                return reference
        return None

    def source_same_owner_list_argument(self, node, method, owner, raw, codec, aliases):
        """Exact declared List<T>, or same-owner instance List-return result."""
        from csharp_scalar_binding import scalar_arguments, own_fixed_capture_arguments
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        if node.type == 'identifier':
            direct = self.declared_nominal_collection_reference(
                node, method, owner, raw, codec, aliases, frozenset({list_name}), allow_nominal=True)
            if direct:
                return direct
            spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            current, call = node.parent, None
            while current and current != method:
                if current.type in SCOPED_EXPRESSIONS:
                    return None
                if current.type == 'block':
                    entry = self.local_declarations(current, raw, codec).get(spelling)
                    if entry:
                        statement, declaration, variables, variable = entry
                        kind = declaration.child_by_field_name('type')
                        if (not kind or kind.type != 'implicit_type' or statement.end_byte > node.start_byte or
                                len(variables) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                                any('var' in scope for scope in aliases.values()) or
                                any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                            return None
                        value_name = variable.child_by_field_name('name')
                        values = [c for c in variable.named_children if c != value_name and c.type != 'comment']
                        call = values[0] if len(values) == 1 else None
                        break
                current = current.parent
        else:
            call = node
        if (not call or call.type != 'invocation_expression' or call.has_error or
                owner not in self.classes or self.type_parameters.get(owner) or owner in self.base_types or
                owner in self.incomplete_type_bases):
            return None
        function = call.child_by_field_name('function')
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        name = function.child_by_field_name('name') if receiver else None
        if not receiver or not name or name.type != 'identifier':
            return None
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference or self.resolve(reference) != owner:
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        key = owner, spelling
        rows = self.grouped_source_returns.get(key, ())
        if (len(rows) != 1 or len(self.nominal_result_methods.get(key, ())) != 1 or
                key in self.nested_names or key in self.members):
            return None
        signature, value = rows[0]
        values = scalar_arguments(call, method, raw, codec, self, owner, aliases, nominal_context=True)
        if values is None and key in self.protected_virtual_list_returns:
            values = own_fixed_capture_arguments(call, method, raw, codec, self, owner, aliases)
        if (values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or
                getattr(values, 'type_arguments', ()) or tuple(values) != tuple(signature)):
            return None
        return owner, value[1:]

    def grouped_source_collection(self, node, method, owner, raw, codec, aliases):
        """Exact closed List/IEnumerable or a same-owner exact List-return call.

        Do not reinterpret the older array-shaped List encoding as a CLR
        array or assume an overload based on name/count alone.
        """
        from csharp_scalar_binding import scalar_arguments
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        if not node:
            return None
        direct = self.declared_nominal_collection_reference(node, method, owner, raw, codec, aliases,
                                                               frozenset({list_name, enumerable}), allow_nominal=True)
        if direct:
            return direct
        call = node
        if node.type == 'identifier':
            spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            current = node.parent
            while current and current != method:
                if current.type in SCOPED_EXPRESSIONS:
                    return None
                if current.type == 'block':
                    entry = self.local_declarations(current, raw, codec).get(spelling)
                    if entry:
                        statement, declaration, variables, variable = entry
                        kind = declaration.child_by_field_name('type')
                        if (not kind or kind.type != 'implicit_type' or statement.end_byte > node.start_byte or
                                any(c.type not in ('variable_declaration', ';') for c in statement.children) or
                                len(variables) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                                any('var' in scope for scope in aliases.values())):
                            return None
                        name = variable.child_by_field_name('name')
                        call = next((c for c in variable.named_children if c != name and c.type != 'comment'), None)
                        break
                current = current.parent
        if not call or call.type != 'invocation_expression' or call.has_error or owner in self.base_types or owner in self.incomplete_type_bases:
            return None
        resolved = self.receiver(call, method, owner, raw, codec, aliases)
        if not resolved or resolved[0] != 'call_result' or not self.receiver_reference(resolved, owner):
            return None
        declaring, spelling, _, _, _ = resolved[1]
        rows = self.grouped_source_returns.get((declaring, spelling))
        if declaring != owner or not rows or len(rows) != 1 or not rows[0]:
            return None
        signature, nominal = rows[0]
        values = scalar_arguments(call, method, raw, codec, self, owner, aliases, nominal_context=True)
        if (values is None or any(getattr(values, 'names', ())) or any(getattr(values, 'modes', ())) or
                getattr(values, 'type_arguments', ()) or tuple(values) != tuple(signature)):
            return None
        return owner, nominal[1:]

    def grouped_linq_ancestry(self, definition):
        """Complete nominal ancestry names for excluding other CLR receivers."""
        seen, pending = set(), [definition]
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            info = self.external_types.get(name)
            if not info or name in self.types or len(seen) >= 64:
                return None
            seen.add(name)
            generic = []
            if len(info) > 7:
                if info[7][0]:
                    generic.append(info[7][0])
                generic.extend(info[7][1])
            if sum(base is None for base in info[1]) != len(generic):
                return None
            pending.extend(base for base in info[1] if base is not None)
            pending.extend(base[0] for base in generic)
        return seen

    def grouped_linq_namespaces(self, node, owner, raw, codec):
        from csharp_extension_binding import visible_namespaces
        extensions = self.extension_bindings
        if (not extensions or not extensions.global_scope_complete or extensions.static_import or
                not self.source_extension_inventory_complete):
            return None
        root = node
        while root.parent:
            root = root.parent
        imports = set(extensions.imports)
        if self.implicit_collections:
            imports.add('System.Linq')
        return visible_namespaces(owner, root, raw, codec, imports, self, node)

    def grouping_element_reference(self, reference, operation=None):
        """IGrouping<TKey,TElement> is exactly IEnumerable<TElement>, never TKey."""
        grouping = 'System.Linq.IGrouping' + chr(96) + '2'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        parts = generic_parts(reference[1]) if reference else None
        info = self.external_types.get(grouping)
        if (not parts or parts[0] != 'external::' + grouping or len(parts[1]) != 2 or
                parts[1][0] != '#string' or not parts[1][1].startswith('global::') or
                not self.resolve((reference[0], parts[1][1])) or not info or info[0] != 'interface' or
                grouping in self.types or operation in info[2] or len(info) <= 7 or
                info[7][0] or len(info[7][1]) != 1 or info[7][1][0][0] != enumerable or
                tuple(info[7][1][0][1]) != (1,) or set(info[1]) != {None, 'System.Collections.IEnumerable'}):
            return None
        projected = reference[0], 'external::' + enumerable + '<' + parts[1][1] + '>'
        return (reference[0], parts[1][1]) if self.external_interface_sequence_element(projected, operation) == parts[1][1] else None

    def grouped_linq_element(self, reference, operation):
        if not reference:
            return None
        grouping = self.grouping_element_reference(reference, operation)
        if grouping:
            return grouping
        element = (self.external_interface_sequence_element(reference, operation) or
                   self.nominal_sequence_element('@' + reference[1], operation))
        return (reference[0], element) if element and element.startswith('global::') and self.resolve((reference[0], element)) else None

    def source_grouped_dictionary_extensions_absent(self, reference, namespaces):
        """Exclude exact visible DataTable/DataView extensions for a group sequence."""
        from csharp_assembly_types import valid_extension_namespace
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        parts = generic_parts(reference[1]) if reference else None
        extensions = self.extension_bindings
        if (not parts or parts[0] != 'external::' + enumerable or len(parts[1]) != 1 or
                self.external_interface_sequence_element(reference, 'ToDictionary') != parts[1][0] or
                not namespaces or not self.source_extension_inventory_complete or not extensions or
                not extensions.global_scope_complete or extensions.static_import):
            return False
        rows = extensions.methods.get('ToDictionary', ())
        if 'ToDictionary' in self.source_extension_names and not rows:
            return False
        classes = {'@external::System.Data.DataTable', '@external::System.Data.DataView'}
        for row in rows:
            if not valid_extension_namespace(row[0]):
                return False
            if row[0] not in namespaces:
                continue
            # A statically typed IEnumerable<T> interface cannot implicitly
            # convert to a DataTable or DataView class, nor can a user-defined
            # conversion be supplied to/from an interface. Do not assume
            # applicability from the same method name or generic arity.
            receiver = row[7]
            if (receiver not in classes or self.external_types.get(receiver[11:], (None,))[0] != 'class' or
                    receiver[11:] in self.types):
                return False
        return True

    def external_cast_predicate_element(self, reference):
        """An exact nondelegate external class slot in a framework Enumerable sequence."""
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        parts = generic_parts(reference[1]) if reference else None
        if (not parts or parts[0] != 'external::' + enumerable or len(parts[1]) != 1 or
                not parts[1][0].startswith('external::') or not self.exact_pair_slot(reference[0], parts[1][0])):
            return None
        original, seen = parts[1][0][10:], set()
        current = original
        # A lambda may have a natural delegate reference conversion to
        # Object/Delegate, or be converted to an expression tree. Exclude
        # these and unknown/custom-conversion classes before ruling out the
        # FirstOrDefault(defaultValue) competitor.
        forbidden = {'System.Object', 'System.Delegate', 'System.MulticastDelegate',
                     'System.Linq.Expressions.Expression', 'System.Linq.Expressions.LambdaExpression'}
        if original in forbidden:
            return None
        while current and current not in seen:
            info = self.external_types.get(current, ())
            if (not info or info[0] != 'class' or current in self.types or len(info) <= 14 or info[14] is not False):
                return None
            if current == 'System.Object':
                return reference[0], parts[1][0]
            if current in forbidden or not info[1] or not info[1][0]:
                return None
            seen.add(current)
            current = info[1][0]
        return None

    def grouped_linq_signature_proof(self, node, reference, operation, expected, owner, raw, codec, data_row=False, string_group_comparer=False, external_cast=False):
        """Select a single exact standard LINQ signature after all visible CLI collisions."""
        from collections import Counter
        if operation == 'ToDictionary':
            if not self.linq_framework_import_available(node, operation):
                return False
        elif not self.linq_operation_available(node, operation):
            return False
        namespaces = self.grouped_linq_namespaces(node, owner, raw, codec)
        if operation == 'ToDictionary' and not self.source_grouped_dictionary_extensions_absent(reference, namespaces):
            return False
        obj = self.external_types.get('System.Object')
        if (not namespaces or 'System.Linq' not in namespaces or not obj or len(obj) <= 29 or
                not isinstance(obj[22], (tuple, list, set, frozenset)) or not isinstance(obj[26], dict) or
                set(obj[26]) != set(obj[22]) or not isinstance(obj[29], dict)):
            return False
        origins, inventory = obj[26].get(operation), obj[29].get(operation)
        if (not isinstance(origins, (tuple, list)) or not isinstance(inventory, (tuple, list)) or
                any(not isinstance(entry, str) or entry.count('|') != 1 for entry in inventory)):
            return False
        candidates = [entry.split('|') for entry in inventory]
        if set(namespace for namespace, _ in candidates) != set(origins):
            return False
        definition = generic_parts(reference[1])[0][10:] if reference and generic_parts(reference[1]) else None
        ancestry = self.grouped_linq_ancestry(definition) if definition else None
        if data_row:
            row_collection = 'System.Data.EnumerableRowCollection' + chr(96) + '1'
            enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
            row = 'external::System.Data.DataRow'
            info = self.external_types.get(row_collection)
            if (operation != 'GroupBy' or operation in self.source_extension_names or
                    reference[1] != 'external::' + row_collection + '<' + row + '>' or
                    not info or info[0] != 'class' or len(info) <= 7 or
                    not any(projection[0] == enumerable and tuple(projection[1]) == (0,)
                            for projection in info[7][1]) or
                    not self.framework_receiver_definitions(reference, operation) or
                    self.external_types.get(row[10:], (None,))[0] != 'class' or row[10:] in self.types):
                return False
            element = owner, row
        elif external_cast:
            element = self.external_cast_predicate_element(reference) if operation in ('First', 'FirstOrDefault') else None
        else:
            element = self.grouped_linq_element(reference, operation)
        if not ancestry or not element:
            return False
        source_kind = self.external_types[definition][0]
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        queryable = 'System.Linq.IQueryable' + chr(96) + '1'
        parallel = 'System.Linq.ParallelQuery' + chr(96) + '1'
        immutable = 'System.Collections.Immutable.ImmutableArray' + chr(96) + '1'
        comparer = 'System.Collections.Generic.IEqualityComparer' + chr(96) + '1'
        source_type = self.resolve(element)
        if not data_row and not external_cast and (not source_type or self.kinds.get(source_type) not in ('class', 'record')):
            return False

        def no_implicit_operator(names):
            return all(self.external_types[name][0] == 'interface' or (
                len(self.external_types[name]) > 14 and self.external_types[name][14] is False) for name in names)

        def incompatible(formal, declaring):
            parts = generic_parts(formal)
            if not parts:
                return False
            nominal = parts[0]
            if nominal == queryable:
                return (queryable not in ancestry and self.external_types.get(queryable, (None,))[0] == 'interface' and
                        queryable not in self.types)
            if nominal == parallel:
                target = self.grouped_linq_ancestry(parallel)
                return bool(parallel not in ancestry and target and self.external_types[parallel][0] == 'class' and
                            (source_kind == 'interface' or (definition not in target and
                             no_implicit_operator(ancestry) and no_implicit_operator(target))))
            if source_kind == 'interface' and declaring == 'System.Linq.ImmutableArrayExtensions':
                if nominal == immutable:
                    return self.external_types.get(immutable, (None,))[0] == 'struct' and immutable not in self.types
                if nominal == immutable + '+Builder':
                    info = self.external_types.get(immutable)
                    # Decoder requires exact nested class metadata for this formal.
                    return bool(info and info[0] == 'struct' and immutable not in self.types)
            return False

        found = 0
        for declaring, count in Counter(declaring for namespace, declaring in candidates if namespace in namespaces).items():
            info = self.external_types.get(declaring)
            proofs = info[32].get(operation) if info and len(info) > 32 else None
            if not proofs or len(proofs) != count or declaring in self.types:
                return False
            for proof in proofs:
                if not proof or len(proof) != 3 or not proof[2]:
                    return False
                arity, result, formals = proof
                formals = tuple(formals)
                if len(formals) != len(expected[2]):
                    if formals[-1].endswith('[]'):
                        return False  # An unsupported params candidate could match.
                    continue
                if incompatible(formals[0], declaring):
                    continue
                if declaring != 'System.Linq.Enumerable' or formals[0] != enumerable + '<$0>':
                    return False
                signature = arity, result, formals
                if signature == expected:
                    found += 1
                    continue
                if string_group_comparer and operation == 'GroupBy':
                    # The exact StringComparer value cannot be either of
                    # the other three-argument selector delegates.
                    tick = chr(96)
                    group = 'System.Linq.IGrouping' + tick + '2'
                    fn = 'System.Func' + tick + '2'
                    fn3 = 'System.Func' + tick + '3'
                    competitors = (
                        (3, enumerable + '<' + group + '<$1,$2>>',
                         (enumerable + '<$0>', fn + '<$0,$1>', fn + '<$0,$2>')),
                        (3, enumerable + '<$2>',
                         (enumerable + '<$0>', fn + '<$0,$1>', fn3 + '<$1,' + enumerable + '<$0>,$2>')),
                    )
                    if (signature in competitors and all(
                            (info := self.external_types.get(t)) and info[0] == 'class' and t not in self.types and
                            len(info) > 14 and info[14] is False for t in ('System.StringComparer', fn, fn3)) and
                            all(self.external_types[t][1][:1] == ('System.MulticastDelegate',) for t in (fn, fn3))):
                        continue
                # FirstOrDefault(TSource defaultValue) cannot accept our
                # lambda for an exact nominal source class/record.
                if operation == 'FirstOrDefault' and signature == (1, '$0', (enumerable + '<$0>', '$0')):
                    continue
                # ToDictionary(keySelector, comparer) cannot accept a lambda
                # in place of the verified IEqualityComparer<TKey> interface.
                if (operation == 'ToDictionary' and signature == (2, 'System.Collections.Generic.Dictionary' + chr(96) + '2<$1,$0>',
                        (enumerable + '<$0>', 'System.Func' + chr(96) + '2<$0,$1>', comparer + '<$1>')) and
                        self.external_types.get(comparer, (None,))[0] == 'interface' and comparer not in self.types):
                    continue
                return False
        return found == 1

    def grouped_linq_call(self, node, operation, count, raw, codec):
        """Exact unqualified positional extension call with ordinary arguments."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        rows = [c for c in args.named_children if c.type != 'comment']
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != operation or
                not source or len(rows) != count or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows)):
            return None
        values = [[c for c in row.children if c.type != 'comment'] for row in rows]
        if any(len(row) != 1 or not row[0].is_named for row in values):
            return None
        return source, tuple(row[0] for row in values)

    def grouped_linq_lambda(self, node):
        if not node or node.type != 'lambda_expression' or node.has_error or any(c.type == 'async' for c in node.children):
            return None
        parameter, body = node.child_by_field_name('parameters'), node.child_by_field_name('body')
        return (parameter, body) if parameter and parameter.type == 'implicit_parameter' and body else None

    def grouped_linq_string_member(self, node, parameter, reference, owner, raw, codec):
        if not node or node.type != 'member_access_expression':
            return False
        root, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        return bool(root and root.type == 'identifier' and member and member.type == 'identifier' and
                    raw[root.start_byte:root.end_byte] == raw[parameter.start_byte:parameter.end_byte] and
                    self.scalar_member(self.resolve(reference), raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@'),
                                       owner, False, reference) == 'string')

    def grouped_linq_grouping_sequence(self, node, method, owner, raw, codec, aliases):
        if not node or node.type != 'invocation_expression':
            return None
        key = 'grouping', node.id, method.id, owner
        if key not in self.grouped_linq_cache:
            value = self.prove_grouped_linq_grouping_sequence(node, method, owner, raw, codec, aliases)
            if not value:
                return None
            self.grouped_linq_cache[key] = value
        return self.grouped_linq_cache[key]

    def prove_grouped_linq_grouping_sequence(self, node, method, owner, raw, codec, aliases):
        """A one-key GroupBy on an exact source sequence produces IGrouping<TKey,T>."""
        call = self.grouped_linq_call(node, 'GroupBy', 1, raw, codec)
        if not call:
            return None
        source, (selector,) = call
        shape = self.grouped_linq_lambda(selector)
        reference = self.grouped_source_collection(source, method, owner, raw, codec, aliases)
        element = self.grouped_linq_element(reference, 'GroupBy')
        if not shape or not element or not self.grouped_linq_string_member(shape[1], shape[0], element, owner, raw, codec):
            return None
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        grouping = 'System.Linq.IGrouping' + tick + '2'
        fn = 'System.Func' + tick + '2<$0,$1>'
        signature = 2, enumerable + '<' + grouping + '<$1,$0>>', (enumerable + '<$0>', fn)
        if not self.grouped_linq_signature_proof(node, reference, 'GroupBy', signature, owner, raw, codec):
            return None
        group = 'external::' + grouping + '<#string,' + element[1] + '>'
        if not self.grouping_element_reference((owner, group)):
            return None
        return owner, 'external::' + enumerable + '<' + group + '>'

    def grouped_linq_captured_string(self, node, method, owner, raw, codec, aliases):
        """A preceding captured var whose initializer is an exact CLI string getter."""
        if node.type != 'identifier':
            return False
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        shadows = anonymous_shadows(node, method, raw, codec)
        ranges = local_scope_ranges(method, raw, codec)
        if (shadows is None or spelling in shadows or not ranges or not ranges.get(spelling) or
                len(ranges[spelling]) != 1):
            return False
        current = node.parent
        while current and current != method:
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, variable = entry
                    kind = declaration.child_by_field_name('type')
                    if (not kind or kind.type != 'implicit_type' or len(variables) != 1 or
                            statement.end_byte > node.start_byte or self.global_var_alias or
                            'var' in self.simple_type_names or any('var' in scope for scope in aliases.values())):
                        return False
                    name = variable.child_by_field_name('name')
                    initializer = next((c for c in variable.named_children if c != name and c.type != 'comment'), None)
                    if not initializer or initializer.type != 'member_access_expression':
                        return False
                    reference = self.external_expression_reference(initializer, method, owner, raw, codec, aliases)
                    return bool(reference and reference[1] == '#string')
            current = current.parent
        return False

    def grouped_linq_predicate(self, selector, element, method, owner, raw, codec, aliases):
        from csharp_extension_binding import primitive_receiver
        shape = self.grouped_linq_lambda(selector)
        if not shape or shape[1].type != 'binary_expression':
            return False
        parameter, body = shape
        operator = body.child_by_field_name('operator')
        left, right = body.child_by_field_name('left'), body.child_by_field_name('right')
        if not operator or operator.type not in ('==', '!=') or not left or not right:
            return False
        for member, other in ((left, right), (right, left)):
            if not self.grouped_linq_string_member(member, parameter, element, owner, raw, codec):
                continue
            if other.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal'):
                if not raw[other.start_byte:other.end_byte].decode(codec).endswith('u8'):
                    return True
            if other.type in ('identifier', 'member_access_expression') and (primitive_receiver(
                    other, method, owner, raw, codec, self, aliases) == 'string' or
                    self.grouped_linq_captured_string(other, method, owner, raw, codec, aliases)):
                return True
        return False

    def grouped_linq_element_result(self, node, method, owner, raw, codec, aliases):
        if not node or node.type != 'invocation_expression':
            return None
        key = 'element', node.id, method.id, owner
        if key not in self.grouped_linq_cache:
            value = self.prove_grouped_linq_element_result(node, method, owner, raw, codec, aliases)
            if not value:
                return None
            self.grouped_linq_cache[key] = value
        return self.grouped_linq_cache[key]

    def prove_grouped_linq_element_result(self, node, method, owner, raw, codec, aliases):
        """First/FirstOrDefault from an exact statically typed IGrouping."""
        call = self.grouped_linq_call(node, 'First', 0, raw, codec)
        operation = 'First'
        if not call:
            call = self.grouped_linq_call(node, 'FirstOrDefault', 1, raw, codec)
            operation = 'FirstOrDefault'
        if not call or call[0].type != 'identifier':
            return None
        source, args = call
        root = self.receiver(source, method, owner, raw, codec, aliases)
        reference = root[1] if root and root[0] == 'type' else None
        element = self.grouping_element_reference(reference, operation)
        if not element or (args and not self.grouped_linq_predicate(args[0], element, method, owner, raw, codec, aliases)):
            return None
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1<$0>'
        formals = (enumerable,) + (('System.Func' + chr(96) + '2<$0,#bool>',) if args else ())
        return element if self.grouped_linq_signature_proof(node, reference, operation, (1, '$0', formals), owner, raw, codec) else None

    def grouped_linq_select_result(self, node, method, owner, raw, codec, aliases):
        if not node or node.type != 'invocation_expression':
            return None
        key = 'select', node.id, method.id, owner
        if key not in self.grouped_linq_cache:
            value = self.prove_grouped_linq_select_result(node, method, owner, raw, codec, aliases)
            if not value:
                return None
            self.grouped_linq_cache[key] = value
        return self.grouped_linq_cache[key]

    def prove_grouped_linq_select_result(self, node, method, owner, raw, codec, aliases):
        """Verify a grouped block selector with one dominating typed result and coalesce fallback."""
        call = self.grouped_linq_call(node, 'Select', 1, raw, codec)
        if not call:
            return None
        source, (selector,) = call
        shape = self.grouped_linq_lambda(selector)
        sequence = self.grouped_linq_grouping_sequence(source, method, owner, raw, codec, aliases)
        if not shape or not sequence or shape[1].type != 'block':
            return None
        parameter, body = shape
        grouping = self.framework_select_parameter_reference(node, sequence, method, owner, raw, codec,
                                                            self.grouped_linq_namespaces(node, owner, raw, codec))
        element = self.grouping_element_reference(grouping)
        if not element:
            return None
        statements = [c for c in body.named_children if c.type != 'comment']
        if len(statements) != 2 or statements[0].type != 'local_declaration_statement' or statements[1].type != 'return_statement':
            return None
        first, second = statements
        declaration = next((c for c in first.named_children if c.type == 'variable_declaration'), None)
        variables = [c for c in declaration.named_children if c.type == 'variable_declarator'] if declaration else []
        kind = declaration.child_by_field_name('type') if declaration else None
        if (not kind or kind.type != 'implicit_type' or len(variables) != 1 or
                any(c.type not in ('variable_declaration', ';') for c in first.children) or
                self.global_var_alias or 'var' in self.simple_type_names or any('var' in scope for scope in aliases.values())):
            return None
        variable = variables[0]
        name = variable.child_by_field_name('name')
        initializer = next((c for c in variable.named_children if c != name and c.type != 'comment'), None)
        returns = [c for c in second.named_children if c.type != 'comment']
        if not name or name.type != 'identifier' or len(returns) != 1 or returns[0].type != 'binary_expression':
            return None
        expression = returns[0]
        op = expression.child_by_field_name('operator')
        left, right = expression.child_by_field_name('left'), expression.child_by_field_name('right')
        first_call = self.grouped_linq_call(initializer, 'FirstOrDefault', 1, raw, codec)
        fallback = self.grouped_linq_call(right, 'First', 0, raw, codec)
        if (not op or op.type != '??' or not left or left.type != 'identifier' or
                raw[left.start_byte:left.end_byte] != raw[name.start_byte:name.end_byte] or not first_call or not fallback or
                any(call[0].type != 'identifier' or raw[call[0].start_byte:call[0].end_byte] != raw[parameter.start_byte:parameter.end_byte]
                    for call in (first_call, fallback))):
            return None
        if (self.grouped_linq_element_result(initializer, method, owner, raw, codec, aliases) != element or
                self.grouped_linq_element_result(right, method, owner, raw, codec, aliases) != element):
            return None
        return owner, 'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<' + element[1] + '>'

    def grouped_linq_filtered_sequence(self, node, method, owner, raw, codec, aliases):
        """A preceding var initialized by a verified group selector retains IEnumerable<T>."""
        if not node or node.type != 'identifier':
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        current = node.parent
        while current and current != method:
            if current.type in SCOPED_EXPRESSIONS:
                return None
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, variable = entry
                    kind = declaration.child_by_field_name('type')
                    if (not kind or kind.type != 'implicit_type' or statement.end_byte > node.start_byte or
                            any(c.type not in ('variable_declaration', ';') for c in statement.children) or
                            len(variables) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                            any('var' in scope for scope in aliases.values())):
                        return None
                    name = variable.child_by_field_name('name')
                    initializer = next((c for c in variable.named_children if c != name and c.type != 'comment'), None)
                    return self.grouped_linq_select_result(initializer, method, owner, raw, codec, aliases)
            current = current.parent
        return None

    def grouped_linq_parameter_reference(self, invocation, expression, operation, method, owner, raw, codec, aliases):
        if operation == 'FirstOrDefault':
            call = self.grouped_linq_call(invocation, operation, 1, raw, codec)
            return self.grouped_linq_element_result(invocation, method, owner, raw, codec, aliases) if call and call[1][0] == expression else None
        if operation not in ('Select', 'ToDictionary'):
            return None
        call = self.grouped_linq_call(invocation, operation, 1 if operation == 'Select' else 2, raw, codec)
        if not call or expression not in call[1]:
            return None
        source, selectors = call
        sequence = (self.grouped_linq_grouping_sequence(source, method, owner, raw, codec, aliases) if operation == 'Select' else None)
        if not sequence:
            sequence = self.grouped_linq_filtered_sequence(source, method, owner, raw, codec, aliases)
        if not sequence:
            return None
        if operation == 'Select':
            return self.framework_select_parameter_reference(invocation, sequence, method, owner, raw, codec,
                                                             self.grouped_linq_namespaces(invocation, owner, raw, codec))
        element = self.grouped_linq_element(sequence, operation)
        shapes = [self.grouped_linq_lambda(selector) for selector in selectors]
        if not element or not all(shape and self.grouped_linq_string_member(shape[1], shape[0], element, owner, raw, codec) for shape in shapes):
            return None
        tick = chr(96)
        signature = (3, 'System.Collections.Generic.Dictionary' + tick + '2<$1,$2>',
                     ('System.Collections.Generic.IEnumerable' + tick + '1<$0>', 'System.Func' + tick + '2<$0,$1>',
                      'System.Func' + tick + '2<$0,$2>'))
        return element if self.grouped_linq_signature_proof(invocation, sequence, operation, signature, owner, raw, codec) else None

    def linq_element_result(self, invocation, method, owner, raw, codec, aliases):
        """A verified framework LINQ element result, not a collection or bool."""
        function = invocation.child_by_field_name('function')
        args = invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        name, collection = function.child_by_field_name('name'), function.child_by_field_name('expression')
        operation = raw[name.start_byte:name.end_byte].decode(codec) if name and name.type == 'identifier' else ''
        if operation not in ('First', 'FirstOrDefault', 'Last', 'LastOrDefault', 'Single', 'SingleOrDefault') or not collection:
            return None
        if operation in ('First', 'FirstOrDefault'):
            grouped = self.grouped_linq_element_result(invocation, method, owner, raw, codec, aliases)
            if grouped:
                return grouped
        arguments = [c for c in args.named_children if c.type != 'comment']
        if not arguments:
            # The zero-argument framework overload returns exactly TSource.
            # Prove the collection and exclude source LINQ/member competing
            # declarations before treating a result as a source receiver.
            if not self.linq_operation_available(invocation, operation):
                return None
            root = self.declared_linq_collection(collection, method, owner, raw, codec, aliases, operation)
            reference = self.receiver_reference(root, owner) if root else None
            if reference and reference[1].endswith('[]') and self.resolve((reference[0], reference[1][:-2])):
                return reference[0], reference[1][:-2]
            # The exact inherited ConcurrentBag<T> getter retains its
            # closed nominal slots. Verify full CLI IEnumerable<T>
            # ancestry, rather than treating an arbitrary generic as a list.
            root = self.receiver(collection, method, owner, raw, codec, aliases)
            reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            nominal = ('@' + reference[1] if reference and reference[1].startswith('external::') else
                       self.linq_source_member_value(collection, method, owner, raw, codec, aliases))
            bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
            parts = generic_parts(nominal) if nominal else None
            if not parts or parts[0] != '@external::' + bag:
                return None
            element = self.nominal_sequence_element(nominal, operation, allow_bag=True)
            return (owner, element) if element and element.startswith('global::') and self.resolve((owner, element)) else None
        if len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name'):
            return None
        children = [c for c in arguments[0].children if c.type != 'comment']
        if len(children) != 1 or children[0].type != 'lambda_expression':
            return None
        parameter = children[0].child_by_field_name('parameters')
        if not parameter or parameter.type != 'implicit_parameter':
            return None
        iteration = self.linq_parameter(children[0], method, owner, raw, codec, aliases)
        if not iteration:
            return None
        pair = self.receiver_reference(iteration, owner)
        if pair:
            return pair
        # An exact source element of a verified framework predicate has
        # the same result type for First/Last/Single and OrDefault variants.
        if iteration[0] == 'linq_iteration':
            root, caller, operation = iteration[1]
            reference = self.receiver_reference(root, caller)
            if (reference and reference[1].endswith('[]') and
                    self.resolve((reference[0], reference[1][:-2]))):
                return reference[0], reference[1][:-2]
        return None

    def add_source_action_method(self, owner, name, node, raw, codec, aliases, bounds, accessible):
        """Record only a unique own instance Action<T> signature."""
        key = owner, name
        row = None
        modifiers = {raw[c.start_byte:c.end_byte].decode(codec) for c in node.named_children if c.type == 'modifier'}
        parameters = node.child_by_field_name('parameters')
        items = [c for c in parameters.named_children if c.type == 'parameter'] if parameters else []
        if (bounds == (1, 1) and len(items) == 1 and 'static' not in modifiers and
                not any(c.type in ('type_parameter_list', 'explicit_interface_specifier') for c in node.named_children) and
                not any(c.type in ('modifier', '=') for c in items[0].children)):
            kind = items[0].child_by_field_name('type')
            value = (self.external_value_type(kind, raw, codec, owner, node, aliases, allow_open=True)
                     if kind and kind.type in ('generic_name', 'qualified_name') else None)
            parts = generic_parts(value) if value else None
            action = 'System.Action' + chr(96) + '1'
            info = self.external_types.get(action)
            if (parts and parts[0] == '@external::' + action and len(parts[1]) == 1 and
                    info and info[0] == 'class' and info[1][:1] == ('System.MulticastDelegate',) and action not in self.types):
                row = parts[1][0], accessible
        self.source_action_methods[key] = row if key not in self.source_action_methods else None
        # A direct forwarding callback can apply a unique instance method
        # with the same class slot and only omitted ordinary boolean tails.
        # Record all duplicates as blockers, including unsupported overloads.
        slots = self.type_parameters.get(owner, ())
        forwarded = None
        if (len(slots) == 1 and bounds and bounds[0] == 1 and 1 <= bounds[1] <= 4 and
                'public' in modifiers and 'static' not in modifiers and not node.has_error and
                not any(c.type in ('type_parameter_list','explicit_interface_specifier') for c in node.named_children)):
            from csharp_scalar_binding import scalar_signature
            sig = scalar_signature(node, raw, codec, bindings=self, owner=owner, aliases=aliases)
            if (sig and not sig.generic_arity and not sig.params and not any(sig.modes) and
                    sig[0] == '!' + slots[0] and all(t == 'bool' for t in sig[1:]) and
                    not sig.optional[0] and all(sig.optional[1:])):
                forwarded = tuple(sig)
        if len(slots) == 1:
            self.source_slot_callback_methods[key] = forwarded if key not in self.source_slot_callback_methods else None

    def bind_external_event_lambda(self, node, method, owner, raw, codec, aliases):
        """Use verified CLI Event/MethodSemantics and delegate Invoke parameter types."""
        from csharp_method_candidates import SCALAR_TYPES

        operator = node.child_by_field_name('operator')
        left, right = node.child_by_field_name('left'), node.child_by_field_name('right')
        if not operator or operator.type not in ('+=', '-=') or not left or not right or (
                left.type != 'member_access_expression' or right.type != 'lambda_expression' or node.has_error):
            return
        receiver, name = left.child_by_field_name('expression'), left.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return
        reference = self.external_expression_reference(receiver, method, owner, raw, codec, aliases)
        if not reference or not reference[1].startswith('external::'):
            return
        current = reference[1][10:]
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        seen, delegate = set(), None
        while current and current not in seen:
            seen.add(current)
            info = self.external_types.get(current)
            if not info or info[0] != 'class' or current in self.types:
                return
            if len(info) > 18 and info[18].get(spelling):
                delegate = info[18][spelling]
                break
            if spelling in info[2]:
                return
            current = info[1][0] if info[1] else None
        if not delegate:
            return
        info = self.external_types.get(delegate)
        if (not info or info[0] != 'class' or info[1][:1] != ('System.MulticastDelegate',) or
                delegate in self.types or len(info) <= 19):
            return
        values = info[19]
        parameters = right.child_by_field_name('parameters')
        if not parameters:
            return
        names = []
        if parameters.type == 'implicit_parameter':
            names.append(raw[parameters.start_byte:parameters.end_byte].decode(codec).removeprefix('@'))
        elif parameters.type == 'parameter_list':
            for parameter in parameters.named_children:
                if (parameter.type != 'parameter' or parameter.child_by_field_name('type') or
                        any(c.type == 'modifier' for c in parameter.named_children)):
                    return
                name = parameter.child_by_field_name('name')
                if not name or name.type != 'identifier':
                    return
                names.append(raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))
        else:
            return
        if len(names) != len(values) or len(set(names)) != len(names):
            return
        result = {}
        for name, value in zip(names, values):
            if value in SCALAR_TYPES | {'object'}:
                result[name] = owner, '#' + value
            elif value.startswith('@external::') and value[11:] in self.external_types and value[11:] not in self.types:
                result[name] = owner, value[1:]
            else:
                return
        self.contextual_event_parameters[right.id] = result

    @staticmethod
    def enclosing_method_for_local_constraint(method):
        """A non-generic local function may use an enclosing method's T slot."""
        if (method.type != 'local_function_statement' or
                any(c.type == 'type_parameter_list' for c in method.named_children)):
            return None
        current = method.parent
        while current:
            if current.type == 'method_declaration':
                return current
            if current.type in ('lambda_expression', 'anonymous_method_expression',
                                'local_function_statement', 'query_expression',
                                'class_declaration', 'struct_declaration', 'interface_declaration',
                                'record_declaration'):
                return None
            current = current.parent
        return None

    def constrained_materialized_foreach_reference(self, node, loop, method, owner, raw, codec, aliases):
        """Effective source class of var item in an exact open-T framework ToList."""
        from csharp_extension_binding import open_formal_parameter, single_source_class_constraint

        bound = single_source_class_constraint(method, owner, raw, codec, self, aliases)
        kind, variable, body = (loop.child_by_field_name(field) for field in ('type', 'left', 'body'))
        if (not bound or not kind or kind.type != 'implicit_type' or not variable or
                variable.type != 'identifier' or not body or not body.start_byte <= node.start_byte < body.end_byte or
                loop.has_error or self.global_var_alias or 'var' in self.simple_type_names or
                any('var' in scope for scope in aliases.values())):
            return None
        slot, effective = bound
        target = self.resolve((owner, effective[1:]))
        if target not in self.classes or target in self.incomplete_type_bases or self.type_parameters.get(target):
            return None

        def spelling(part):
            return raw[part.start_byte:part.end_byte].decode(codec).removeprefix('@') if part else None

        # The inferred foreach variable must be a unique declaration in
        # this lexical body, not a malformed reuse of an outer local.
        name = spelling(variable)
        parameters = method.child_by_field_name('parameters')
        if parameters and any(p.type == 'parameter' and spelling(p.child_by_field_name('name')) == name
                              for p in parameters.named_children):
            return None
        current = loop.parent
        while current and current != method:
            if current.type == 'block' and name in self.local_declarations(current, raw, codec):
                return None
            if current.type == 'foreach_statement':
                outer = current.child_by_field_name('left')
                if not outer or outer.type != 'identifier' or spelling(outer) == name:
                    return None
            elif current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, name, raw, codec) is not False:
                return None
            elif current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                  'query_expression', 'switch_statement', 'labeled_statement'):
                return None
            current = current.parent
        if current != method:
            return None

        collection = loop.child_by_field_name('right')
        if not collection:
            return None
        invocation = collection
        if collection.type == 'identifier':
            local_name = spelling(collection)
            current, entry = collection.parent, None
            while current and current != method:
                if current.type == 'block':
                    entry = self.local_declarations(current, raw, codec).get(local_name)
                    if entry:
                        break
                elif current.type == 'foreach_statement':
                    v = current.child_by_field_name('left')
                    if not v or v.type != 'identifier' or spelling(v) == local_name:
                        return None
                elif current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                        current, local_name, raw, codec) is not False:
                    return None
                elif current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                      'query_expression', 'switch_statement', 'labeled_statement'):
                    return None
                current = current.parent
            if not entry:
                return None
            statement, declaration, variables, local = entry
            declared = declaration.child_by_field_name('type')
            scopes = local_scope_ranges(method, raw, codec)
            ranges = scopes.get(local_name) if scopes else None
            visible = [bounds for bounds in ranges or () if bounds[0] <= collection.start_byte < bounds[1]]
            if (visible != [(current.start_byte, current.end_byte)] or statement.end_byte > collection.start_byte or
                    statement.has_error or not declared or declared.type != 'implicit_type' or len(variables) != 1 or
                    any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                return None
            local_name_node = local.child_by_field_name('name')
            invocation = next((c for c in local.named_children if c != local_name_node and c.type != 'comment'), None)
        if not invocation or invocation.type != 'invocation_expression':
            return None
        function = invocation.child_by_field_name('function')
        source = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        if (not open_formal_parameter(source, method, owner, raw, codec, self, aliases, slot, enumerable) or
                not self.external_extension_safe((owner, 'external::' + enumerable), 'ToList') or
                not self.framework_tolist_candidates_available(invocation, owner, raw, codec)):
            return None

        # ToList's exact standard generic signature retains the method
        # slot T. Prove List<VAR0> -> IEnumerable<VAR0> and enumerator
        # Current<VAR0> structurally; never close T to its constraint.
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        iterator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        li, en, it = (self.external_types.get(t) for t in (list_name, enumerable, iterator))
        ancestry = li[7] if li and len(li) > 7 else None
        enumeration = en[13] if en and len(en) > 13 else None
        getters = it[8] if it and len(it) > 8 else None
        if (not li or li[0] != 'class' or not en or en[0] != 'interface' or
                not it or it[0] != 'interface' or any(t in self.types for t in (list_name, enumerable, iterator)) or
                not isinstance(ancestry, (list, tuple)) or len(ancestry) != 2 or
                not isinstance(ancestry[1], (list, tuple)) or
                any(not isinstance(row, (list, tuple)) or len(row) != 2 or
                    not isinstance(row[1], (list, tuple)) for row in ancestry[1]) or
                sum(definition == enumerable and tuple(slots) == (0,) for definition, slots in ancestry[1]) != 1 or
                not isinstance(enumeration, (list, tuple)) or len(enumeration) != 2 or
                enumeration[0] != iterator or not isinstance(enumeration[1], (list, tuple)) or
                tuple(enumeration[1]) != (0,) or not isinstance(getters, dict) or getters.get('Current') != 0):
            return None
        return owner, effective[1:]

    def constrained_method_receiver_reference(self, node, method, owner, raw, codec, aliases):
        """A declared method type parameter with one exact source class bound.

        Return only for instance method lookup; this is the effective base
        type of the parameter, not the identity of its runtime receiver.
        """
        if node.type != 'identifier':
            return None
        constraint_method = (method if method.type == 'method_declaration' else
                             self.enclosing_method_for_local_constraint(method))
        if not constraint_method:
            return None
        local_function = constraint_method != method
        parameters = next((c for c in constraint_method.named_children if c.type == 'type_parameter_list'), None)
        if not parameters:
            return None

        def spelling(n):
            return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n else None

        name = spelling(node)
        current, kind = node.parent, None
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                'query_expression', 'switch_statement', 'labeled_statement'):
                return None
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier':
                    return None
                if spelling(variable) == name:
                    return (None if local_function else
                            self.constrained_materialized_foreach_reference(node, current, method, owner, raw, codec, aliases))
            if current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, name, raw, codec) is not False:
                return None
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(name)
                if entry:
                    statement, declaration, _, _ = entry
                    if (local_function or statement.end_byte > node.start_byte or
                            any(c.type == 'modifier' for c in statement.named_children)):
                        return None
                    kind = declaration.child_by_field_name('type')
                    break
            current = current.parent
        if kind is None:
            arguments = method.child_by_field_name('parameters')
            matches = [p for p in arguments.named_children if p.type == 'parameter' and
                       spelling(p.child_by_field_name('name')) == name] if arguments else []
            kind = (matches[0].child_by_field_name('type') if len(matches) == 1 and
                    (not local_function or not any(c.type == 'modifier' for c in matches[0].named_children))
                    else None)
        if not kind or kind.type != 'identifier':
            return None
        parameter = spelling(kind)
        if not any(p.type == 'type_parameter' and spelling(p.child_by_field_name('name')) == parameter
                   for p in parameters.named_children):
            return None
        clauses = [c for c in constraint_method.named_children if c.type == 'type_parameter_constraints_clause' and
                   c.named_children and spelling(c.named_children[0]) == parameter]
        if len(clauses) != 1:
            return None
        constraints = [c for c in clauses[0].named_children[1:] if c.type != 'comment']
        # An interface or a second effective constraint can introduce
        # another member group. Keep this proof to one source class.
        if len(constraints) != 1 or constraints[0].type != 'type_parameter_constraint':
            return None
        parts = [c for c in constraints[0].named_children if c.type != 'comment']
        if len(parts) != 1 or parts[0].type not in ('identifier', 'qualified_name', 'alias_qualified_name'):
            return None
        reference = self.reference(parts[0], owner, constraint_method, raw, codec, aliases)
        target = self.resolve(reference)
        if (target not in self.classes or target in self.incomplete_type_bases or self.type_parameters.get(target)):
            return None
        return owner, 'global::' + target.replace('+', '.')

    def constrained_local_function_arguments(self, invocation, method, owner, raw, codec, aliases):
        """One bool and a closed captured List<T> on a proved outer-T receiver."""
        outer = self.enclosing_method_for_local_constraint(method)
        if (not outer or invocation.has_error or any(
                c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                for c in method.named_children)):
            return None
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        member = function.child_by_field_name('name') if function else None
        if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
                not self.constrained_method_receiver_reference(receiver, method, owner, raw, codec, aliases)):
            return None
        args = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
        if len(args) != 2:
            return None
        values = []
        for arg in args:
            parts = [c for c in arg.children if c.type != 'comment']
            if arg.type != 'argument' or arg.child_by_field_name('name') or len(parts) != 1 or not parts[0].is_named:
                return None
            values.append(parts[0])
        flag, capture = values
        parameters = method.child_by_field_name('parameters')
        if flag.type != 'boolean_literal':
            if flag.type != 'identifier' or not parameters:
                return None
            spelling = raw[flag.start_byte:flag.end_byte].decode(codec).removeprefix('@')
            matches = [p for p in parameters.named_children if p.type == 'parameter' and
                       (n := p.child_by_field_name('name')) and
                       raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == spelling]
            if len(matches) != 1 or self.receiver(flag, method, owner, raw, codec, aliases) != ('type', (owner, '#bool')):
                return None
        if capture.type != 'identifier':
            return None
        spelling = raw[capture.start_byte:capture.end_byte].decode(codec).removeprefix('@')
        locals_, scoped = local_names(method, raw, codec), anonymous_shadows(capture, method, raw, codec)
        if locals_ is None or scoped is None or spelling in locals_ or spelling in scoped:
            return None
        current = capture.parent
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                'query_expression', 'switch_statement', 'labeled_statement'):
                return None
            if current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, spelling, raw, codec) is not False:
                return None
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                    return None
            current = current.parent
        if current != method:
            return None
        current = method.parent
        while current and current != outer:
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, variable = entry
                    scopes = local_scope_ranges(outer, raw, codec)
                    ranges = scopes.get(spelling) if scopes else None
                    visible = [bounds for bounds in ranges or () if bounds[0] <= method.start_byte < bounds[1]]
                    if (visible != [(current.start_byte, current.end_byte)] or statement.end_byte > method.start_byte or
                            statement.has_error or len(variables) != 1 or
                            any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                        return None
                    kind = declaration.child_by_field_name('type')
                    if kind and kind.type == 'implicit_type':
                        if (self.global_var_alias or 'var' in self.simple_type_names or
                                any('var' in scope for scope in aliases.values())):
                            return None
                        variable_name = variable.child_by_field_name('name')
                        initializer = next((c for c in variable.named_children
                                            if c != variable_name and c.type != 'comment'), None)
                        if not initializer or initializer.type != 'object_creation_expression':
                            return None
                        kind = initializer.child_by_field_name('type')
                    value = self.value_type(kind, raw, codec, owner, outer, aliases)
                    parts = generic_parts(value) if value else None
                    definition = 'System.Collections.Generic.List' + chr(96) + '1'
                    if (parts and parts[0] == '@external::' + definition and
                            self.external_types.get(definition, (None,))[0] == 'class' and definition not in self.types and
                            len(parts[1]) == 1 and self.exact_closed_nominal_slot(owner, parts[1][0])):
                        return ['bool', value]
                    return None
            elif current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, spelling, raw, codec) is not False:
                return None
            elif current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                    return None
            elif current.type in ('switch_statement', 'labeled_statement'):
                return None
            current = current.parent
        return None

    def explicit_generic_instance_reference(self, receiver, method, owner, raw, codec, aliases):
        """Exact source instance receiver, never an unproved static qualifier."""
        reference = None
        if receiver.type == 'object_creation_expression':
            reference = self.reference(receiver.child_by_field_name('type'), owner, method, raw, codec, aliases)
        elif receiver.type in ('identifier', 'member_access_expression'):
            root = self.receiver(receiver, method, owner, raw, codec, aliases)
            reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if not reference:
                value = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
                if value and value.startswith('@global::'):
                    reference = owner, value[1:]
        return reference if reference and self.resolve(reference) in self.classes else None

    def explicit_generic_static_reference(self, receiver, method, owner, raw, codec, aliases):
        """Exact source type qualifier with no lexical value/import shadow."""
        if (self.static_imports(method) or method.type in ('property_declaration', 'indexer_declaration') and
                raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') == 'value'):
            return None
        reference = self.source_type_qualifier_reference(receiver, method, owner, raw, codec, aliases)
        return reference if self.resolve(reference) in self.classes else None

    def nested_open_generic_definition(self, node, method, owner, raw, codec, aliases):
        """A direct nested generic declaration with lexical method type slots."""
        if (not node or node.type != 'generic_name' or node.has_error or '+' in owner or
                method.type != 'method_declaration'):
            return None
        name = next((c for c in node.named_children if c.type == 'identifier'), None)
        args = next((c for c in node.named_children if c.type == 'type_argument_list'), None)
        parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
        if not name or not args or not parameters:
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        slots = {raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@')
                 for p in parameters.named_children if p.type == 'type_parameter'
                 and (n := p.child_by_field_name('name'))}
        values = [c for c in args.named_children if c.type != 'comment']
        if (not values or spelling in slots or any(c.type != 'identifier' or
                raw[c.start_byte:c.end_byte].decode(codec).removeprefix('@') not in slots for c in values) or
                spelling in self.global_aliases or any(spelling in scope for scope in aliases.values())):
            return None
        target = owner + '+' + spelling + chr(96) + str(len(values))
        return target if target in self.types else None

    def nested_open_generic_call_definition(self, node, method, owner, raw, codec, aliases):
        """Prove a unique own explicit generic call's nested return declaration only."""
        from csharp_extension_binding import primitive_receiver
        if (method.type != 'method_declaration' or owner in self.base_types or owner in self.incomplete_type_bases or
                node.has_error or self.static_imports(method)):
            return None
        function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'generic_name' or not arguments:
            return None
        name = next((c for c in function.named_children if c.type == 'identifier'), None)
        types = next((c for c in function.named_children if c.type == 'type_argument_list'), None)
        parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'), None)
        if not name or not types or not parameters:
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        shadows, scoped = local_names(method, raw, codec), anonymous_shadows(node, method, raw, codec)
        if (shadows is None or scoped is None or spelling in shadows or spelling in scoped or
                spelling in possible_shadows(method, raw, codec) or (owner, spelling) in self.nested_names):
            return None
        slots = {raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@')
                 for p in parameters.named_children if p.type == 'type_parameter'
                 and (n := p.child_by_field_name('name'))}
        actual_types = [c for c in types.named_children if c.type != 'comment']
        if not actual_types or any(c.type != 'identifier' or
                raw[c.start_byte:c.end_byte].decode(codec).removeprefix('@') not in slots for c in actual_types):
            return None
        actual = []
        for argument in arguments.named_children:
            if argument.type == 'comment':
                continue
            values = [c for c in argument.children if c.type != 'comment']
            if (argument.type != 'argument' or argument.child_by_field_name('name') or
                    len(values) != 1 or not values[0].is_named):
                return None
            actual.append(primitive_receiver(values[0], method, owner, raw, codec, self, aliases))
        group = self.generic_source_methods.get((owner, spelling), ())
        candidates = [row for row in group if row[0] == len(actual_types) and
                      (not row[1] or row[1][0] <= len(actual) <= row[1][1])]
        if len(candidates) != 1:
            return None
        _, _, signature, template, _, static = candidates[0]
        if (not static or not signature or signature.params or any(signature.optional) or any(signature.modes) or
                signature.constraints or not all(actual) or list(signature) != actual or
                not template or not template.startswith('declaration::')):
            return None
        target = template[13:]
        return target if target in self.unconstrained_nested_types else None

    def add_generic_source_method(self, owner, name, node, raw, codec, aliases, public, bounds):
        """Keep every generic overload as a return-proof candidate or blocker."""
        from csharp_scalar_binding import scalar_signature, open_external_parameter
        parameters = next((c for c in node.named_children if c.type == 'type_parameter_list'), None)
        if not parameters:
            return
        names = [raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@')
                 for p in parameters.named_children if p.type == 'type_parameter'
                 and (n := p.child_by_field_name('name'))]
        if not names:
            return
        static = any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                     for c in node.named_children)
        signature = scalar_signature(node, raw, codec, allow_static=True, allow_generic=True,
                                     allow_constraints=True, bindings=self, owner=owner, aliases=aliases)
        returns = node.child_by_field_name('returns')
        template = None
        if returns and returns.type == 'identifier':
            spelling = raw[returns.start_byte:returns.end_byte].decode(codec).removeprefix('@')
            if spelling in names:
                template = '~' + str(names.index(spelling))
        elif returns and returns.type in ('generic_name', 'qualified_name'):
            template = open_external_parameter(returns, raw, codec, self, owner, node, aliases, names)
            if not template:
                declaration = self.nested_open_generic_definition(returns, node, owner, raw, codec, aliases)
                if declaration:
                    template = 'declaration::' + declaration
        if template is None and returns and returns.type in ('identifier', 'qualified_name') and not self.type_parameters.get(owner):
            # The exact selected generic declaration can also return a
            # fixed source class unrelated to its method slot.
            reference = self.reference(returns, owner, node, raw, codec, aliases)
            target = self.resolve(reference)
            if (target in self.types and chr(96) not in target and reference and
                    not any(c in reference[1] for c in ('!', '~', '?', '<', '['))):
                # The declaration pass may not have visited a nested type yet.
                # Check its final class kind and slots after exact call selection.
                template = 'fixed_source::' + target
        self.generic_source_methods.setdefault((owner, name), []).append(
            (len(names), bounds, signature, template, public, static))

    def contextual_generic_predicate_arguments(self, invocation, method, owner, raw, codec, aliases):
        """Exact named expression-tree predicate on a created source receiver."""
        from csharp_scalar_binding import ScalarArguments, constraints_satisfied, value_type, substitute_external_parameter, select_overload
        from csharp_extension_binding import primitive_receiver, cli_extension_absent

        function = invocation.child_by_field_name('function')
        if not function or function.type != 'member_access_expression' or invocation.has_error:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or receiver.type != 'object_creation_expression' or not name or name.type != 'generic_name':
            return None
        args = invocation.child_by_field_name('arguments')
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        row = rows[0] if len(rows) == 1 and rows[0].type == 'argument' else None
        label = row.child_by_field_name('name') if row else None
        operands = [c for c in row.named_children if c != label and c.type != 'comment'] if row else []
        if not label or len(operands) != 1 or operands[0].type != 'lambda_expression':
            return None
        expression = operands[0]
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if (not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'binary_expression' or
                expression.has_error or any(c.type == 'modifier' for c in expression.named_children) or
                not (operator := body.child_by_field_name('operator')) or operator.type not in ('==', '!=')):
            return None
        def text(node):
            return raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        items = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        types = [c for c in items.named_children if c.type != 'comment'] if items else []
        if not identifier or len(types) != 1 or self.static_imports(method):
            return None
        element = value_type(types[0], raw, codec, self, owner, method, aliases)
        reference = self.explicit_generic_instance_reference(receiver, method, owner, raw, codec, aliases)
        actual = self.resolve(reference)
        target = self.resolve((owner, element[1:])) if element and element.startswith('@global::') else None
        if (not target or target != actual or target not in self.classes or
                any(c in element for c in ('!', '~', '?', '<', '[', chr(96)))):
            return None
        spelling, label_name = text(identifier), text(label)
        # An ordinary explicit generic instance call must have one complete
        # source declaring group, including an interface-only external base.
        current, seen, group, declaring = actual, set(), None, None
        while current:
            if current in seen or current not in self.classes or current in self.incomplete_type_bases:
                return None
            seen.add(current)
            key = current, spelling
            if key in self.method_returns:
                if group is not None or key not in self.generic_source_methods:
                    return None
                group = self.generic_source_methods[key]
                declaring = current
            elif key in self.scalar_members or key in self.nested_names:
                return None
            if current not in self.base_types:
                break
            base = self.bases.get(current)
            current = self.resolve(base, base=True)
            if not current:
                if base and base[1].startswith('external::') and self.external_extension_safe(base, spelling):
                    break
                return None
        expected = '@external::System.Linq.Expressions.Expression' + chr(96) + '1<external::System.Func' + chr(96) + '2<#~0,#bool>>'
        func_name = 'System.Func' + chr(96) + '2'
        expr_name = 'System.Linq.Expressions.Expression' + chr(96) + '1'
        if (not group or func_name in self.types or expr_name in self.types or
                self.external_types.get(func_name, (None, ()))[0:2] != ('class', ('System.MulticastDelegate',)) or
                self.external_types.get(expr_name, (None, ()))[0:2] != ('class', ('System.Linq.Expressions.LambdaExpression',))):
            return None
        candidates, signatures = [], {}
        for index, (arity, bounds, signature, _, public, static) in enumerate(group):
            if arity != 1 or bounds and not bounds[0] <= 1 <= bounds[1]:
                continue
            if signature is None:
                return None
            signatures[index] = signature
            if label_name not in signature.names:
                continue
            position = signature.names.index(label_name)
            if any(not omit for index, omit in enumerate(signature.optional) if index != position):
                continue
            if (not public or static or signature.params or any(signature.modes) or signature[position] != expected or
                    not constraints_satisfied(signature, {0: element}, self)):
                return None
            candidates.append(index)
        if len(candidates) != 1:
            return None
        closed = substitute_external_parameter(expected, {0: element})
        values = ScalarArguments([closed], [label_name], (element,))
        if select_overload(values, list(signatures), signatures, require_scalar=True,
                           bindings=self, receiver=reference, declaring=declaring) != candidates[0]:
            return None

        left, right = body.child_by_field_name('left'), body.child_by_field_name('right')
        parameter_name = text(parameter)
        def member_kind(node):
            if not node or node.type != 'member_access_expression':
                return None
            instance, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if not instance or instance.type != 'identifier' or text(instance) != parameter_name or not member or member.type != 'identifier':
                return None
            return self.scalar_member(target, text(member), owner, False, (owner, element[1:]))
        kind = member_kind(left)
        if not kind:
            left, right = right, left
            kind = member_kind(left)
        if kind not in ('int', 'long', 'short', 'byte', 'uint', 'ulong', 'ushort', 'sbyte', 'bool', 'char', 'string') or not right:
            return None
        pending = [right]
        while pending:
            current = pending.pop()
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement', 'query_expression') or (
                    current.type == 'identifier' and text(current) == parameter_name):
                return None
            pending.extend(current.named_children)
        context = None
        if right.type == 'invocation_expression':
            member = right.child_by_field_name('function')
            member = member.child_by_field_name('name') if member and member.type == 'member_access_expression' else None
            namespaces = self.grouped_linq_namespaces(right, owner, raw, codec)
            if (not member or member.type != 'identifier' or not namespaces or
                    not cli_extension_absent(text(member), self, namespaces)):
                return None
            context = self.extension_bindings, namespaces
        elif right.type not in ('member_access_expression', 'identifier', 'integer_literal', 'boolean_literal', 'character_literal', 'string_literal'):
            return None
        other = (self.linq_source_member_value(right, method, owner, raw, codec, aliases) or
                 primitive_receiver(right, method, owner, raw, codec, self, aliases, context))
        if other != kind:
            return None
        binding = parameter_name, (owner, element[1:])
        previous = self.contextual_parameters.get(expression.id)
        if previous and previous != binding:
            return None
        self.contextual_parameters[expression.id] = binding
        return values


    def framework_attribute_result_reference(self, invocation, method, owner, raw, codec, aliases):
        """Exact CLR MemberInfo.GetCustomAttribute<TAttribute>() source result."""
        function = invocation.child_by_field_name('function')
        receiver, name = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if (
            function and function.type == 'member_access_expression') else (None, None)
        if not receiver or receiver.type != 'identifier' or not name or name.type != 'generic_name' or invocation.has_error:
            return None
        identifier = next((n for n in name.named_children if n.type == 'identifier'), None)
        if not identifier or raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@') != 'GetCustomAttribute':
            return None
        kinds = next((n for n in name.named_children if n.type == 'type_argument_list'), None)
        kinds = [n for n in kinds.named_children if n.type != 'comment'] if kinds else []
        args = invocation.child_by_field_name('arguments')
        if len(kinds) != 1 or not args or any(n.type != 'comment' for n in args.named_children):
            return None
        # The contextual external element is recorded only after the
        # enclosing Action overload is selected, and is consumed solely by
        # this reflection proof. Do not broaden generic receiver inference.
        spelling = raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
        reference = None
        current = receiver.parent
        while current and current != method:
            if current.type == 'block' and spelling in self.local_declarations(current, raw, codec):
                break
            if current.type in ('lambda_expression', 'anonymous_method_expression'):
                parameter = self.attribute_action_parameters.get(current.id)
                if parameter and parameter[0] == spelling:
                    reference = parameter[1]
                break
            if current.type in ('local_function_statement', 'query_expression') or (
                    current.type in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause') and
                    scope_shadows(current, spelling, raw, codec) is not False):
                break
            current = current.parent
        if reference is None:
            result = self.receiver(receiver, method, owner, raw, codec, aliases)
            reference = self.receiver_reference(result, owner) if result and result[0] == 'type' else None
        names = ('System.Reflection.Assembly', 'System.Reflection.Module',
                 'System.Reflection.MemberInfo', 'System.Reflection.ParameterInfo')
        if (not reference or reference[1] not in ('external::System.Reflection.MemberInfo',
                                                   'external::System.Reflection.PropertyInfo') or
                not self.external_extension_safe(reference, 'GetCustomAttribute') or
                not self.implicit_conversion('@' + reference[1], '@external::System.Reflection.MemberInfo') or
                not all(self.impossible_external_class_conversion('@' + reference[1], '@external::' + n)
                        for n in names if n != 'System.Reflection.MemberInfo')):
            return None
        target_ref = self.reference(kinds[0], owner, method, raw, codec, aliases)
        target = self.resolve(target_ref)
        attr = self.external_types.get('System.Attribute')
        if (target not in self.classes or self.type_parameters.get(target) or target in self.incomplete_type_bases or
                not attr or attr[0] != 'class' or 'System.Attribute' in self.types or
                not self.implicit_conversion('@global::' + target.replace('+', '.'), '@external::System.Attribute')):
            return None
        signatures = ([(0, 'System.Attribute', (n, 'System.Type')) for n in names] +
                      [(1, '$0:Attribute', (n,)) for n in names] +
                      [(0, 'System.Attribute', (n, 'System.Type', '#bool')) for n in names[2:]] +
                      [(1, '$0:Attribute', (n, '#bool')) for n in names[2:]])
        declaring = 'System.Reflection.CustomAttributeExtensions'
        namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
        candidates = self.framework_extension_candidates('GetCustomAttribute', invocation, method, namespaces,
                                                         {declaring: signatures}, metadata_slot=42)
        return (owner, 'global::' + target.replace('+', '.')) if candidates == {declaring} else None

    def generic_source_result_reference(self, invocation, method, owner, raw, codec, aliases):
        if invocation.id not in self.generic_result_cache:
            self.generic_result_cache[invocation.id] = None
            self.generic_result_cache[invocation.id] = self.prove_generic_source_result(
                invocation, method, owner, raw, codec, aliases)
        return self.generic_result_cache[invocation.id]

    def prove_generic_source_result(self, invocation, method, owner, raw, codec, aliases):
        """Substitute the return of an exact explicit generic source call."""
        from csharp_scalar_binding import scalar_arguments, select_overload, substitute_external_parameter
        from csharp_method_candidates import SCALAR_TYPES
        function = invocation.child_by_field_name('function')
        if not function or invocation.has_error:
            return None
        if function.type == 'member_access_expression':
            receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        else:
            receiver, name = None, function
        if not name or name.type != 'generic_name':
            return None
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        if not identifier:
            return None
        spelling = raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
        if not receiver or receiver.type == 'this':
            # Restrict lexical calls to ordinary class member scopes. An
            # unqualified method name may instead select a local function,
            # or another declaration in an enclosing lexical scope.
            if (method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration',
                                    'indexer_declaration') or owner not in self.classes or
                    chr(96) in owner or '+' in owner or owner.startswith('file:')):
                return None
            static_context = static_scope(method, raw, codec)
            if receiver and static_context:
                return None
            if not receiver:
                shadows = local_names(method, raw, codec)
                scoped = anonymous_shadows(invocation, method, raw, codec)
                if (shadows is None or scoped is None or spelling in shadows or spelling in scoped or
                        spelling in possible_shadows(method, raw, codec) or self.static_imports(method)):
                    return None
            mode = 'instance' if receiver else 'static' if static_context else 'unqualified'
            reference = owner, 'global::' + owner
        else:
            reference = self.explicit_generic_instance_reference(receiver, method, owner, raw, codec, aliases)
            mode = 'instance'
            if not reference:
                reference = self.explicit_generic_static_reference(receiver, method, owner, raw, codec, aliases)
                mode = 'static'
        actual_type = self.resolve(reference)
        if not actual_type:
            return None
        # One source declaring group on a complete base path. Never select
        # a base return when a different derived group could participate.
        current, seen, declaring = actual_type, set(), None
        while current:
            if current in seen or current not in self.classes or current in self.incomplete_type_bases:
                return None
            seen.add(current)
            key = current, spelling
            if key in self.method_returns:
                if declaring or key not in self.generic_source_methods:
                    return None
                declaring = current
            elif key in self.scalar_members or key in self.nested_names:
                return None
            if current not in self.base_types:
                break
            base = self.bases.get(current)
            parent = self.resolve(base, base=True)
            if not parent:
                if base and base[1].startswith('external::') and self.external_extension_safe(base, spelling):
                    break
                return None
            current = parent
        if not declaring:
            return None
        actual = scalar_arguments(invocation, method, raw, codec, self, owner, aliases)
        type_arguments = getattr(actual, 'type_arguments', ())
        if actual is None or not type_arguments or any(getattr(actual, 'modes', ())):
            return None
        group = self.generic_source_methods[(declaring, spelling)]
        signatures, templates = {}, {}
        for i, (arity, bounds, signature, template, public, static) in enumerate(group):
            if arity != len(type_arguments) or bounds and not bounds[0] <= len(actual) <= bounds[1]:
                continue
            if (signature is None or signature.params or any(signature.modes) or
                    (declaring != owner and not public) or mode == 'instance' and static or
                    mode == 'static' and not static):
                return None
            signatures[i], templates[i] = signature, template
        target = select_overload(actual, list(signatures), signatures, require_scalar=True,
                                 bindings=self, receiver=reference, declaring=declaring)
        if target is None or not templates[target]:
            return None
        template = templates[target]
        if template.startswith('fixed_source::'):
            result = template[len('fixed_source::'):]
            if result not in self.classes or self.type_parameters.get(result) or not self.visible_type({result}, owner):
                return None
            return owner, 'global::' + result.replace('+', '.')
        inferred = dict(enumerate(type_arguments))
        value = inferred[int(template[1:])] if template.startswith('~') else substitute_external_parameter(template, inferred)
        if value in SCALAR_TYPES | {'object'}:
            return owner, '#' + value
        if value.startswith('@global::') and self.resolve((owner, value[1:])):
            return owner, value[1:]
        if value.startswith('@external::') and '~' not in value and '!' not in value:
            return owner, value[1:]
        return None

    def add_source_out_method(self, owner, name, node, raw, codec, aliases, accessible):
        """Retain every competing source declaration, including unsupported blockers."""
        from csharp_scalar_binding import scalar_signature
        modifiers = {raw[c.start_byte:c.end_byte].decode(codec) for c in node.named_children if c.type == 'modifier'}
        parameters = node.child_by_field_name('parameters')
        items = [c for c in parameters.named_children if c.type == 'parameter'] if parameters else []
        row = None
        if ('static' not in modifiers and not any(c.type in ('type_parameter_list', 'explicit_interface_specifier')
                for c in node.named_children) and any(
                c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'out'
                for item in items for c in item.named_children)):
            signature = scalar_signature(node, raw, codec, bindings=self, owner=owner, aliases=aliases)
            if signature and not signature.params and not any(signature.optional) and signature.modes.count('out') == 1:
                row = signature, accessible
        self.source_out_methods.setdefault((owner, name), []).append(row)

    def inferred_out_value(self, invocation, declaration, method, owner, raw, codec, aliases):
        key = invocation.id, declaration.id
        if key not in self.inferred_out_values:
            # Guard recursion and reuse one proof for all subsequent reads.
            self.inferred_out_values[key] = None
            self.inferred_out_values[key] = self.prove_inferred_out_value(
                invocation, declaration, method, owner, raw, codec, aliases)
        return self.inferred_out_values[key]

    def source_out_receiver_reference(self, receiver, name, method, owner, raw, codec, aliases):
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] in ('type', 'member') else None
        target = self.resolve(reference)
        if not target:
            nominal = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            reference = (owner, nominal[1:]) if nominal and nominal.startswith('@global::') else None
            target = self.resolve(reference)
        if target not in self.classes or target in self.incomplete_type_bases:
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        key = target, spelling
        group = self.source_out_methods.get(key)
        if not group or key in self.members or key in self.nested_names or any(row is None for row in group):
            return None
        return reference

    def prove_inferred_out_value(self, invocation, declaration, method, owner, raw, codec, aliases):
        """Infer out var only from a complete compatible source method group."""
        from csharp_scalar_binding import ScalarSignature, scalar_arguments, select_overload
        from csharp_method_candidates import SCALAR_TYPES
        if self.global_var_alias or 'var' in self.simple_type_names or any('var' in scope for scope in aliases.values()):
            return None
        function = invocation.child_by_field_name('function')
        args = invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or invocation.has_error:
            return None
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type not in ('identifier', 'generic_name') or receiver.type not in (
                'identifier', 'member_access_expression'):
            return None
        arguments = [c for c in args.named_children if c.type != 'comment']
        if not arguments or any(c.type != 'argument' or c.child_by_field_name('name') for c in arguments):
            return None
        output = [i for i, arg in enumerate(arguments) if declaration.parent == arg]
        if len(output) != 1:
            return None
        position = output[0]
        if name.type == 'generic_name':
            return self.extension_bindings.explicit_out_value(
                invocation, declaration, receiver, name, position, len(arguments), method,
                owner, raw, codec, self, aliases) if self.extension_bindings else None
        if raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == 'TryGetValue':
            external = self.concurrent_dictionary_out_value(invocation, declaration, method, owner, raw, codec, aliases)
            if external:
                return external
        reference = self.source_out_receiver_reference(receiver, name, method, owner, raw, codec, aliases)
        if not reference:
            return None
        target = self.resolve(reference)
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        group = self.source_out_methods[(target, spelling)]
        signatures, outputs = {}, {}
        for i, (signature, accessible) in enumerate(group):
            if len(signature) != len(arguments):
                continue
            if (target != owner and not accessible or signature.modes[position] != 'out' or
                    any(mode for j, mode in enumerate(signature.modes) if j != position)):
                return None
            types = [self.bound_value(reference, target, t) if t.startswith('!') else t for t in signature]
            if not all(types) or any('!' in t or '~' in t for t in types):
                return None
            value = types[position]
            if (value not in SCALAR_TYPES | {'object'} and
                    not (value.startswith('@global::') and self.resolve((owner, value[1:]))) and
                    not (value.startswith('@external::') and value[11:] in self.external_types) and
                    not (value.startswith('@tuple::<') and scalar_or_tuple_slot(value[1:]))):
                return None
            outputs[i] = value
            # An implicitly typed out variable does not supply an argument
            # type to overload resolution. Prove a unique winner using the
            # other slots; otherwise differing out types would arbitrarily
            # select one overload based on our own invented type.
            signatures[i] = ScalarSignature(types[:position] + types[position + 1:],
                                            signature.names[:position] + signature.names[position + 1:],
                                            [False] * (len(types) - 1))
        if not outputs:
            return None
        actual = scalar_arguments(invocation, method, raw, codec, self, owner, aliases,
                                  inferred_out=(declaration.id, next(iter(outputs.values()))))
        if actual is None or not self.conversion_safe(outputs.values()):
            return None
        inputs = list(actual[:position]) + list(actual[position + 1:])
        if not self.conversion_safe([*inputs, *(t for sig in signatures.values() for t in sig)]):
            return None
        exact = [i for i, signature in signatures.items() if list(signature) == inputs]
        # Tuple conversions are outside this restricted proof. Only a
        # unique exact closed tuple input can choose the output slot.
        if any(t.startswith('@tuple::<') for t in [*inputs, *(t for sig in signatures.values() for t in sig)]):
            return outputs[exact[0]] if len(exact) == 1 else None
        chosen = (exact[0] if len(exact) == 1 else select_overload(
            inputs, list(signatures), signatures, require_scalar=True, bindings=self))
        return outputs[chosen] if chosen is not None else None

    def direct_closed_source_action_forward(self, expression, parameter, target, reference, bound,
                                            action_name, method, owner, raw, codec, aliases):
        """Exact single-statement forwarding to an own method on the same closed class."""
        if not self.constructed_external_class_name_absent(self.bases.get(target), action_name):
            return None
        body = expression.child_by_field_name('body')
        if body and body.type == 'block':
            statements = [c for c in body.named_children if c.type != 'comment']
            if len(statements) != 1 or statements[0].type != 'expression_statement':
                return None
            values = [c for c in statements[0].named_children if c.type != 'comment']
            body = values[0] if len(values) == 1 else None
        if not body or body.type != 'invocation_expression' or body.has_error:
            return None
        fn, args = body.child_by_field_name('function'), body.child_by_field_name('arguments')
        receiver = fn.child_by_field_name('expression') if fn and fn.type == 'member_access_expression' else None
        name = fn.child_by_field_name('name') if receiver else None
        if not receiver or not name or name.type != 'identifier' or not args:
            return None
        rows = [c for c in args.named_children if c.type != 'comment']
        if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
            return None
        values = [c for c in rows[0].children if c.type != 'comment']
        if (len(values) != 1 or values[0].type != 'identifier' or
                raw[values[0].start_byte:values[0].end_byte] != raw[parameter.start_byte:parameter.end_byte]):
            return None
        pending = [receiver]
        while pending:
            node = pending.pop()
            if node.type == 'identifier' and raw[node.start_byte:node.end_byte] == raw[parameter.start_byte:parameter.end_byte]:
                return None
            pending.extend(node.named_children)
        name_text = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        signature = self.source_slot_callback_methods.get((target,name_text))
        if (not signature or (target,name_text) in self.nested_names or (target,name_text) in self.members or
                not self.constructed_external_class_name_absent(self.bases.get(target), name_text)):
            return None
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        inner = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not inner or not self.resolve(inner):
            nominal = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            inner = (owner,nominal[1:]) if nominal and nominal.startswith('@global::') else None
        if (not inner or inner[1] != reference[1] or self.resolve(inner) != target or
                self.substitute(inner,(target,signature[0])) != bound):
            return None
        return body, (target,inner,signature,bound,action_name)

    def own_multiargument_action_parameter(self, expression, method, owner, raw, codec, aliases):
        """Exact unqualified own call with supplied scalar/vector slots and Action<T>."""
        from csharp_extension_binding import declared_array_element
        from csharp_method_candidates import SCALAR_TYPES
        from csharp_scalar_binding import value_type

        if (not expression or expression.type != 'lambda_expression' or expression.has_error or
                method.type != 'method_declaration' or method.has_error or owner not in self.classes or
                self.type_parameters.get(owner) or owner in self.base_types or owner in self.incomplete_type_bases):
            return None
        parameter = expression.child_by_field_name('parameters')
        body = expression.child_by_field_name('body')
        argument = expression.parent
        arguments = argument.parent if argument and argument.type == 'argument' else None
        invocation = arguments.parent if arguments and arguments.type == 'argument_list' else None
        function = invocation.child_by_field_name('function') if invocation and invocation.type == 'invocation_expression' else None
        if (not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'block' or
                not function or function.type != 'identifier' or invocation.has_error or
                any(c.type == 'async' for c in expression.children)):
            return None
        scope = invocation.parent
        while scope and scope != method:
            if scope.type in SCOPED_EXPRESSIONS:
                return None
            scope = scope.parent
        name = raw[function.start_byte:function.end_byte].decode(codec).removeprefix('@')
        local = local_names(method, raw, codec)
        key = owner, name
        group = self.callback_parameter_groups.get(key)
        if (scope != method or local is None or name in local or key in self.members or key in self.nested_names or
                not group or len(group) != 1 or not group[0][1] or not self.callback_group_safe(owner, name, method)):
            return None
        formals, static = group[0][1]
        rows = [c for c in arguments.named_children if c.type != 'comment']
        if len(rows) != len(formals) or len(rows) < 2 or rows[-1] != argument or static_scope(method, raw, codec) and not static:
            return None
        operands = []
        for row in rows:
            parts = [c for c in row.children if c.type != 'comment'] if row.type == 'argument' else []
            if len(parts) != 1 or not parts[0].is_named:
                return None
            operands.append(parts[0])
        if operands[-1] != expression or not formals[-1].startswith('@external::System.Action' + chr(96) + '1<'):
            return None
        slots = self.delegate_parameter_types(formals[-1], owner)
        if (not slots or len(slots) != 1 or not slots[0].startswith('external::') or
                not self.exact_pair_slot(owner, slots[0]) or self.external_types.get(slots[0][10:], (None,))[0] != 'class'):
            return None
        vector = False
        for operand, formal in zip(operands[:-1], formals[:-1]):
            if operand.type != 'identifier':
                return None
            if formal in SCALAR_TYPES | {'object'}:
                root = self.receiver(operand, method, owner, raw, codec, aliases)
                ref = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
                if not ref or ref[1] != '#' + formal:
                    return None
            elif formal.startswith('@external::') and formal.endswith('[]') and not formal[:-2].endswith('[]'):
                # A lossy collection reference cannot prove a CLR vector.
                # Preserve exact parameter/local vectors and a dominating
                # explicitly typed declaration in an earlier out argument.
                if declared_array_element(operand, method, owner, raw, codec, self, aliases) != formal[:-2]:
                    kind = self.explicit_out_kind(operand, method, raw, codec)
                    if not kind or value_type(kind, raw, codec, self, owner, method, aliases) != formal:
                        return None
                if not self.exact_pair_slot(owner, formal[1:-2]):
                    return None
                vector = True
            else:
                return None
        if not vector:
            return None
        # No inferred type arguments, omitted optional formals or overload
        # ranking. The exact source group and delegate supply the slot.
        return owner, slots[0]

    def contextual_source_action(self, invocation, method, owner, raw, codec, aliases):
        """Bind one implicit callback parameter of a proved own source method."""
        from csharp_extension_binding import lambda_action_shape

        if method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration', 'indexer_declaration'):
            return False
        function, arguments = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments or invocation.has_error:
            return False
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if not receiver or not name or name.type != 'identifier':
            return False
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        rows = [c for c in arguments.named_children if c.type != 'comment']
        if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
            return False
        values = [c for c in rows[0].children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'lambda_expression':
            return False
        parameter = values[0].child_by_field_name('parameters')
        if not parameter or parameter.type != 'implicit_parameter':
            return False
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        target = self.resolve(reference)
        if not target:
            nominal = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            reference = (owner, nominal[1:]) if nominal and nominal.startswith('@global::') else None
            target = self.resolve(reference)
        if target not in self.classes or target in self.incomplete_type_bases:
            return False
        row = self.source_action_methods.get((target, spelling))
        if not row or (target != owner and not row[1]) or (target, spelling) in self.nested_names or (target, spelling) in self.members:
            return False
        bound = self.substitute(reference, (target, row[0]))
        if not bound or not bound[1].startswith('global::') or not self.resolve(bound):
            return False
        element = '@' + bound[1]
        shape = lambda_action_shape(invocation, element, method, owner, raw, codec, self, aliases)
        if not shape or shape[0] != 1:
            return False
        if not shape[2]:
            forwarded = self.direct_closed_source_action_forward(values[0], parameter, target, reference, bound,
                                                                 spelling, method, owner, raw, codec, aliases)
            if not forwarded:
                return False
            call, proof = forwarded
            self.proven_source_slot_callback_calls[call.id] = proof
        spelling = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        self.contextual_parameters[values[0].id] = spelling, bound
        return target, reference

    def delegate_parameter_types(self, value, owner):
        """Read the positional input slots of nominal framework Action/Func."""
        from csharp_method_candidates import SCALAR_TYPES

        parts = generic_parts(value) if value else None
        if not parts or not parts[0].startswith('@external::'):
            return None
        definition, arguments = parts[0][11:], parts[1]
        stem, _, arity = definition.rpartition(chr(96))
        if stem not in ('System.Action', 'System.Func') or arity != str(len(arguments)):
            return None
        info = self.external_types.get(definition)
        if (not info or info[0] != 'class' or info[1][:1] != ('System.MulticastDelegate',) or
                definition in self.types):
            return None
        for argument in arguments:
            if argument.startswith('#') and argument[1:] in SCALAR_TYPES | {'object'}:
                continue
            if argument.startswith('global::') and self.resolve((owner, argument)):
                continue
            if argument.startswith('external::') and argument[10:] in self.external_types:
                continue
            return None
        return arguments[:-1] if stem == 'System.Func' else arguments

    def dictionary_initializer_delegate_value(self, field, expression, value, owner, raw, codec, aliases):
        """Prove a lambda assigned to an exact string/source-enum Dictionary key."""
        parts = generic_parts(value) if value else None
        dictionary = 'System.Collections.Generic.Dictionary' + chr(96) + '2'
        if not parts or parts[0] != '@external::' + dictionary or len(parts[1]) != 2:
            return None
        key_slot = parts[1][0]
        enum_key = self.resolve((owner, key_slot)) if key_slot.startswith('global::') else None
        if key_slot != '#string' and enum_key not in self.enum_members:
            return None
        info = self.external_types.get(dictionary)
        if (not info or info[0] != 'class' or len(info) < 11 or
                not info[9] or not info[10] or tuple(info[9]) != (1, 0) or tuple(info[10]) != (0, 1)):
            return None
        assignment = expression.parent
        if (not assignment or assignment.type != 'assignment_expression' or
                assignment.child_by_field_name('right') != expression):
            return None
        operator, left = assignment.child_by_field_name('operator'), assignment.child_by_field_name('left')
        if not operator or operator.type != '=' or not left or left.type != 'element_binding_expression':
            return None
        initializer = assignment.parent
        creation = initializer.parent if initializer and initializer.type == 'initializer_expression' else None
        if not creation or creation.parent != field:
            return None
        if creation.type == 'object_creation_expression':
            if self.value_type(creation.child_by_field_name('type'), raw, codec, owner, field, aliases) != value:
                return None
        elif creation.type != 'implicit_object_creation_expression':
            return None
        args = [c for c in left.named_children if c.type != 'comment']
        if len(args) != 1 or args[0].type != 'argument' or args[0].child_by_field_name('name'):
            return None
        children = [c for c in args[0].children if c.type != 'comment']
        if len(children) != 1 or not children[0].is_named:
            return None
        key = children[0]
        if enum_key:
            if self.static_field_enum_constant(key, field, owner, raw, codec, aliases) != enum_key:
                return None
        elif key.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal'):
            if raw[key.start_byte:key.end_byte].decode(codec).lower().endswith('u8'):
                return None
        elif key.type == 'invocation_expression':
            function, arguments = key.child_by_field_name('function'), key.child_by_field_name('arguments')
            if (not function or function.type != 'identifier' or raw[function.start_byte:function.end_byte].decode(codec) != 'nameof' or
                    not arguments or self.static_imports(field) or not self.unshadowed_qualifier(
                        owner, 'nameof', require_type_name=False)):
                return None
            items = [c for c in arguments.named_children if c.type != 'comment']
            if len(items) != 1 or items[0].type != 'argument' or items[0].child_by_field_name('name'):
                return None
            names = [c for c in items[0].children if c.type != 'comment']
            if len(names) != 1 or names[0].type not in ('identifier', 'member_access_expression'):
                return None
        else:
            return None
        return '@' + parts[1][1] if parts[1][1].startswith('external::') else None

    def field_delegate_parameters(self, field, expression, owner, raw, codec, aliases):
        """Prove positional delegate parameters in a supported field initializer."""
        if expression in self.field_delegate_bindings:
            return self.field_delegate_bindings[expression]
        self.field_delegate_bindings[expression] = None
        if (field.type != 'variable_declarator' or field.parent.type != 'variable_declaration' or
                field.parent.parent.type != 'field_declaration' or
                expression.type != 'lambda_expression' or expression.has_error):
            return None
        value = self.value_type(field.parent.child_by_field_name('type'), raw, codec, owner, field, aliases)
        if expression.parent != field:
            value = self.dictionary_initializer_delegate_value(field, expression, value, owner, raw, codec, aliases)
        slots = self.delegate_parameter_types(value, owner)
        parameters = expression.child_by_field_name('parameters')
        if slots is None or not parameters:
            return None
        if parameters.type == 'implicit_parameter':
            items = [parameters]
        elif parameters.type == 'parameter_list':
            items = [c for c in parameters.named_children if c.type != 'comment']
        else:
            return None
        if len(items) != len(slots):
            return None
        result = {}
        for item, slot in zip(items, slots):
            if item.type == 'implicit_parameter':
                name = item
            elif item.type == 'parameter':
                name = item.child_by_field_name('name')
                declared = item.child_by_field_name('type')
                if any(c.type == 'modifier' for c in item.named_children) or not name:
                    return None
                if declared:
                    actual = self.value_type(declared, raw, codec, owner, field, aliases)
                    canonical = (actual[1:] if actual and actual.startswith('@') else '#' + actual if actual else None)
                    if canonical != slot:
                        return None
            else:
                return None
            spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
            if spelling == '_':
                continue
            if spelling in result:
                return None
            result[spelling] = (owner, slot)
        self.field_delegate_bindings[expression] = result
        return result

    def field_lambda_context(self, node, field, owner, raw, codec, aliases):
        """Only a proven field lambda body; never bypass nested scopes."""
        current = node.parent
        while current and current != field:
            if current.type == 'lambda_expression':
                body = current.child_by_field_name('body')
                if not body or not body.start_byte <= node.start_byte < body.end_byte:
                    return None
                return self.field_delegate_parameters(field, current, owner, raw, codec, aliases)
            if current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression',
                                'initializer_expression', 'with_expression', 'anonymous_object_creation_expression'):
                return None
            current = current.parent
        return None

    def field_instance_positional_arguments(self, invocation, field, owner, raw, codec, aliases,
                                            extensions, namespaces):
        """Exact source instance dispatch through a declared static field lambda."""
        from csharp_scalar_binding import exact_zero_source_scalar_extension_result
        from csharp_method_candidates import SCALAR_TYPES
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        receiver, member = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if function and function.type == 'member_access_expression' else (None, None)
        if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
                not args or invocation.has_error or owner not in self.classes or self.type_parameters.get(owner) or
                owner in self.incomplete_type_bases):
            return None
        expression = invocation.parent
        if not expression or expression.type != 'lambda_expression' or expression.child_by_field_name('body') != invocation or not any(
                c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static' for c in expression.named_children):
            return None
        if not any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                   for c in field.parent.parent.named_children):
            return None
        parameters = self.field_lambda_context(invocation, field, owner, raw, codec, aliases)
        if not parameters:
            return None
        ref = parameters.get(raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@'))
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        key = owner, spelling
        if (not ref or self.resolve(ref) != owner or '<' in ref[1] or key not in self.method_returns or
                key in self.members or key in self.nested_names):
            return None
        rows = [c for c in args.named_children if c.type != 'comment']
        if len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name'):
            return None
        parts = [c for c in rows[0].children if c.type != 'comment']
        if len(parts) != 1:
            return None
        operand = parts[0]
        if operand.type == 'identifier':
            value = parameters.get(raw[operand.start_byte:operand.end_byte].decode(codec).removeprefix('@'))
            if not value:
                return None
            kind = value[1]
            if kind.startswith('#') and kind[1:] in SCALAR_TYPES | {'object'}:
                return [kind[1:]]
            if kind.startswith('external::') and kind[10:] not in self.types and self.external_types.get(kind[10:], (None,))[0] in ('class','struct','interface'):
                return ['@' + kind]
            return None
        if operand.type != 'invocation_expression':
            return None
        inner = operand.child_by_field_name('function')
        extension_receiver = inner.child_by_field_name('expression') if inner and inner.type == 'member_access_expression' else None
        root = extension_receiver
        while root and root.type == 'member_access_expression':
            name = root.child_by_field_name('name')
            if not name or name.type != 'identifier':
                return None
            root = root.child_by_field_name('expression')
        if not root or root.type != 'identifier' or raw[root.start_byte:root.end_byte] != raw[receiver.start_byte:receiver.end_byte]:
            return None
        result = exact_zero_source_scalar_extension_result(operand, field, owner, raw, codec, self, aliases,
                                                            extensions, namespaces, allow_member=True)
        return [result] if result else None

    def field_direct_static_arguments(self, invocation, field, owner, raw, codec, aliases):
        """Static initializer call with fixed literal/CLI static nominal arguments."""
        from csharp_scalar_binding import numeric_literal_type
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if (invocation.parent != field or invocation.has_error or not function or function.type != 'identifier' or
                not args or self.static_imports(field) or owner not in self.classes or owner in self.incomplete_type_bases):
            return None
        spelling = raw[function.start_byte:function.end_byte].decode(codec).removeprefix('@')
        key = owner, spelling
        if key not in self.method_returns or key in self.members or key in self.nested_names:
            return None
        values = []
        for row in args.named_children:
            if row.type == 'comment':
                continue
            parts = [c for c in row.children if c.type != 'comment']
            if row.type != 'argument' or len(parts) != 1:
                return None
            operand = parts[0]
            if operand.type == 'integer_literal':
                value = numeric_literal_type(operand.type, raw[operand.start_byte:operand.end_byte].decode(codec))
                if value != 'int':
                    return None
            else:
                value = self.static_external_member_value(operand, field, owner, raw, codec, aliases,
                                                          allow_direct_field=True)
                if not value:
                    return None
            values.append(value)
        return values or None

    def field_static_positional_arguments(self, invocation, field, owner, raw, codec, aliases):
        """Exact fixed positional arguments from a proven static field delegate body."""
        from csharp_method_candidates import SCALAR_TYPES

        function = invocation.child_by_field_name('function')
        args = invocation.child_by_field_name('arguments')
        if not function or function.type != 'identifier' or not args or invocation.has_error:
            return None
        spelling = raw[function.start_byte:function.end_byte].decode(codec).removeprefix('@')
        if ((owner, spelling) not in self.method_returns or (owner, spelling) in self.members or
                (owner, spelling) in self.nested_names or self.static_imports(field)):
            return None
        parameters = self.field_lambda_context(invocation, field, owner, raw, codec, aliases)
        shadows = anonymous_shadows(invocation, field, raw, codec)
        if not parameters or shadows is None or spelling in shadows:
            return None
        expression = invocation.parent
        while expression and expression != field and expression.type != 'lambda_expression':
            expression = expression.parent
        if not expression or expression.type != 'lambda_expression' or not any(
                c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                for c in expression.named_children):
            return None
        rows = [c for c in args.named_children if c.type != 'comment']
        if not rows or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows):
            return None
        values = []
        for row in rows:
            operands = [c for c in row.children if c.type != 'comment']
            if len(operands) != 1 or operands[0].type not in ('identifier', 'member_access_expression'):
                return None
            operand = root = operands[0]
            while root.type == 'member_access_expression':
                root = root.child_by_field_name('expression')
                if not root:
                    return None
            name = raw[root.start_byte:root.end_byte].decode(codec).removeprefix('@')
            reference = parameters.get(name) if root.type == 'identifier' else None
            if not reference:
                return None
            if operand != root:
                if not reference[1].startswith('external::'):
                    return None
                reference = self.external_expression_reference(operand, field, owner, raw, codec, aliases,
                                                               root=(name, reference))
            if not reference:
                return None
            value = reference[1]
            if (value.startswith('#') and value[1:] in SCALAR_TYPES | {'object'}):
                values.append(value[1:])
            elif value.startswith('external::') and value[10:] not in self.types and self.external_types.get(value[10:], (None,))[0] in ('class', 'struct', 'interface'):
                values.append('@' + value)
            elif value.startswith('global::') and self.resolve(reference) in self.classes and not any(c in value for c in ('<', '!', '~')):
                values.append('@' + value)
            else:
                return None
        return values

    def field_static_out_arguments(self, invocation, field, owner, raw, codec, aliases):
        """Exact object getter + typed out int in a proved static field lambda."""
        from csharp_scalar_binding import ScalarArguments
        function = invocation.child_by_field_name('function')
        args = invocation.child_by_field_name('arguments')
        if not function or function.type != 'identifier' or not args or invocation.has_error:
            return None
        spelling = raw[function.start_byte:function.end_byte].decode(codec).removeprefix('@')
        if ((owner, spelling) not in self.method_returns or (owner, spelling) in self.members or
                (owner, spelling) in self.nested_names):
            return None
        parameters = self.field_lambda_context(invocation, field, owner, raw, codec, aliases)
        shadows = anonymous_shadows(invocation, field, raw, codec)
        if not parameters or shadows is None or spelling in shadows:
            return None
        expression = invocation.parent
        while expression and expression != field and expression.type != 'lambda_expression':
            expression = expression.parent
        if not expression or expression.type != 'lambda_expression' or not any(
                c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                for c in expression.named_children):
            return None
        rows = [c for c in args.named_children if c.type != 'comment']
        if len(rows) != 2 or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows):
            return None
        first, second = ([c for c in row.children if c.type != 'comment'] for row in rows)
        if (len(first) != 1 or first[0].type != 'member_access_expression' or len(second) != 2 or
                second[0].type != 'out' or second[1].type != 'declaration_expression'):
            return None
        kind, declared = second[1].child_by_field_name('type'), second[1].child_by_field_name('name')
        if not kind or kind.type != 'predefined_type' or raw[kind.start_byte:kind.end_byte].decode(codec) != 'int' or not declared:
            return None
        root = first[0]
        while root.type == 'member_access_expression':
            root = root.child_by_field_name('expression')
            if not root:
                return None
        name = raw[root.start_byte:root.end_byte].decode(codec).removeprefix('@')
        reference = parameters.get(name) if root.type == 'identifier' else None
        if not reference or not reference[1].startswith('external::'):
            return None
        result = self.external_expression_reference(first[0], field, owner, raw, codec, aliases,
                                                    root=(name, reference))
        return ScalarArguments(['object', 'int'], [None, None], (), ['', 'out']) if result and result[1] == '#object' else None

    def explicit_out_declarations(self, block, raw, codec):
        """Index out declarations in direct block statement scopes."""
        if block in self.block_out_locals:
            return self.block_out_locals[block]
        result = {}
        for statement in block.named_children:
            if statement.type == 'if_statement':
                pending = [statement.child_by_field_name('condition')]
            elif statement.type in ('expression_statement', 'local_declaration_statement', 'return_statement'):
                pending = [statement]
            else:
                continue
            while pending:
                node = pending.pop()
                if not node or node.type in ('lambda_expression', 'anonymous_method_expression',
                                            'local_function_statement', 'query_expression', 'block'):
                    continue
                if node.type == 'declaration_expression':
                    arg = node.parent
                    args = arg.parent if arg and arg.type == 'argument' else None
                    call = args.parent if args and args.type == 'argument_list' else None
                    kind, name = node.child_by_field_name('type'), node.child_by_field_name('name')
                    if (call and call.type == 'invocation_expression' and kind and
                            name and name.type == 'identifier' and any(c.type == 'out' for c in arg.children)):
                        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        result[spelling] = (kind, node, call, statement) if spelling not in result else None
                    continue
                pending.extend(node.named_children)
        self.block_out_locals[block] = result
        return result

    def explicit_deconstruction_kind(self, node, method, raw, codec):
        """A direct preceding tuple assignment declares exact explicit scalar locals."""
        if node.type != 'identifier':
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        ranges = local_scope_ranges(method, raw, codec)
        if not ranges or spelling not in ranges or ranges[spelling] is not None:
            return None
        current = node.parent
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                'query_expression', 'switch_statement', 'labeled_statement'):
                return None
            if current.type in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, spelling, raw, codec) is not False:
                return None
            if current.type == 'block':
                if spelling in self.local_declarations(current, raw, codec):
                    return None
                if current not in self.block_deconstruction_locals:
                    declared = {}
                    for statement in current.named_children:
                        if statement.type != 'expression_statement' or statement.has_error:
                            continue
                        expressions = [c for c in statement.named_children if c.type != 'comment']
                        if len(expressions) != 1 or expressions[0].type != 'assignment_expression':
                            continue
                        assignment = expressions[0]
                        left, operator = assignment.child_by_field_name('left'), assignment.child_by_field_name('operator')
                        if not left or left.type != 'tuple_expression' or not operator or operator.type != '=':
                            continue
                        parts = [c for c in left.named_children if c.type != 'comment']
                        entries = {}
                        for part in parts:
                            values = [c for c in part.named_children if c.type != 'comment']
                            if (part.type != 'argument' or part.child_by_field_name('name') or len(values) != 1 or
                                    values[0].type != 'declaration_expression'):
                                break
                            kind, name = values[0].child_by_field_name('type'), values[0].child_by_field_name('name')
                            if not kind or kind.type != 'predefined_type' or not name or name.type != 'identifier':
                                break
                            value = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                            if value == '_' or value in entries:
                                break
                            entries[value] = (kind, statement)
                        else:
                            for value, entry in entries.items():
                                declared[value] = entry if value not in declared else None
                    self.block_deconstruction_locals[current] = declared
                entries = self.block_deconstruction_locals[current]
                if spelling in entries:
                    entry = entries[spelling]
                    return entry[0] if entry and entry[1].end_byte <= node.start_byte else None
            current = current.parent
        return None

    def captured_guard_out_kind(self, node, method, raw, codec):
        """Explicit out local captured after a direct terminating negative guard."""
        if node.type != 'identifier' or method.type != 'method_declaration' or method.has_error:
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        ranges = local_scope_ranges(method, raw, codec)
        if not ranges or spelling not in ranges or ranges[spelling] is not None:
            return None
        current, callback = node.parent, None
        while current and current != method:
            if current.type == 'lambda_expression':
                if (callback is not None or current.has_error or
                        any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                            for c in current.named_children)):
                    return None
                callback = current
                shadows = anonymous_shadows(node, method, raw, codec)
                if shadows is None or spelling in shadows:
                    return None
            elif current.type in ('anonymous_method_expression', 'local_function_statement', 'query_expression',
                                  'switch_statement', 'labeled_statement'):
                return None
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                    return None
            elif current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, spelling, raw, codec) is not False:
                return None
            if current.type == 'block':
                if spelling in self.local_declarations(current, raw, codec):
                    return None
                if callback is not None:
                    declarations = self.explicit_out_declarations(current, raw, codec)
                    if spelling in declarations:
                        entry = declarations[spelling]
                        if not entry:
                            return None
                        kind, declaration, call, statement = entry
                        if (kind.type == 'implicit_type' or statement.type != 'if_statement' or
                                statement.has_error or statement.end_byte > callback.start_byte or
                                statement.child_by_field_name('alternative')):
                            return None
                        condition = statement.child_by_field_name('condition')
                        if (not condition or condition.type != 'prefix_unary_expression' or
                                not any(c.type == '!' for c in condition.children)):
                            return None
                        negated = [c for c in condition.named_children if c.type != 'comment']
                        if negated != [call]:
                            return None
                        branch = statement.child_by_field_name('consequence')
                        items = [c for c in branch.named_children if c.type != 'comment'] if branch and branch.type == 'block' else [branch]
                        if (not items or not items[-1] or items[-1].type not in ('return_statement', 'throw_statement') or
                                any(c.type != 'expression_statement' for c in items[:-1]) or
                                any(c.type == 'labeled_statement' and statement.end_byte < c.start_byte < callback.start_byte
                                    for c in current.named_children)):
                            return None
                        return kind
            current = current.parent
        return None

    def explicit_out_kind(self, node, method, raw, codec):
        entry = self.visible_out_declaration(node, method, raw, codec)
        return entry[0] if entry and entry[0].type != 'implicit_type' else None

    def embedded_foreach_if_out_declaration(self, statement, node, spelling, raw, codec):
        """A direct call condition assigns out locals before its true branch.

        An unbraced foreach body does not belong to the surrounding block's
        statement list. Walk only its enclosing if, not sibling statements,
        alternate branches or a conditional subexpression in the condition.
        """
        loop = statement.parent
        body = statement.child_by_field_name('consequence')
        condition = statement.child_by_field_name('condition')
        if (not loop or loop.type != 'foreach_statement' or loop.child_by_field_name('body') != statement or
                not body or not condition or condition.has_error):
            return None
        in_true_branch = body.start_byte <= node.start_byte < body.end_byte
        if condition.type == 'binary_expression':
            op, left, right = (condition.child_by_field_name(k) for k in ('operator','left','right'))
            if (not op or op.type != '&&' or not left or left.type != 'invocation_expression' or not right or
                    not (in_true_branch or right.start_byte <= node.start_byte < right.end_byte)):
                return None
            condition = left
        elif condition.type != 'invocation_expression' or not in_true_branch:
            return None
        variable = loop.child_by_field_name('left')
        if (not variable or variable.type != 'identifier' or
                raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling):
            return None
        arguments = condition.child_by_field_name('arguments')
        if not arguments:
            return None
        entries = []
        for argument in arguments.named_children:
            if argument.type != 'argument':
                continue
            values = [child for child in argument.children if child.type != 'comment']
            if len(values) != 2 or values[0].type != 'out' or values[1].type != 'declaration_expression':
                continue
            declaration = values[1]
            kind, name = declaration.child_by_field_name('type'), declaration.child_by_field_name('name')
            if (kind and name and name.type == 'identifier' and
                    raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == spelling):
                entries.append((kind, declaration, condition, statement))
        return entries[0] if len(entries) == 1 else None

    def return_out_conjunction_dominates(self, left, call):
        """A true && chain necessarily evaluates the exact out-producing call."""
        current = call
        while current and current != left:
            parent = current.parent
            if not parent:
                return False
            if parent.type == 'parenthesized_expression':
                values = [c for c in parent.named_children if c.type != 'comment']
                if values != [current]:
                    return False
            elif parent.type == 'binary_expression':
                op = parent.child_by_field_name('operator')
                if not op or op.type != '&&' or current not in (
                        parent.child_by_field_name('left'), parent.child_by_field_name('right')):
                    return False
            else:
                return False
            current = parent
        return current == left

    def visible_out_declaration(self, node, method, raw, codec):
        """A lexically visible out local with a dominating declaration."""
        if node.type != 'identifier':
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        ranges = local_scope_ranges(method, raw, codec)
        if not ranges or spelling not in ranges or ranges[spelling] is not None:
            return None
        current = node.parent
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                'query_expression'):
                return None
            if current.type == 'if_statement':
                embedded = self.embedded_foreach_if_out_declaration(current, node, spelling, raw, codec)
                if embedded:
                    return embedded
            if current.type == 'block':
                if spelling in self.local_declarations(current, raw, codec):
                    return None
                declarations = self.explicit_out_declarations(current, raw, codec)
                if spelling in declarations:
                    entry = declarations[spelling]
                    if not entry:
                        return None
                    kind, declaration, call, statement = entry
                    if node.start_byte <= declaration.end_byte:
                        return None
                    if node.start_byte >= statement.end_byte:
                        return entry if statement.type != 'return_statement' else None
                    if statement.type == 'if_statement':
                        for branch in ('consequence', 'alternative'):
                            body = statement.child_by_field_name(branch)
                            if body and body.start_byte <= node.start_byte < body.end_byte:
                                return entry
                    ancestor = node.parent
                    while ancestor and ancestor != statement:
                        if ancestor.type == 'binary_expression':
                            op, left, right = (ancestor.child_by_field_name(field) for field in ('operator', 'left', 'right'))
                            if (op and op.type in ('&&', '||') and left and right and
                                    left.start_byte <= call.start_byte < left.end_byte and
                                    right.start_byte <= node.start_byte < right.end_byte):
                                if statement.type == 'return_statement' and (kind.type == 'implicit_type' or op.type != '&&' or
                                        not self.return_out_conjunction_dominates(left, call)):
                                    return None
                                return entry
                        ancestor = ancestor.parent
                    return None
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                    return None
            if current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, spelling, raw, codec) is not False:
                return None
            current = current.parent
        return None

    def switch_case_pattern_kind(self, node, method, raw, codec):
        """A single direct declaration case, for exact nominal argument proof."""
        if node.type != 'identifier':
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        ranges = local_scope_ranges(method, raw, codec)
        if not ranges or spelling not in ranges or ranges[spelling] is not None:
            return None
        parameters = method.child_by_field_name('parameters')
        if any(p.type == 'parameter' and (name := p.child_by_field_name('name')) and
               raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == spelling
               for p in (parameters.named_children if parameters else ())):
            return None
        current = node.parent
        while current and current != method:
            if current.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                                'query_expression', 'labeled_statement'):
                return None
            if current.type in ('block', 'switch_section') and spelling in self.local_declarations(current, raw, codec):
                return None
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                    return None
            if current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, spelling, raw, codec) is not False:
                return None
            if current.type == 'switch_section':
                children = [c for c in current.children if c.type != 'comment']
                previous = current.prev_named_sibling
                while previous and previous.type == 'comment':
                    previous = previous.prev_named_sibling
                preceding = ([c for c in previous.children if c.type != 'comment']
                             if previous and previous.type == 'switch_section' else [])
                if (len(children) >= 4 and children[0].type == 'case' and
                        children[1].type == 'declaration_pattern' and children[2].type == ':' and
                        children[2].end_byte <= node.start_byte and not current.has_error and
                        not (preceding and preceding[-1].type == ':')):
                    pattern = children[1]
                    name, kind = pattern.child_by_field_name('name'), pattern.child_by_field_name('type')
                    if (name and kind and kind.type != 'implicit_type' and
                            raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == spelling):
                        return kind
                return None
            current = current.parent
        return None

    def positive_pattern_kind(self, node, method, raw, codec):
        """Exact type of a declaration pattern on a definitely-positive path."""
        if node.type != 'identifier':
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        # Pattern names are opaque blockers in the existing cached lexical
        # inventory. Do not walk the if/&& ancestors for ordinary identifiers.
        ranges = local_scope_ranges(method, raw, codec)
        if not ranges or spelling not in ranges or ranges[spelling] is not None:
            return None
        parameters = method.child_by_field_name('parameters')
        if (parameters and parameters.type == 'implicit_parameter' and
                raw[parameters.start_byte:parameters.end_byte].decode(codec).removeprefix('@') == spelling):
            return None
        if any(p.type == 'parameter' and p.child_by_field_name('name') and
               raw[p.child_by_field_name('name').start_byte:p.child_by_field_name('name').end_byte].decode(codec).removeprefix('@') == spelling
               for p in (parameters.named_children if parameters else ())):
            return None

        def positive(condition, truth=True):
            pending, matches = [(condition, truth)], []
            while pending:
                part, satisfied = pending.pop()
                if not part:
                    continue
                if part.type in ('parenthesized_expression', 'prefix_unary_expression'):
                    items = [c for c in part.named_children if c.type != 'comment']
                    if len(items) == 1 and (part.type == 'parenthesized_expression' or
                                           any(c.type == '!' for c in part.children)):
                        pending.append((items[0], satisfied if part.type == 'parenthesized_expression' else not satisfied))
                elif part.type == 'binary_expression':
                    op = part.child_by_field_name('operator')
                    if op and (op.type == '&&' and satisfied or op.type == '||' and not satisfied):
                        pending.extend(((part.child_by_field_name('left'), satisfied),
                                        (part.child_by_field_name('right'), satisfied)))
                elif part.type == 'is_pattern_expression':
                    pattern = part.child_by_field_name('pattern')
                    if pattern and pattern.type == 'negated_pattern':
                        items = [c for c in pattern.named_children if c.type != 'comment']
                        pattern = items[0] if len(items) == 1 else None
                        satisfied = not satisfied
                    if satisfied and pattern and pattern.type == 'declaration_pattern':
                        name, kind = pattern.child_by_field_name('name'), pattern.child_by_field_name('type')
                        if name and kind and raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == spelling:
                            matches.append(kind)
            return matches[0] if len(matches) == 1 else None

        def direct_exit(branch, capture=False):
            while branch and branch.type == 'block':
                body = [c for c in branch.named_children if c.type != 'comment']
                branch = body[0] if len(body) == 1 else None
            exits = ('return_statement', 'throw_statement') if capture else (
                'return_statement', 'continue_statement', 'break_statement', 'throw_statement')
            return branch and branch.type in exits and not branch.has_error

        def captured_negative_guard(guard):
            # Only a direct negated declaration pattern followed by return
            # or throw is proven across an anonymous function boundary.
            # No boolean expression/branch inference is added for captures.
            condition = guard.child_by_field_name('condition')
            if guard.has_error or not direct_exit(guard.child_by_field_name('consequence'), capture=True):
                return None
            part = condition
            while part and part.type in ('parenthesized_expression', 'prefix_unary_expression'):
                items = [c for c in part.named_children if c.type != 'comment']
                if len(items) != 1 or (part.type == 'prefix_unary_expression' and
                                      not any(c.type == '!' for c in part.children)):
                    return None
                part = items[0]
            if not part or part.type != 'is_pattern_expression':
                return None
            kind = positive(condition, False)
            return kind if kind and kind.type != 'implicit_type' else None

        def first_branch_assignment(guard):
            # Only a direct simple assignment in the first statement of a
            # straight-line true branch. Its following statements can
            # execute or throw, but cannot bypass the initialization.
            if guard.has_error or guard.child_by_field_name('alternative'):
                return None
            branch = guard.child_by_field_name('consequence')
            items = [c for c in branch.named_children if c.type != 'comment'] if branch and branch.type == 'block' else [branch]
            if not items or any(not c or c.type != 'expression_statement' for c in items):
                return None
            expressions = [c for c in items[0].named_children if c.type != 'comment']
            if len(expressions) != 1 or expressions[0].type != 'assignment_expression':
                return None
            expression = expressions[0]
            left, operator, right = (expression.child_by_field_name(k) for k in ('left','operator','right'))
            if (not left or left.type != 'identifier' or not operator or operator.type != '=' or
                    not right or right.type != 'object_creation_expression' or right.has_error):
                return None
            return left, right.child_by_field_name('type')

        def assigned_negative_guard(guard):
            assignment = first_branch_assignment(guard)
            if not assignment:
                return None
            left, created = assignment
            if not created or raw[left.start_byte:left.end_byte].decode(codec).removeprefix('@') != spelling:
                return None
            condition = guard.child_by_field_name('condition')
            if (not condition or condition.type != 'prefix_unary_expression' or
                    not any(c.type == '!' for c in condition.children)):
                return None
            parts = [c for c in condition.named_children if c.type != 'comment']
            part = parts[0] if len(parts) == 1 else None
            while part and part.type == 'parenthesized_expression':
                parts = [c for c in part.named_children if c.type != 'comment']
                part = parts[0] if len(parts) == 1 else None
            if not part or part.type != 'is_pattern_expression':
                return None
            pattern = part.child_by_field_name('pattern')
            if not pattern or pattern.type != 'declaration_pattern':
                return None
            kind = positive(condition, False)
            if (not kind or kind.type not in ('identifier','qualified_name','alias_qualified_name') or
                    raw[kind.start_byte:kind.end_byte].decode(codec) != raw[created.start_byte:created.end_byte].decode(codec)):
                return None
            return kind

        current, captured = node.parent, False
        while current and current != method:
            if current.type == 'lambda_expression':
                if not captured:
                    names = anonymous_shadows(node, method, raw, codec)
                    if names is None or spelling in names:
                        return None
                body = current.child_by_field_name('body')
                if (current.has_error or not body or not body.start_byte <= node.start_byte < body.end_byte or
                        any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                            for c in current.children)):
                    return None
                captured = True
            elif current.type in ('anonymous_method_expression', 'local_function_statement',
                                  'query_expression', 'labeled_statement'):
                return None
            if captured and current.type in ('switch_section', 'switch_expression'):
                return None
            if current.type == 'block':
                if spelling in self.local_declarations(current, raw, codec):
                    return None
                # An abrupt true branch dominates subsequent statements in
                # this block only along paths where its condition was false.
                # A label could be entered without passing the guard.
                # The only preceding statements that affect this proof
                # are labels (barriers) and if statements with a direct
                # exit. Index them once per syntax block, retaining their
                # exact reverse order and per-use position checks.
                if current not in self.block_pattern_guards:
                    self.block_pattern_guards[current] = tuple(
                        previous for previous in reversed(current.named_children)
                        if previous.type == 'labeled_statement' or
                        previous.type == 'if_statement' and (direct_exit(previous.child_by_field_name('consequence')) or
                                                             first_branch_assignment(previous)))
                for previous in self.block_pattern_guards[current]:
                    if previous.end_byte > node.start_byte:
                        continue
                    if previous.type == 'labeled_statement':
                        break
                    kind = (captured_negative_guard(previous) if captured else
                            positive(previous.child_by_field_name('condition'), False)
                            if direct_exit(previous.child_by_field_name('consequence')) else assigned_negative_guard(previous))
                    if kind:
                        if not captured and not direct_exit(previous.child_by_field_name('consequence')):
                            self.assigned_pattern_receivers.add((node.id, method.id))
                        return kind
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                    return None
            if current.type in ('for_statement', 'using_statement', 'catch_clause') and scope_shadows(
                    current, spelling, raw, codec) is not False:
                return None
            if not captured and current.type in ('if_statement', 'conditional_expression'):
                if current.type == 'conditional_expression' and current.has_error:
                    return None
                for role, truth in (('consequence', True), ('alternative', False)):
                    branch = current.child_by_field_name(role)
                    if branch and branch.start_byte <= node.start_byte < branch.end_byte:
                        kind = positive(current.child_by_field_name('condition'), truth)
                        if kind:
                            return kind
            if not captured and current.type == 'binary_expression':
                op, right = current.child_by_field_name('operator'), current.child_by_field_name('right')
                if op and op.type in ('&&', '||') and right and right.start_byte <= node.start_byte < right.end_byte:
                    kind = positive(current.child_by_field_name('left'), op.type == '&&')
                    if kind:
                        return kind
            current = current.parent
        return None

    def coalesced_source_reference(self, node, method, owner, raw, codec, aliases):
        """Infer a source reference only from two identical nominal operands."""
        while node and node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if len(children) != 1:
                return None
            node = children[0]
        if not node or node.type != 'binary_expression':
            return None
        operator = node.child_by_field_name('operator')
        if not operator or operator.type != '??':
            return None

        def operand(value):
            if not value or value.type not in ('identifier', 'member_access_expression'):
                return None
            root = self.receiver(value, method, owner, raw, codec, aliases)
            reference = self.receiver_reference(root, owner) if root else None
            target = self.resolve(reference)
            if not target:
                nominal = self.linq_source_member_value(value, method, owner, raw, codec, aliases)
                reference = (owner, nominal[1:]) if nominal and nominal.startswith('@global::') else None
                target = self.resolve(reference)
            if not target or not reference or self.kinds.get(target) not in ('class', 'record', 'interface'):
                return None
            if reference[1].startswith('global::'):
                return reference[1]
            if not self.type_parameters.get(target):
                return 'global::' + target.replace('+', '.')
            return None

        left, right = (operand(node.child_by_field_name(side)) for side in ('left', 'right'))
        return (owner, left) if left and left == right and self.reference_type('@' + left) else None

    def local_bound_call_initializer(self, node, method, raw, codec, aliases):
        """Find the dominating implicit local/resource call, without inferring its return."""
        if (node.type != 'identifier' or self.global_var_alias or 'var' in self.simple_type_names or
                any('var' in scope for scope in aliases.values())):
            return None
        name = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')

        def initializer(declaration, variables, variable):
            kind = declaration.child_by_field_name('type')
            if not kind or kind.type != 'implicit_type' or len(variables) != 1 or declaration.has_error:
                return None
            field = variable.child_by_field_name('name')
            value = next((part for part in variable.named_children if part != field and part.type != 'comment'), None)
            if not value or value.type != 'invocation_expression' or value.has_error:
                return None
            function = value.child_by_field_name('function')
            called = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else function
            return called if called and called.type == 'identifier' else None

        current = node.parent
        while current and current != method:
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(name)
                if entry:
                    statement, declaration, variables, variable = entry
                    if (statement.end_byte > node.start_byte or
                            any(c.type not in ('variable_declaration', ';', 'using') for c in statement.children)):
                        return None
                    return initializer(declaration, variables, variable)
            elif current.type == 'using_statement':
                body = current.child_by_field_name('body')
                declarations = [c for c in current.named_children if c.type == 'variable_declaration']
                if body and body.start_byte <= node.start_byte < body.end_byte and len(declarations) == 1:
                    declaration = declarations[0]
                    variables = [v for v in declaration.named_children if v.type == 'variable_declarator']
                    matches = [v for v in variables if (n := v.child_by_field_name('name')) and
                               raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == name]
                    if matches:
                        return initializer(declaration, variables, matches[0]) if len(matches) == 1 else None
                if scope_shadows(current, name, raw, codec) is not False:
                    return None
            elif current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == name:
                    return None
            elif current.type in ('for_statement', 'catch_clause'):
                if scope_shadows(current, name, raw, codec) is not False:
                    return None
            elif current.type in SCOPED_EXPRESSIONS | {'switch_section', 'labeled_statement'}:
                return None
            current = current.parent
        return None

    def named_tuple_list_shape(self, kind, method, owner, raw, codec, aliases):
        """Preserve every explicitly named source/scalar/closed List slot of a CLR List tuple."""
        from csharp_method_candidates import SCALAR_TYPES
        generic = kind if kind and kind.type == 'generic_name' else kind.child_by_field_name('name') if kind else None
        if not generic or generic.type != 'generic_name':
            return None
        identifier = next((c for c in generic.named_children if c.type == 'identifier'), None)
        arguments = next((c for c in generic.named_children if c.type == 'type_argument_list'), None)
        values = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
        definition = 'System.Collections.Generic.List' + chr(96) + '1'
        prefix = raw[kind.start_byte:identifier.end_byte].decode(codec).removeprefix('@') if identifier else ''
        if (len(values) != 1 or values[0].type != 'tuple_type' or values[0].has_error or
                self.scoped_type(prefix, owner, method, 1) or
                self.scoped_type(prefix, owner, method, 1, external=True) != definition or definition in self.types):
            return None
        parts = [p for p in values[0].named_children if p.type != 'comment']
        tuple_type = 'System.ValueTuple' + chr(96) + str(len(parts))
        if not 2 <= len(parts) <= 7 or tuple_type in self.types or self.external_types.get(tuple_type, (None,))[0] != 'struct':
            return None
        shape = {}
        for part in parts:
            name, slot = part.child_by_field_name('name'), part.child_by_field_name('type')
            if part.type != 'tuple_element' or not name or name.type != 'identifier' or not slot:
                return None
            spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
            if spelling in shape or spelling == 'Rest' or re.fullmatch(r'Item[0-9]+', spelling):
                return None
            value = self.value_type(slot, raw, codec, owner, method, aliases)
            if value in SCALAR_TYPES | {'object'}:
                shape[spelling] = '#' + value
                continue
            if value and value.startswith('@global::') and not any(c in value for c in ('<', '!', '~', '?', '+', chr(96))):
                target = self.resolve((owner, value[1:]))
                if self.kinds.get(target) == 'class' and not self.type_parameters.get(target):
                    shape[spelling] = value[1:]
                    continue
            nominal = generic_parts(value) if value else None
            if (nominal and nominal[0] == '@external::' + definition and len(nominal[1]) == 1 and
                    nominal[1][0].startswith('global::') and not any(c in nominal[1][0] for c in ('<', '!', '~', '?', '+', chr(96))) and self.kinds.get(self.resolve((owner, nominal[1][0]))) == 'class' and
                    not self.type_parameters.get(self.resolve((owner, nominal[1][0])))):
                shape[spelling] = value[1:]
                continue
            return None
        return shape

    def named_tuple_lexical_local(self, identifier, method, raw, codec, allow_callback=False):
        """Find a unique earlier lexical local declaration, never a shadowed or captured guess."""
        spelling = raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@')
        current = identifier.parent
        callback = None
        while current and current != method:
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, variable = entry
                    if (statement.end_byte > identifier.start_byte or len(variables) != 1 or
                            any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                        return None, None
                    return (declaration, variable), callback
            elif current.type == 'lambda_expression' and allow_callback and callback is None:
                parameter = current.child_by_field_name('parameters')
                if (not parameter or parameter.type != 'implicit_parameter' or
                        raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@') == spelling):
                    return None, None
                callback = current
            elif current.type in SCOPED_EXPRESSIONS:
                if (current.type not in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause') or
                        scope_shadows(current, spelling, raw, codec) is not False):
                    return None, None
            current = current.parent
        return None, None

    def named_tuple_list_local_shape(self, identifier, method, owner, raw, codec, aliases):
        """An exact List tuple local from a private unique source method return or explicit declaration."""
        from csharp_scalar_binding import scalar_arguments, positional_literal_arguments
        entry, callback = self.named_tuple_lexical_local(identifier, method, raw, codec, True)
        if not entry:
            return None, None
        declaration, variable = entry
        kind = declaration.child_by_field_name('type')
        if not kind:
            return None, None
        if kind.type != 'implicit_type':
            return None, None
        if self.global_var_alias or 'var' in self.simple_type_names or any('var' in scope for scope in aliases.values()):
            return None, None
        initializer = next((c for c in variable.named_children if c != variable.child_by_field_name('name') and c.type != 'comment'), None)
        fn = initializer.child_by_field_name('function') if initializer and initializer.type == 'invocation_expression' else None
        if not fn or fn.type != 'identifier' or initializer.has_error:
            return None, None
        name = raw[fn.start_byte:fn.end_byte].decode(codec).removeprefix('@')
        row = self.named_tuple_list_methods.get((owner, name))
        names = local_names(method, raw, codec)
        if (not row or len(self.nominal_result_methods.get((owner, name), ())) != 1 or
                names is None or name in names or static_scope(method, raw, codec) or
                owner not in self.classes or (owner, name) in self.members or (owner, name) in self.nested_names or
                owner in self.incomplete_type_bases):
            return None, None
        signature, shape = row
        args = scalar_arguments(initializer, method, raw, codec, self, owner, aliases)
        if args is None:
            def typed(node):
                if node.type != 'identifier':
                    return None
                root = self.receiver(node, method, owner, raw, codec, aliases)
                ref = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
                return ref[1][1:] if ref and ref[1].startswith('#') else None
            args = positional_literal_arguments(initializer, raw, codec, scoped_value=typed)
        if (args is None or any(getattr(args, 'names', ())) or any(getattr(args, 'modes', ())) or
                list(args) != list(signature)):
            return None, None
        return shape, callback

    def named_tuple_parallel_index(self, callback, index, collection, method, owner, raw, codec, aliases):
        """Exact static Parallel.For(int,int,ParallelOptions,Action<int>) callback index."""
        from collections import Counter
        if not callback or index.type != 'identifier':
            return False
        parameter = callback.child_by_field_name('parameters')
        if not parameter or parameter.type != 'implicit_parameter' or parameter.text != index.text:
            return False
        spelling = raw[index.start_byte:index.end_byte].decode(codec).removeprefix('@')
        current = index.parent
        while current and current != callback:
            if current.type == 'block' and spelling in self.local_declarations(current, raw, codec):
                return False
            if current.type in SCOPED_EXPRESSIONS and (
                    current.type not in ('for_statement', 'foreach_statement', 'using_statement', 'catch_clause') or
                    scope_shadows(current, spelling, raw, codec) is not False):
                return False
            current = current.parent
        if current != callback:
            return False
        argument = callback.parent
        arguments = argument.parent if argument and argument.type == 'argument' else None
        call = arguments.parent if arguments and arguments.type == 'argument_list' else None
        fn = call.child_by_field_name('function') if call and call.type == 'invocation_expression' else None
        qualifier, member = (fn.child_by_field_name('expression'), fn.child_by_field_name('name')) if (
            fn and fn.type == 'member_access_expression') else (None, None)
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or member.text != b'For':
            return False
        typename = 'System.Threading.Tasks.Parallel'
        options = 'System.Threading.Tasks.ParallelOptions'
        name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        lexical = local_names(method, raw, codec)
        if (lexical is None or name in lexical or not self.unshadowed_qualifier(owner, name, require_type_name=False) or
                self.value_type(qualifier, raw, codec, owner, method, aliases) != '@external::' + typename):
            return False
        rows = [c for c in arguments.named_children if c.type != 'comment']
        if len(rows) != 4 or rows[-1] != argument or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows):
            return False
        operands = [[c for c in r.children if c.type != 'comment'] for r in rows]
        if any(len(o) != 1 for o in operands):
            return False
        start, end, opts, _ = [o[0] for o in operands]
        from csharp_scalar_binding import numeric_literal_type
        if (start.type != 'integer_literal' or numeric_literal_type(start.type,
                raw[start.start_byte:start.end_byte].decode(codec)) != 'int' or end.type != 'member_access_expression' or
                opts.type != 'object_creation_expression'):
            return False
        end_root, end_name = end.child_by_field_name('expression'), end.child_by_field_name('name')
        if (not end_root or end_root.type != 'identifier' or end_root.text != collection.text or
                not end_name or end_name.text != b'Count' or
                self.value_type(opts.child_by_field_name('type'), raw, codec, owner, method, aliases) != '@external::' + options):
            return False
        list_type = 'System.Collections.Generic.List' + chr(96) + '1'
        info = self.external_types.get(list_type)
        if (not info or len(info) <= 17 or info[4].get('Count') != 'int' or type(info[17]) is not int or info[17] != 0):
            return False
        info = self.external_types.get(typename)
        if not info or typename in self.types or info[0] != 'class' or 'For' not in info[2] or len(info) <= 45:
            return False
        expected = []
        state, result = 'System.Threading.Tasks.ParallelLoopState', 'System.Threading.Tasks.ParallelLoopResult'
        for type_name, kind in ((options, 'class'), (state, 'class'), (result, 'struct')):
            if type_name in self.types or self.external_types.get(type_name, (None,))[0] != kind:
                return False
        for arity in (1, 2):
            definition = 'System.Action' + chr(96) + str(arity)
            delegate = self.external_types.get(definition)
            if (not delegate or definition in self.types or delegate[0] != 'class' or
                    delegate[1][:1] != ('System.MulticastDelegate',)):
                return False
        for scalar in ('#int', '#long'):
            for extra in ((), (options,)):
                for action in ('System.Action' + chr(96) + '1<' + scalar + '>',
                               'System.Action' + chr(96) + '2<' + scalar + ',' + state + '>'):
                    expected.append((0, result, (scalar, scalar, *extra, action)))
                expected.append((1, result, (scalar, scalar, *extra, 'System.Func' + chr(96) + '1<$0>',
                    'System.Func' + chr(96) + '4<' + scalar + ',' + state + ',$0,$0>', 'System.Action' + chr(96) + '1<$0>')))
        observed = info[45].get('For', ())
        if not all(isinstance(sig, (list, tuple)) and len(sig) == 3 for sig in observed):
            return False
        return Counter((a, b, tuple(c)) for a,b,c in observed) == Counter(expected)

    def named_tuple_item_reference(self, node, method, owner, raw, codec, aliases):
        """Resolve an explicitly named slot of a proved indexed List tuple local."""
        if not self.named_tuple_member_names or node.type != 'member_access_expression' or node.has_error or method.type != 'method_declaration':
            return None
        receiver, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if spelling not in self.named_tuple_member_names:
            return None
        entry, _ = self.named_tuple_lexical_local(receiver, method, raw, codec)
        if not entry:
            return None
        declaration, variable = entry
        kind = declaration.child_by_field_name('type')
        if (not kind or kind.type != 'implicit_type' or self.global_var_alias or 'var' in self.simple_type_names or
                any('var' in scope for scope in aliases.values())):
            return None
        initializer = next((c for c in variable.named_children if c != variable.child_by_field_name('name') and c.type != 'comment'), None)
        if not initializer or initializer.type != 'element_access_expression' or initializer.has_error:
            return None
        collection = initializer.child_by_field_name('expression')
        subscript = initializer.child_by_field_name('subscript')
        rows = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
        operands = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
        if not collection or collection.type != 'identifier' or len(operands) != 1:
            return None
        shape, callback = self.named_tuple_list_local_shape(collection, method, owner, raw, codec, aliases)
        if not shape:
            return None
        slot = shape.get(spelling)
        if not slot or not slot.startswith(('global::', 'external::')):
            return None
        if callback:
            if not self.named_tuple_parallel_index(callback, operands[0], collection, method, owner, raw, codec, aliases):
                return None
        else:
            root = self.receiver(operands[0], method, owner, raw, codec, aliases) if operands[0].type == 'identifier' else None
            reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if not reference or reference[1] != '#int':
                return None
        info = self.external_types.get('System.Collections.Generic.List' + chr(96) + '1')
        if not info or len(info) <= 17 or type(info[17]) is not int or info[17] != 0:
            return None
        return owner, slot

    def nominal_source_tuple_reference(self, node, method, owner, raw, codec, aliases):
        """Exact explicitly declared unnamed tuple of closed source classes."""
        if node.type != 'tuple_type' or node.has_error:
            return None
        parts = [c for c in node.named_children if c.type != 'comment']
        if not 2 <= len(parts) <= 7:
            return None
        values = []
        for part in parts:
            kind = part.child_by_field_name('type')
            if (part.type != 'tuple_element' or part.child_by_field_name('name') or not kind or
                    kind.type not in ('identifier', 'qualified_name', 'alias_qualified_name')):
                return None
            reference = self.reference(kind, owner, method, raw, codec, aliases)
            target = self.resolve(reference)
            if (target not in self.classes or self.type_parameters.get(target) or
                    any(c in target for c in ('+', chr(96))) or target.startswith('file:') or
                    any(c in reference[1] for c in ('!', '~', '?', '<'))):
                return None
            values.append('global::' + target)
        # A distinct marker, not the legacy primitive tuple encoding:
        # ordinary tuple element/value conversions remain unchanged.
        return owner, 'nominal_tuple::<' + ','.join(values) + '>'

    def nominal_source_tuple_item_receiver(self, node, method, owner, raw, codec, aliases):
        """A direct ItemN receiver on a lexically proved explicit tuple local."""
        if node.type != 'member_access_expression' or node.has_error or method.type != 'method_declaration':
            return None
        instance, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not instance or instance.type != 'identifier' or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if not re.fullmatch(r'Item[1-7]', spelling):
            return None
        root = self.receiver(instance, method, owner, raw, codec, aliases, allow_nominal_tuple=True)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference or not reference[1].startswith('nominal_tuple::<'):
            return None
        parts = generic_parts(reference[1])
        index = int(spelling[-1]) - 1
        if not parts or index >= len(parts[1]):
            return None
        value = parts[1][index]
        return (owner, value) if value.startswith('global::') and self.resolve((owner, value)) in self.classes else None

    def receiver(self, node, method, owner, raw, codec, aliases, allow_nominal_tuple=False, allow_source_catch_member=False):
        def text(n):
            return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n else ''

        if node.type in ('parenthesized_expression', 'cast_expression'):
            reference = self.explicit_source_cast_reference(node, method, owner, raw, codec, aliases)
            if not reference and node.type == 'parenthesized_expression':
                reference = self.coalesced_source_reference(node, method, owner, raw, codec, aliases)
            return ('type', reference) if reference else None
        if node.type == 'object_creation_expression':
            reference = self.reference(node.child_by_field_name('type'), owner, method, raw, codec, aliases)
            return ('type', reference) if reference and self.resolve(reference) else None
        if node.type == 'invocation_expression':
            reference = (self.generic_source_result_reference(node, method, owner, raw, codec, aliases) or
                         self.framework_attribute_result_reference(node, method, owner, raw, codec, aliases) or
                         self.linq_element_result(node, method, owner, raw, codec, aliases))
            function = node.child_by_field_name('function')
            if not reference and function:
                if function.type == 'identifier' and (owner, text(function)) in self.same_owner_static_external_methods:
                    reference = self.own_static_external_result(node, method, owner, raw, codec, aliases)
                elif function.type == 'member_access_expression' and text(function.child_by_field_name('name')) == 'Match':
                    reference = self.regex_match_reference(node, method, owner, raw, codec, aliases)
            if not reference and function and function.type == 'member_access_expression' and text(
                    function.child_by_field_name('name')) in ('AddDays', 'AddHours', 'AddYears', 'GetOrAdd'):
                reference = self.external_expression_reference(node, method, owner, raw, codec, aliases)
            if not reference and function and function.type == 'member_access_expression' and text(
                    function.child_by_field_name('name')) == 'ToArray':
                reference = self.materialized_where_array(node, method, owner, raw, codec, aliases)
            if not reference and function and function.type == 'member_access_expression' and text(
                    function.child_by_field_name('name')) == 'ToList':
                reference = (self.materialized_where_list_reference(node, method, owner, raw, codec, aliases) or
                             self.linq_oftype_list_reference(node, method, owner, raw, codec, aliases))
            if (not reference and function and function.type == 'member_access_expression' and
                    function.child_by_field_name('expression') and
                    function.child_by_field_name('expression').type == 'typeof_expression'):
                from csharp_extension_binding import external_array_invocation
                element = external_array_invocation(node, method, owner, raw, codec, self, aliases)
                if element and element.startswith('@external::'):
                    reference = owner, element[1:] + '[]'
            if reference:
                return 'type', reference
            declaration = self.nested_open_generic_call_definition(node, method, owner, raw, codec, aliases)
            if declaration:
                return 'nested_open_member', declaration
            arguments = node.child_by_field_name('arguments')
            function = node.child_by_field_name('function')
            if method.type not in ('method_declaration', 'constructor_declaration') or not arguments or not function:
                return None
            explicit_this = function.type == 'member_access_expression'
            if explicit_this:
                instance = function.child_by_field_name('expression')
                function = function.child_by_field_name('name')
                if not instance or instance.type != 'this':
                    return None
            if not function or function.type != 'identifier':
                return None
            spelling = text(function)
            scoped = anonymous_shadows(node, method, raw, codec)
            if scoped is None or spelling in scoped or (
                    not explicit_this and spelling in possible_shadows(method, raw, codec)):
                return None
            count = sum(c.type == 'argument' for c in arguments.named_children)
            return 'call_result', (owner, spelling, explicit_this, static_scope(method, raw, codec), count)
        if node.type == 'element_access_expression':
            reference = self.generic_integer_indexer_reference(node, method, owner, raw, codec, aliases)
            return ('type', reference) if reference else None
        if node.type == 'member_access_expression':
            tuple_slot = self.named_tuple_item_reference(node, method, owner, raw, codec, aliases)
            if tuple_slot:
                return 'type', tuple_slot
            current = self.source_enumerator_current_reference(node, method, owner, raw, codec, aliases)
            if current:
                return 'type', current
            instance, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if instance and instance.type == 'this' and name and name.type == 'identifier':
                return 'member', (owner, text(name))
            if instance and instance.type in ('identifier', 'invocation_expression') and name and name.type == 'identifier':
                root = self.receiver(instance, method, owner, raw, codec, aliases)
                if root and root[0] in ('type', 'linq_iteration'):
                    reference = self.key_value_pair_getter_reference(self.receiver_reference(root, owner), text(name))
                    if reference:
                        return 'type', reference
            return None
        if node.type != 'identifier':
            return None

        name = text(node)
        declared_kind = (self.positive_pattern_kind(node, method, raw, codec) or
                         self.explicit_deconstruction_kind(node, method, raw, codec) or
                         self.captured_guard_out_kind(node, method, raw, codec))
        entry = self.visible_out_declaration(node, method, raw, codec) if not declared_kind else None
        if entry and entry[0].type != 'implicit_type':
            declared_kind = entry[0]
        if declared_kind:
            reference = self.reference(declared_kind, owner, method, raw, codec, aliases)
            return ('type', reference) if reference else None
        if entry and entry[0].type == 'implicit_type':
            value = self.inferred_out_value(entry[2], entry[1], method, owner, raw, codec, aliases)
            if value:
                return 'type', (owner, value[1:] if value.startswith('@') else '#' + value)
        if method.type == 'variable_declarator':
            parameters = self.field_lambda_context(node, method, owner, raw, codec, aliases)
            reference = parameters.get(name) if parameters is not None else None
            return ('type', reference) if reference else None
        blocks, current, lambda_scope_checked = [], node, False
        while current != method:
            current = current.parent
            if not current:
                return None
            # The local function itself is the declaring member, not a
            # nested scope to reject. Its own parameters are examined below.
            if current == method and current.type == 'local_function_statement':
                break
            if current.type in ('lambda_expression', 'anonymous_method_expression'):
                parameters = current.child_by_field_name('parameters')
                if parameters and parameters.type == 'implicit_parameter' and text(parameters) == name:
                    proved = self.contextual_parameters.get(current.id)
                    if proved and proved[0] == name:
                        return 'type', proved[1]
                    event = self.contextual_event_parameters.get(current.id, {}).get(name)
                    if event:
                        return 'type', event
                    action = self.own_multiargument_action_parameter(current, method, owner, raw, codec, aliases)
                    if action:
                        self.contextual_parameters[current.id] = name, action
                        return 'type', action
                    return self.linq_parameter(current, method, owner, raw, codec, aliases)
                for parameter in parameters.named_children if parameters and parameters.type == 'parameter_list' else ():
                    if parameter.type == 'parameter' and text(parameter.child_by_field_name('name')) == name:
                        ref = self.reference(parameter.child_by_field_name('type'), owner, method, raw, codec, aliases)
                        if not ref:
                            ref = self.contextual_event_parameters.get(current.id, {}).get(name)
                        return ('type', ref) if ref else None
                if not lambda_scope_checked and current.type == 'lambda_expression' and not current.has_error:
                    body = current.child_by_field_name('body')
                    if body and body.start_byte <= node.start_byte < body.end_byte:
                        # Local to this lambda, not a captured pattern from
                        # the containing method or another anonymous scope.
                        pattern_kind = self.positive_pattern_kind(node, current, raw, codec)
                        if pattern_kind and pattern_kind.type != 'implicit_type':
                            ref = self.reference(pattern_kind, owner, method, raw, codec, aliases)
                            return ('type', ref) if ref else None
                lambda_scope_checked = True
            elif current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier':
                    return None
                if text(variable) == name:
                    body = current.child_by_field_name('body')
                    if not body or not body.start_byte <= node.start_byte < body.end_byte:
                        return None
                    kind = current.child_by_field_name('type')
                    if not kind:
                        return None
                    if kind.type != 'implicit_type':
                        ref = self.reference(kind, owner, method, raw, codec, aliases)
                        return ('type', ref) if ref else None
                    if self.global_var_alias or 'var' in self.simple_type_names or any('var' in scope for scope in aliases.values()):
                        return None
                    collection = current.child_by_field_name('right')
                    if not collection:
                        return None
                    if collection.type == 'invocation_expression':
                        materialized = self.linq_scalar_interface_list_element(collection, method, owner, raw, codec, aliases)
                        if not materialized:
                            materialized = self.linq_foreach_source_element(collection, method, owner, raw, codec, aliases)
                        if not materialized:
                            namespaces = self.grouped_linq_namespaces(collection, owner, raw, codec)
                            materialized = self.concrete_external_where_element(collection, method, owner, raw, codec, aliases, namespaces)
                        if materialized:
                            return 'type', materialized
                    if collection.type == 'element_access_expression':
                        materialized = self.lookup_foreach_element(collection, method, owner, raw, codec, aliases)
                        if materialized:
                            return 'type', materialized
                    if collection.type in ('member_access_expression', 'identifier'):
                        nominal = self.linq_source_member_value(collection, method, owner, raw, codec, aliases)
                        # A direct identifier can be an exact readable
                        # source field/property. linq_source_member_value
                        # already excludes lexical shadows; only extend the
                        # nominal enumeration path to a verified CLI List<T>.
                        direct_list = (nominal and nominal.startswith(
                            '@external::System.Collections.Generic.List' + chr(96) + '1<'))
                        element = self.nominal_sequence_element(nominal) if (
                            collection.type == 'member_access_expression' or direct_list) else None
                        if nominal and nominal.startswith('@external::') and nominal.endswith('[]'):
                            # A source member declared as an actual CLI vector,
                            # not a legacy List suffix, has an exact element.
                            element = nominal[1:-2]
                        if element and element.startswith('external::') and element[10:] not in self.types and (
                                self.external_types.get(element[10:], (None,))[0] in ('class', 'interface', 'struct')):
                            return 'type', (owner, element)
                        if not element:
                            element = self.concurrent_bag_foreach_element(nominal)
                        if nominal and nominal.startswith('@global::'):
                            element = self.keyed_collection_element((owner, nominal[1:]), None, foreach=True)
                        if element and element.startswith('global::') and self.resolve((owner, element)):
                            return 'type', (owner, element)
                    if collection.type in ('member_access_expression', 'identifier'):
                        reference = self.external_expression_reference(collection, method, owner, raw, codec, aliases)
                        # A direct associated CLI getter can lead to a
                        # collection with a verified public nested enumerator.
                        # Do not use a legacy inferred collection or base
                        # IEnumerable conversion instead of the actual pattern.
                        if collection.type == 'member_access_expression':
                            getter = self.exact_external_getter_chain(collection, method, owner, raw, codec, aliases)
                            if getter and getter[1].startswith('external::'):
                                definition = getter[1][10:]
                                info = self.external_types.get(definition)
                                value = info[51].get('ForeachCurrent') if info and len(info) > 51 and isinstance(info[51], dict) else None
                                if (info and info[0] == 'class' and definition not in self.types and
                                        'GetEnumerator' in info[2] and 'GetEnumerator' in info[12] and
                                        'GetEnumerator' not in info[15] and isinstance(value, str) and value.startswith('@external::') and
                                        value[11:] not in self.types and self.external_types.get(value[11:], (None,))[0] == 'class' and
                                        self.exact_closed_nominal_slot(owner, value[1:])):
                                    return 'type', (owner, value[1:])
                        element = self.external_interface_sequence_element(reference, None)
                        if element and self.exact_closed_nominal_slot(owner, element):
                            return 'type', (owner, element)
                        pair = self.concurrent_dictionary_foreach_reference(reference)
                        if not pair and collection.type == 'identifier':
                            dictionary = 'System.Collections.Generic.IDictionary' + chr(96) + '2'
                            declared = self.declared_nominal_collection_reference(
                                collection, method, owner, raw, codec, aliases, frozenset({dictionary}),
                                foreach_collection=True)
                            pair = self.interface_dictionary_foreach_reference(declared)
                        if (not pair and collection.type == 'identifier' and reference and
                                reference[1].endswith('[key]')):
                            nominal_dictionary = self.declared_dictionary_reference(
                                collection, method, owner, raw, codec, aliases, foreach_collection=True,
                                allow_dictionary_creation=True)
                            pair = self.concrete_dictionary_foreach_reference(nominal_dictionary)
                        if not pair and not reference:
                            # An exact source Dictionary getter/field does
                            # not always populate the local receiver table.
                            # Preserve the full closed nominal slots, never
                            # infer a KeyValuePair from a lossy [key] value.
                            nominal = self.linq_source_member_value(collection, method, owner, raw, codec, aliases)
                            if nominal and nominal.startswith('@external::System.Collections.Generic.Dictionary' + chr(96) + '2<'):
                                pair = self.concrete_dictionary_foreach_reference((owner, nominal[1:]))
                        if pair:
                            return 'type', pair
                    root = self.receiver(collection, method, owner, raw, codec, aliases)
                    if not root and collection.type in ('identifier', 'invocation_expression'):
                        from csharp_extension_binding import declared_array_element
                        row = 'System.Data.DataRow'
                        # Reject malformed reuse of the foreach name in an
                        # inner/outer local, parameter, or loop/resource
                        # header. Do not infer a nominal element in an
                        # unverified conflicting declaration scope.
                        conflict = any(name in self.local_declarations(block, raw, codec) for block in blocks)
                        parameters = method.child_by_field_name('parameters')
                        conflict |= any(p.type == 'parameter' and text(p.child_by_field_name('name')) == name
                                        for p in parameters.named_children) if parameters else False
                        ancestor = current.parent
                        while ancestor and ancestor != method and not conflict:
                            if ancestor.type == 'block':
                                conflict = name in self.local_declarations(ancestor, raw, codec)
                            elif ancestor.type == 'foreach_statement':
                                outer_variable = ancestor.child_by_field_name('left')
                                conflict = (not outer_variable or outer_variable.type != 'identifier' or
                                            text(outer_variable) == name)
                            elif ancestor.type in ('for_statement', 'using_statement', 'catch_clause'):
                                conflict = scope_shadows(ancestor, name, raw, codec) is not False
                            elif ancestor.type in ('lambda_expression', 'anonymous_method_expression',
                                                   'local_function_statement', 'query_expression'):
                                conflict = True
                            ancestor = ancestor.parent
                        if not conflict and collection.type == 'identifier':
                            scopes = local_scope_ranges(method, raw, codec)
                            ranges = scopes.get(text(collection)) if scopes else None
                            conflict = sum(begin <= collection.start_byte < end for begin, end in ranges or ()) != 1
                        if (not conflict and ancestor == method and row not in self.types and
                                self.external_types.get(row, (None,))[0] == 'class'):
                            # Reuse the nominal vector declaration/overload
                            # proof for DataTable.Select (including a var
                            # local). Never infer a row from method spelling.
                            element = declared_array_element(collection, method, owner, raw, codec, self, aliases)
                            if element == '@external::' + row:
                                root = 'type', (owner, 'external::' + row + '[]')
                    if not root and collection.type == 'identifier':
                        names = local_names(method, raw, codec)
                        if names is not None:
                            root = self.implicit_member(collection, method, owner, raw, codec, names)
                    if root and root[0] == 'type':
                        # The generic-call proof returns a nominal CLR List,
                        # not the legacy [] encoding. Reuse the same exact
                        # enumerable element proof as a declared List member.
                        reference = self.receiver_reference(root, owner)
                        if reference and reference[1].startswith(
                                'external::System.Collections.Generic.List' + chr(96) + '1<'):
                            element = self.nominal_sequence_element('@' + reference[1])
                            if element and element.startswith('global::') and self.resolve((owner, element)):
                                return 'type', (owner, element)
                    return ('iteration', (root, owner)) if root else None
            elif current.type in ('for_statement', 'using_statement', 'catch_clause'):
                if current.type == 'for_statement':
                    initializer = current.child_by_field_name('initializer')
                    if (initializer and initializer.type == 'variable_declaration' and
                            initializer.end_byte <= node.start_byte and
                            not any(name in self.local_declarations(block, raw, codec) for block in blocks)):
                        matches = [v for v in initializer.named_children if v.type == 'variable_declarator' and
                                   text(v.child_by_field_name('name')) == name]
                        if len(matches) == 1:
                            kind = initializer.child_by_field_name('type')
                            if not kind:
                                return None
                            if kind.type == 'implicit_type':
                                from csharp_scalar_binding import numeric_literal_type
                                from csharp_method_candidates import SCALAR_TYPES
                                variables = [v for v in initializer.named_children if v.type == 'variable_declarator']
                                if (len(variables) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                                        any('var' in scope for scope in aliases.values())):
                                    return None
                                variable = matches[0]
                                variable_name = variable.child_by_field_name('name')
                                value = next((c for c in variable.named_children if c != variable_name and c.type != 'comment'), None)
                                scalar = (numeric_literal_type(value.type, text(value)) if value and
                                          value.type in ('integer_literal', 'real_literal') else None)
                                return ('type', (owner, '#' + scalar)) if scalar in SCALAR_TYPES else None
                            reference = self.reference(kind, owner, method, raw, codec, aliases)
                            return ('type', reference) if reference else None
                elif current.type == 'using_statement':
                    # The resource type is fixed throughout its body. A var
                    # resource with an exact new/cast initializer is equally
                    # nominal; never expose it in its own initializer.
                    body = current.child_by_field_name('body')
                    declarations = [c for c in current.named_children if c.type == 'variable_declaration']
                    if (body and body.start_byte <= node.start_byte < body.end_byte and
                            len(declarations) == 1 and not declarations[0].has_error and
                            not any(name in self.local_declarations(block, raw, codec) for block in blocks)):
                        declaration = declarations[0]
                        matches = [v for v in declaration.named_children if v.type == 'variable_declarator' and
                                   text(v.child_by_field_name('name')) == name]
                        if len(matches) == 1:
                            kind = declaration.child_by_field_name('type')
                            if not kind:
                                return None
                            if kind.type == 'implicit_type':
                                declarations = [c for c in declaration.named_children if c.type == 'variable_declarator']
                                if (len(declarations) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                                        any('var' in scope for scope in aliases.values())):
                                    return None
                                variable = matches[0]
                                variable_name = variable.child_by_field_name('name')
                                initializer = next((c for c in variable.named_children
                                                    if c != variable_name and c.type != 'comment'), None)
                                if initializer and initializer.type == 'invocation_expression':
                                    reference = self.static_external_image_from_stream_result(
                                        initializer, method, owner, raw, codec, aliases)
                                    return ('type', reference) if reference else None
                                if not initializer or initializer.type not in ('object_creation_expression', 'cast_expression'):
                                    return None
                                kind = initializer.child_by_field_name('type')
                            reference = self.reference(kind, owner, method, raw, codec, aliases)
                            return ('type', reference) if reference else None
                elif current.type == 'catch_clause' and allow_source_catch_member:
                    # An explicitly named source exception has a fixed
                    # receiver type throughout its own catch body. Keep
                    # filter/cross-scope and general argument proofs closed.
                    declarations = [c for c in current.named_children if c.type == 'catch_declaration']
                    declaration = declarations[0] if len(declarations) == 1 else None
                    body = current.child_by_field_name('body')
                    if declaration and text(declaration.child_by_field_name('name')) == name:
                        if (current.has_error or declaration.has_error or not body or
                                not body.start_byte <= node.start_byte < body.end_byte or
                                any(name in self.local_declarations(block,raw,codec) for block in blocks)):
                            return None
                        kind = declaration.child_by_field_name('type')
                        reference = self.reference(kind,owner,method,raw,codec,aliases)
                        target = self.resolve(reference)
                        exception = 'System.Exception'
                        if (target not in self.classes or '+' in target or self.type_parameters.get(target) or
                                exception in self.types or self.external_types.get(exception,(None,))[0] != 'class'):
                            return None
                        # Follow only the complete source class base path;
                        # an unresolved generic base or alternate source
                        # type is not an exception proof.
                        current_type, seen = target, set()
                        while current_type in self.classes and current_type not in seen:
                            if (current_type in self.incomplete_type_bases or self.type_parameters.get(current_type)):
                                break
                            seen.add(current_type)
                            base = self.bases.get(current_type)
                            if not base:
                                break
                            next_type = self.resolve(base,base=True)
                            if next_type:
                                current_type = next_type
                                continue
                            if (base[1].startswith('external::') and
                                    self.implicit_conversion('@'+base[1],'@external::'+exception)):
                                return 'type',reference
                            break
                        return None
                if scope_shadows(current, name, raw, codec) is not False:
                    return None
            elif current.type == 'switch_section':
                # A direct typed local in this case section has a known
                # type after its statement. Other case/pattern
                # declarations remain conservative switch-wide blockers.
                entry = self.local_declarations(current, raw, codec).get(name)
                if entry and not any(name in self.local_declarations(b, raw, codec) for b in blocks):
                    statement, declaration, variables, variable = entry
                    kind = declaration.child_by_field_name('type')
                    if (statement.end_byte > node.start_byte or not kind or
                            any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                        return None
                    if kind.type == 'implicit_type':
                        # Match the ordinary block's exact new/cast local proof,
                        # but retain the switch section's lifetime boundary.
                        if (len(variables) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                                any('var' in scope for scope in aliases.values())):
                            return None
                        variable_name = variable.child_by_field_name('name')
                        initializer = next((c for c in variable.named_children
                                            if c != variable_name and c.type != 'comment'), None)
                        if not initializer or initializer.type not in ('object_creation_expression', 'cast_expression'):
                            return None
                        kind = initializer.child_by_field_name('type')
                    reference = self.reference(kind, owner, method, raw, codec, aliases)
                    return ('type', reference) if reference else None
            elif current.type == 'switch_statement':
                names = local_names(current, raw, codec)
                if names is None:
                    return None
                # A declaration in a collected inner block dominates the
                # switch-wide scope. Let the ordinary block lookup validate
                # its declaration order/type instead of discarding it.
                if name in names and not any(name in self.local_declarations(block, raw, codec) for block in blocks):
                    assigned = self.assigned_cross_section_local_reference(node, current, blocks, method,
                                                                          owner, raw, codec, aliases)
                    return ('type', assigned) if assigned else None
            elif current.type in SCOPED_EXPRESSIONS:
                return None
            if current.type == 'block':
                blocks.append(current)
        for block in blocks:
            entry = self.local_declarations(block, raw, codec).get(name)
            if not entry:
                continue
            statement, declaration, variables, variable = entry
            using_declaration = any(c.type == 'using' for c in statement.children)
            if (statement.end_byte > node.start_byte or
                    any(c.type == 'modifier' for c in statement.named_children) or
                    any(c.type not in ('variable_declaration', ';', 'using') for c in statement.children)):
                return None
            type_node = declaration.child_by_field_name('type')
            if allow_nominal_tuple and type_node.type == 'tuple_type' and not using_declaration:
                nominal = self.nominal_source_tuple_reference(type_node, method, owner, raw, codec, aliases)
                if nominal:
                    return 'type', nominal
            if type_node.type == 'implicit_type':
                if (len(variables) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                        any('var' in scope for scope in aliases.values())):
                    return None
                variable_name = variable.child_by_field_name('name')
                initializer = next((c for c in variable.named_children
                                    if c != variable_name and c.type != 'comment'), None)
                if using_declaration and (not initializer or initializer.type not in (
                        'object_creation_expression', 'cast_expression')):
                    return None
                if initializer and initializer.type in ('identifier', 'member_access_expression'):
                    current = self.source_enumerator_current_reference(initializer, method, owner, raw, codec, aliases)
                    if current:
                        return 'type', current
                    # Infer a readable source member or an exact nominal CLI
                    # getter chain. Do not replace a nominal collection with
                    # the lossy array/keyed receiver encoding.
                    value = self.linq_source_member_value(initializer, method, owner, raw, codec, aliases)
                    if value and value.startswith('@global::') and '!' not in value and '~' not in value:
                        reference = owner, value[1:]
                        if self.resolve(reference):
                            return 'type', reference
                    if initializer.type == 'identifier' and self.alias_receiver_depth < 16:
                        # An implicit local initialized from an earlier typed
                        # local/parameter retains its exact compile-time type.
                        # Resolve at the initializer's lexical position; the
                        # declaration ordering guard above prevents self or
                        # forward aliases from supplying an inferred type.
                        self.alias_receiver_depth += 1
                        try:
                            root = self.receiver(initializer, method, owner, raw, codec, aliases)
                            reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
                            if reference and self.resolve(reference):
                                return 'type', reference
                        finally:
                            self.alias_receiver_depth -= 1
                    reference = (owner, value[1:]) if value and value.startswith('@external::') else None
                    if not reference and initializer.type == 'member_access_expression':
                        reference = self.external_expression_reference(initializer, method, owner, raw, codec, aliases)
                    if reference and reference[1].startswith('external::') and '!' not in reference[1] and '~' not in reference[1]:
                        parts = generic_parts(reference[1][10:])
                        definition = parts[0] if parts else reference[1][10:]
                        if (definition not in self.types and self.external_types.get(definition, (None,))[0] in
                                ('class', 'interface', 'struct')):
                            return 'type', reference
                if initializer and initializer.type == 'implicit_array_creation_expression':
                    values = next((c for c in initializer.named_children if c.type == 'initializer_expression'), None)
                    elements = [c for c in values.named_children if c.type != 'comment'] if values else []
                    if not elements or any(c.type != 'object_creation_expression' for c in elements):
                        return None
                    references = [self.reference(c.child_by_field_name('type'), owner, method, raw, codec, aliases)
                                  for c in elements]
                    if not references[0] or any(ref != references[0] for ref in references) or not self.resolve(references[0]):
                        return None
                    return 'type', (references[0][0], references[0][1] + '[]')
                if initializer and initializer.type == 'tuple_expression':
                    reference = scalar_tuple_reference(initializer, owner, raw, codec)
                    return ('type', reference) if reference else None
                if initializer and initializer.type == 'invocation_expression':
                    return self.receiver(initializer, method, owner, raw, codec, aliases)
                if initializer and initializer.type == 'as_expression':
                    reference = self.source_as_reference(initializer, method, owner, raw, codec, aliases)
                    return ('type', reference) if reference else None
                if initializer and initializer.type == 'element_access_expression':
                    reference = (self.source_indexer_result_reference(initializer, method, owner, raw, codec, aliases) or
                                 self.generic_integer_indexer_reference(initializer, method, owner, raw, codec, aliases) or
                                 self.external_expression_reference(initializer, method, owner, raw, codec, aliases) or
                                 self.source_enum_dictionary_local_reference(initializer, method, owner, raw, codec, aliases))
                    return ('type', reference) if reference else None
                if initializer and initializer.type == 'member_access_expression':
                    root = self.receiver(initializer, method, owner, raw, codec, aliases)
                    return root if root and root[0] == 'type' and root[1][1].startswith('tuple::<') else None
                if not initializer or initializer.type not in ('object_creation_expression', 'cast_expression'):
                    return None
                type_node = initializer.child_by_field_name('type')
            ref = self.reference(type_node, owner, method, raw, codec, aliases)
            if not ref:
                declaration = self.nested_open_generic_definition(type_node, method, owner, raw, codec, aliases)
                if declaration in self.unconstrained_nested_types:
                    return 'nested_open_member', declaration
            return ('type', ref) if ref else None

        # The implicit setter/init argument has the declared property's
        # (or indexer's) type. Local, pattern and anonymous-function
        # declarations have already been considered; never apply this to a
        # getter or to a different member with a parameter named value.
        if name == 'value' and method.type in ('property_declaration', 'indexer_declaration'):
            current = node.parent
            while current and current != method:
                if current.type == 'accessor_declaration':
                    if (current.parent.type == 'accessor_list' and current.parent.parent == method and
                            any(c.type in ('set', 'init') for c in current.children) and not method.has_error):
                        ref = self.reference(method.child_by_field_name('type'), owner, method, raw, codec, aliases)
                        if self.resolve(ref):
                            return 'type', ref
                    break
                current = current.parent

        parameters = method.child_by_field_name('parameters')
        if not parameters:
            return None
        matches = [p for p in parameters.named_children if p.type == 'parameter' and
                   text(p.child_by_field_name('name')) == name]
        if len(matches) == 1:
            kind = matches[0].child_by_field_name('type')
        elif not matches and any(c.type == 'params' for c in parameters.children) and text(parameters.child_by_field_name('name')) == name:
            kind = parameters.child_by_field_name('type')
        else:
            return None
        ref = self.reference(kind, owner, method, raw, codec, aliases)
        return ('type', ref) if ref else None

    def linq_operation_available(self, node, operation):
        """A verified framework name in an unambiguous LINQ import scope."""
        return operation not in self.linq_methods and self.linq_framework_import_available(node, operation)

    def linq_framework_import_available(self, node, operation):
        """Framework import only; caller must independently exclude source collisions."""
        scope, imported = node, self.implicit_collections or self.global_linq
        static_import = self.global_static_import
        while scope:
            imported = imported or scope.id in self.linq_scopes
            static_import = static_import or scope.id in self.static_scopes
            scope = scope.parent
        enumerable = self.external_types.get('System.Linq.Enumerable')
        return (imported and not static_import and
                'System.Linq.Enumerable' not in self.types and enumerable and enumerable[0] == 'class' and
                operation in enumerable[2])

    def source_grouped_count_extensions_absent(self, reference, namespaces):
        """Exclude the exact visible scalar/DataTable Count receivers on IGrouping."""
        tick = chr(96)
        grouping = 'System.Linq.IGrouping' + tick + '2'
        expected = 'external::' + grouping + '<#string,external::System.Data.DataRow>'
        if (not reference or reference[1] != expected or
                not self.framework_receiver_definitions(reference, 'Count') or
                self.external_types.get(grouping, (None,))[0] != 'interface' or grouping in self.types):
            return False
        return self.source_count_disjoint_scalar_receivers(namespaces)

    def source_count_disjoint_scalar_receivers(self, namespaces):
        """Known source Count receivers disjoint from a proved array/interface."""
        from csharp_assembly_types import valid_extension_namespace
        extensions = self.extension_bindings
        if (not namespaces or not self.source_extension_inventory_complete or
                not extensions or not extensions.global_scope_complete or extensions.static_import):
            return False
        rows = extensions.methods.get('Count', ())
        if 'Count' in self.source_extension_names and not rows:
            return False
        # The proved receiver is a disjoint array or interface. It cannot
        # reference/box-convert to String or DataTable, and extension
        # receiver conversions never use user-defined conversions.
        for row in rows:
            if not valid_extension_namespace(row[0]):
                return False
            if row[0] not in namespaces:
                continue
            if row[2] == 'string' and row[7] in (None, '@external::System.String'):
                definition = 'System.String'
            elif row[7] == '@external::System.Data.DataTable' and row[2] is None:
                definition = 'System.Data.DataTable'
            else:
                return False
            if (definition in self.types or
                    self.external_types.get(definition, (None,))[0] != 'class'):
                return False
        return True

    def framework_benign_nested_static_imports(self, node):
        """Only exact nested external static imports, already proved extension-free."""
        from csharp_extension_binding import nested_static_extension_import
        for scope, target in self.static_imports(node):
            qualified = target.removeprefix('global::')
            parent, _, child = qualified.rpartition('.')
            info = self.external_types.get(parent, ())
            if (not parent or not child or len(info) <= 15 or child not in info[15] or
                    not nested_static_extension_import('using static ' + target + ';', scope, self)):
                return False
        return True

    def framework_extension_candidates(self, name, node, method, namespaces, expected, metadata_slot=31,
                                       grouped_count_reference=None, string_vector_count=False, allow_nested_static_imports=False, source_dictionary_reference=None):
        """Verify every visible CLR extension candidate for a bounded framework family."""
        from collections import Counter
        from csharp_assembly_types import valid_extension_namespace
        if (not isinstance(namespaces, (set, frozenset)) or '' not in namespaces or
                any(not valid_extension_namespace(namespace) for namespace in namespaces) or
                not self.source_extension_inventory_complete):
            return None
        if name in self.source_extension_names and not (
                name == 'Count' and (grouped_count_reference is not None and
                self.source_grouped_count_extensions_absent(grouped_count_reference, namespaces) or
                string_vector_count and self.string_vector_sequence_conversion() and
                self.source_count_disjoint_scalar_receivers(namespaces)) or
                name == 'ToDictionary' and source_dictionary_reference is not None and
                self.source_list_dictionary_extensions_absent(source_dictionary_reference,namespaces)):
            return None
        extensions = self.extension_bindings
        if (extensions and (extensions.static_import or not extensions.global_scope_complete or
                any(imported.split('.')[0] in self.global_aliases for imported in extensions.imports)) or
                self.static_imports(node) and not (
                    allow_nested_static_imports and self.framework_benign_nested_static_imports(node))):
            return None
        inventory = self.external_types.get('System.Object', ())
        if (len(inventory) <= 29 or not isinstance(inventory[22], (tuple, list, set, frozenset)) or
                name not in inventory[22] or not isinstance(inventory[26], dict) or
                set(inventory[26]) != set(inventory[22]) or not isinstance(inventory[29], dict)):
            return None
        origins = inventory[26].get(name)
        rows = inventory[29].get(name)
        if (not isinstance(origins, (tuple, list)) or not origins or
                not all(valid_extension_namespace(namespace) for namespace in origins) or
                len(set(origins)) != len(origins) or not isinstance(rows, (tuple, list)) or not rows):
            return None
        owners, row_namespaces = [], set()
        for row in rows:
            if not isinstance(row, str) or row.count('|') != 1:
                return None
            namespace, definition = row.split('|')
            if not valid_extension_namespace(namespace) or not definition:
                return None
            row_namespaces.add(namespace)
            if namespace in namespaces:
                owners.append(definition)
        if row_namespaces != set(origins):
            return None
        counts = Counter(owners)
        for definition, count in counts.items():
            info = self.external_types.get(definition)
            if (definition not in expected or not info or info[0] != 'class' or definition in self.types or
                    len(info) <= metadata_slot or not isinstance(info[metadata_slot], dict)):
                return None
            signatures = info[metadata_slot].get(name)
            if not isinstance(signatures, (tuple, list)) or len(signatures) != count:
                return None
            normalized = []
            for signature in signatures:
                if (not isinstance(signature, (tuple, list)) or len(signature) != 3 or
                        type(signature[0]) is not int or not isinstance(signature[1], str) or
                        not isinstance(signature[2], (tuple, list)) or
                        not all(isinstance(formal, str) for formal in signature[2])):
                    return None
                normalized.append((signature[0], signature[1], tuple(signature[2])))
            if Counter(normalized) != Counter(expected[definition]):
                return None
        return set(counts)

    def framework_receiver_definitions(self, reference, operation):
        """Complete nominal receiver ancestry, including every generic interface."""
        if (not reference or not reference[1].startswith('external::') or
                not self.exact_closed_nominal_slot(reference[0], reference[1])):
            return None
        parts = generic_parts(reference[1])
        start = (parts[0] if parts else reference[1])[10:]
        pending, seen = [start], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            info = self.external_types.get(current)
            if (len(seen) >= 64 or not info or current in self.types or
                    info[0] not in ('class', 'interface', 'struct') or operation in info[2]):
                return None
            seen.add(current)
            generic_base, generic_interfaces = info[7] if len(info) >= 8 else (None, ())
            generic = ([generic_base] if generic_base else []) + list(generic_interfaces)
            if sum(base is None for base in info[1]) != len(generic):
                return None
            pending.extend(base for base in info[1] if base is not None)
            pending.extend(parent[0] for parent in generic)
        return seen

    def framework_data_table_as_enumerable(self, node, method, owner, raw, codec, aliases, namespaces,
                                           allow_nested_static_imports=False):
        """Exact DataTableExtensions.AsEnumerable(DataTable) -> closed DataRow sequence."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or any(
                child.type != 'comment' for child in args.named_children):
            return None
        member, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if (not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'AsEnumerable' or not source):
            return None
        reference = self.external_expression_reference(source, method, owner, raw, codec, aliases)
        if not reference or reference[1] != 'external::System.Data.DataTable':
            return None
        ancestry = self.framework_receiver_definitions(reference, 'AsEnumerable')
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        row_collection = 'System.Data.EnumerableRowCollection' + tick + '1'
        typed_table = 'System.Data.TypedTableBase' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        if (not ancestry or any(name in ancestry for name in (enumerable, typed_table, parallel))):
            return None
        expected = {
            'System.Data.DataTableExtensions': ((0, row_collection + '<System.Data.DataRow>', ('System.Data.DataTable',)),),
            'System.Data.TypedTableBaseExtensions': ((1, row_collection + '<$0>', (typed_table + '<$0>',)),),
            'System.Linq.Enumerable': ((1, enumerable + '<$0>', (enumerable + '<$0>',)),),
            'System.Linq.ParallelEnumerable': ((1, enumerable + '<$0>', (parallel + '<$0>',)),),
        }
        candidates = self.framework_extension_candidates('AsEnumerable', node, method, namespaces, expected,
                                                         allow_nested_static_imports=allow_nested_static_imports)
        result = 'external::' + row_collection + '<external::System.Data.DataRow>'
        return (owner, result) if (candidates and 'System.Data.DataTableExtensions' in candidates and
                                  self.exact_closed_nominal_slot(owner, result)) else None

    def exact_attribute_predicate(self, body, parameter, element, method, owner, raw, codec, aliases):
        """A static Attribute.IsDefined(MemberInfo, Type) Boolean predicate."""
        if not body or body.type != 'invocation_expression' or body.has_error:
            return False
        function, args = body.child_by_field_name('function'), body.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return False
        qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'IsDefined'):
            return False
        rows = [c for c in args.named_children if c.type != 'comment']
        if len(rows) != 2 or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows):
            return False
        values = [[c for c in row.children if c.type != 'comment'] for row in rows]
        if (any(len(row) != 1 for row in values) or values[0][0].type != 'identifier' or
                raw[values[0][0].start_byte:values[0][0].end_byte] != raw[parameter.start_byte:parameter.end_byte] or
                values[1][0].type != 'typeof_expression' or not values[1][0].child_by_field_name('type')):
            return False
        name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        lexical, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if (lexical is None or scoped is None or name in lexical or name in scoped or
                self.receiver(qualifier, method, owner, raw, codec, aliases) or
                not self.unshadowed_qualifier(owner, name, require_type_name=False) or
                self.value_type(qualifier, raw, codec, owner, method, aliases) != '@external::System.Attribute'):
            return False
        info = self.external_types.get('System.Attribute', ())
        if (len(info) <= 37 or info[0] != 'class' or info[1][:1] != ('System.Object',) or
                'System.Attribute' in self.types or not isinstance(info[37], dict)):
            return False
        group = info[37].get('IsDefined')
        owners = ('System.Reflection.Assembly', 'System.Reflection.MemberInfo',
                  'System.Reflection.Module', 'System.Reflection.ParameterInfo')
        expected = {(0, '#bool', (kind, 'System.Type') + suffix)
                    for kind in owners for suffix in ((), ('#bool',))}
        if (not isinstance(group, (tuple, list)) or len(group) != len(expected) or
                any(not isinstance(row, (tuple, list)) or len(row) != 3 or type(row[0]) is not int or
                    not isinstance(row[1], str) or not isinstance(row[2], (tuple, list)) or
                    any(not isinstance(part, str) for part in row[2]) for row in group) or
                {(arity, result, tuple(formals)) for arity, result, formals in group} != expected):
            return False
        if not element.startswith('@external::'):
            return False
        current, chain = element[11:], set()
        while current and current not in chain:
            item = self.external_types.get(current)
            if not item or current in self.types or item[0] != 'class':
                return False
            chain.add(current)
            if current == 'System.Object':
                break
            current = item[1][0] if item[1] else None
        return ('System.Object' in chain and 'System.Reflection.MemberInfo' in chain and
                chain.intersection(owners) == {'System.Reflection.MemberInfo'} and
                all(self.impossible_external_class_conversion(element, '@external::' + other)
                    for other in owners if other != 'System.Reflection.MemberInfo') and
                self.external_types.get('System.Type', (None,))[0] == 'class' and 'System.Type' not in self.types)

    def exact_reflection_attribute_absence_predicate(self, body, parameter, element, method, owner, raw, codec, aliases, namespaces):
        """Exact !MemberInfo.GetCustomAttributes(Type,bool).Any() on PropertyInfo."""
        if (not body or body.type != 'prefix_unary_expression' or body.has_error or
                element != '@external::System.Reflection.PropertyInfo' or
                [c.type for c in body.children if not c.is_named] != ['!']):
            return False
        values = [c for c in body.named_children if c.type != 'comment']
        any_call = values[0] if len(values) == 1 else None
        any_shape = self.grouped_linq_call(any_call, 'Any', 0, raw, codec)
        if not any_shape:
            return False
        attributes = any_shape[0]
        shape = self.grouped_linq_call(attributes, 'GetCustomAttributes', 2, raw, codec)
        if not shape:
            return False
        receiver, (attribute_type, inherit) = shape
        if (receiver.type != 'identifier' or raw[receiver.start_byte:receiver.end_byte] != raw[parameter.start_byte:parameter.end_byte] or
                attribute_type.type != 'typeof_expression' or not attribute_type.child_by_field_name('type') or
                inherit.type != 'boolean_literal' or self.external_types.get('System.Type', (None,))[0] != 'class' or
                'System.Type' in self.types):
            return False
        # typeof has the intrinsic Type identity; require a resolved
        # ordinary source or external attribute class, not opaque syntax.
        kind = self.value_type(attribute_type.child_by_field_name('type'), raw, codec, owner, method, aliases)
        source = self.resolve((owner, kind[1:])) if kind and kind.startswith('@global::') else None
        if (not (kind and kind.startswith('@external::') and self.external_types.get(kind[11:], (None,))[0] == 'class') and
                source not in self.classes):
            return False
        reference = owner, element[1:]
        info = self.external_types.get('System.Reflection.PropertyInfo', ())
        member = self.external_types.get('System.Reflection.MemberInfo', ())
        if (not info or info[0] != 'class' or info[1][:1] != ('System.Reflection.MemberInfo',) or
                not member or member[0] != 'class' or member[1][:1] != ('System.Object',) or
                any(n in self.types for n in ('System.Reflection.PropertyInfo','System.Reflection.MemberInfo')) or
                'GetCustomAttributes' in info[2]):
            return False
        proof = self.external_array_overloads(reference, 'GetCustomAttributes')
        if (not proof or proof[0] != 'object' or len(proof[1]) != 2 or
                {tuple(row) for row in proof[1]} != {('bool',), ('@external::System.Type','bool')}):
            return False
        if not self.external_extension_safe((owner, 'external::System.Array'), 'Any'):
            return False
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        queryable = 'System.Linq.IQueryable' + tick + '1'
        immutable = 'System.Collections.Immutable.ImmutableArray' + tick + '1'
        fn = 'System.Func' + tick + '2<$0,#bool>'
        expr = 'System.Linq.Expressions.Expression' + tick + '1<' + fn + '>'
        def group(receiver, predicate):
            return ((1, '#bool', (receiver+'<$0>',)), (1, '#bool', (receiver+'<$0>', predicate)))
        expected = {
            'System.Linq.Enumerable': group(enumerable, fn),
            'System.Linq.ParallelEnumerable': group(parallel, fn),
            'System.Linq.Queryable': group(queryable, expr),
            'System.Linq.ImmutableArrayExtensions': (*group(immutable, fn),
                (1, '#bool', (immutable+'+Builder<$0>',))),
        }
        candidates = self.framework_extension_candidates('Any', any_call, method, namespaces, expected)
        alternatives = {'System.Linq.ParallelEnumerable': (parallel,'class'),
                        'System.Linq.Queryable': (queryable,'interface'),
                        'System.Linq.ImmutableArrayExtensions': (immutable,'struct')}
        return bool(candidates and 'System.Linq.Enumerable' in candidates and
                    all(definition not in self.types and self.external_types.get(definition, (None,))[0] == kind
                        for declaring, (definition, kind) in alternatives.items() if declaring in candidates))

    def materialized_reflection_property_array(self, node, method, owner, raw, codec, aliases):
        """The exact accessor reflection filter and framework ToArray result."""
        if method.type != 'property_declaration':
            return None
        call = self.grouped_linq_call(node, 'ToArray', 0, raw, codec)
        if not call:
            return None
        namespaces = self.grouped_linq_namespaces(node, owner, raw, codec)
        reference = self.framework_external_array_where_reference(call[0], method, owner, raw, codec, aliases, namespaces,
                                                                  reflection_accessor=True)
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        immutable = 'System.Collections.Immutable.ImmutableArray' + tick + '1'
        item = 'external::System.Reflection.PropertyInfo'
        if reference != (owner, 'external::'+enumerable+'<'+item+'>'):
            return None
        ancestry = self.framework_receiver_definitions(reference, 'ToArray')
        if not ancestry:
            return None
        def group(receiver):
            return ((1, '$0[]', (receiver+'<$0>',)),)
        expected = {'System.Linq.Enumerable': group(enumerable),
                    'System.Linq.ParallelEnumerable': group(parallel),
                    'System.Linq.ImmutableArrayExtensions': group(immutable)}
        candidates = self.framework_extension_candidates('ToArray', node, method, namespaces, expected)
        if not candidates or 'System.Linq.Enumerable' not in candidates:
            return None
        if any(definition in ancestry or definition in self.types or self.external_types.get(definition, (None,))[0] != kind
               for declaring, definition, kind in (
                    ('System.Linq.ParallelEnumerable', parallel, 'class'),
                    ('System.Linq.ImmutableArrayExtensions', immutable, 'struct')) if declaring in candidates):
            return None
        return owner, item+'[]'

    def framework_external_array_where_reference(self, node, method, owner, raw, codec, aliases, namespaces, reflection_accessor=False):
        """Exact array -> ordinary framework Where -> closed IEnumerable element."""
        from csharp_extension_binding import declared_array_element, array_lambda_member
        if (not node or node.has_error or method.type not in ('method_declaration', 'constructor_declaration') and
                not (reflection_accessor and method.type == 'property_declaration')):
            return None
        if node.type == 'identifier':
            spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            current = node.parent
            while current and current != method:
                if current.type in SCOPED_EXPRESSIONS or current.type in ('switch_section', 'labeled_statement'):
                    return None
                if current.type == 'block':
                    entry = self.local_declarations(current, raw, codec).get(spelling)
                    if entry:
                        statement, declaration, variables, variable = entry
                        kind = declaration.child_by_field_name('type')
                        if (not kind or kind.type != 'implicit_type' or len(variables) != 1 or
                                statement.end_byte > node.start_byte or self.global_var_alias or 'var' in self.simple_type_names or
                                any('var' in scope for scope in aliases.values()) or
                                any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                            return None
                        scopes = local_scope_ranges(method, raw, codec)
                        ranges = scopes.get(spelling) if scopes else None
                        if sum(begin <= node.start_byte < end for begin, end in ranges or ()) != 1:
                            return None
                        initializer = next((c for c in variable.named_children if c.type not in ('identifier','comment')), None)
                        node = initializer
                        break
                current = current.parent
            else:
                return None
        call = self.grouped_linq_call(node, 'Where', 1, raw, codec)
        if not call:
            return None
        source, (selector,) = call
        shape = self.grouped_linq_lambda(selector)
        element = declared_array_element(source, method, owner, raw, codec, self, aliases, allow_property=reflection_accessor)
        if (not shape or not element or not element.startswith('@external::') or
                not self.exact_pair_slot(owner, element[1:]) or
                self.external_types.get(element[11:], (None,))[0] != 'class'):
            return None
        parameter, body = shape
        label = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        if reflection_accessor:
            if not self.exact_reflection_attribute_absence_predicate(body, parameter, element, method, owner, raw, codec, aliases, namespaces):
                return None
        elif not (body.type == 'boolean_literal' or
                  array_lambda_member(body, label, element, owner, raw, codec, self) == 'bool' or
                  self.exact_attribute_predicate(body, parameter, element, method, owner, raw, codec, aliases)):
            return None
        if ('System.Array' in self.types or not self.external_extension_safe((owner, 'external::System.Array'), 'Where')):
            return None
        candidates = self.framework_where_candidates(node, method, namespaces)
        if not candidates or 'System.Linq.Enumerable' not in candidates:
            return None
        return owner, 'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<' + element[1:] + '>'

    def framework_where_candidates(self, node, method, namespaces):
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        row_collection = 'System.Data.EnumerableRowCollection' + tick + '1'
        typed = 'System.Data.TypedTableBase' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        queryable = 'System.Linq.IQueryable' + tick + '1'
        immutable = 'System.Collections.Immutable.ImmutableArray' + tick + '1'
        fn2 = 'System.Func' + tick + '2<$0,#bool>'
        fn3 = 'System.Func' + tick + '3<$0,#int,#bool>'
        expr = 'System.Linq.Expressions.Expression' + tick + '1'
        def sig(source_type, result, fn):
            return 1, result + '<$0>', (source_type + '<$0>', fn)
        expected = {
            'System.Data.EnumerableRowCollectionExtensions': (sig(row_collection, row_collection, fn2),),
            'System.Data.TypedTableBaseExtensions': (sig(typed, row_collection, fn2),),
            'System.Linq.Enumerable': (sig(enumerable, enumerable, fn2), sig(enumerable, enumerable, fn3)),
            'System.Linq.ParallelEnumerable': (sig(parallel, parallel, fn2), sig(parallel, parallel, fn3)),
            'System.Linq.Queryable': (sig(queryable, queryable, expr + '<' + fn2 + '>'),
                                      sig(queryable, queryable, expr + '<' + fn3 + '>')),
            'System.Linq.ImmutableArrayExtensions': (sig(immutable, enumerable, fn2),),
        }
        return self.framework_extension_candidates('Where', node, method, namespaces, expected)

    def concrete_external_where_element(self, node, method, owner, raw, codec, aliases, namespaces):
        """A closed concrete CLR collection -> exact framework Where element."""
        from csharp_extension_binding import array_lambda_member

        call = self.grouped_linq_call(node, 'Where', 1, raw, codec)
        if not call or not namespaces or 'System.Linq' not in namespaces:
            return None
        source, (selector,) = call
        shape = self.grouped_linq_lambda(selector)
        if not shape or source.type not in ('identifier', 'member_access_expression'):
            return None
        reference = self.external_expression_reference(source, method, owner, raw, codec, aliases)
        if (not reference or not reference[1].startswith('external::') or
                not self.exact_pair_slot(owner, reference[1]) or
                self.external_types.get(reference[1][10:], (None,))[0] != 'class'):
            return None
        pending, seen, elements = [reference[1][10:]], set(), set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            info = self.external_types.get(current, ())
            if (not info or current in self.types or info[0] not in ('class', 'interface') or 'Where' in info[2] or
                    len(seen) > 64 or info[0] == 'class' and (len(info) <= 14 or info[14] is not False)):
                return None
            generic_base, generic_interfaces = info[7] if len(info) > 7 else (None, ())
            concrete = info[38].get('ConcreteInterfaces', ()) if len(info) > 38 and isinstance(info[38], dict) else ()
            # All generic slots must be concrete closed interface
            # projections; never reinterpret an unknown VAR/TypeSpec.
            if (generic_base or generic_interfaces or not isinstance(concrete, (tuple, list)) or
                    sum(b is None for b in info[1]) != len(concrete)):
                return None
            for projection in concrete:
                element = self.external_interface_sequence_element((owner, projection), 'Where')
                if not element:
                    return None
                elements.add(element)
            pending.extend(b for b in info[1] if b is not None)
        if len(elements) != 1:
            return None
        element = next(iter(elements))
        if (not element.startswith('external::') or not self.exact_pair_slot(owner, element) or
                self.external_types.get(element[10:], (None,))[0] != 'class'):
            return None
        parameter, body = shape
        label = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        if body.type != 'boolean_literal' and array_lambda_member(body, label, '@' + element, owner, raw, codec, self) != 'bool':
            return None
        candidates = self.framework_where_candidates(node, method, namespaces)
        if not candidates or 'System.Linq.Enumerable' not in candidates:
            return None
        tick = chr(96)
        alternatives = {'System.Linq.ParallelEnumerable': 'System.Linq.ParallelQuery' + tick + '1',
                        'System.Data.EnumerableRowCollectionExtensions': 'System.Data.EnumerableRowCollection' + tick + '1',
                        'System.Data.TypedTableBaseExtensions': 'System.Data.TypedTableBase' + tick + '1',
                        'System.Linq.ImmutableArrayExtensions': 'System.Collections.Immutable.ImmutableArray' + tick + '1'}
        if any(x in seen for x in ('System.Linq.IQueryable', 'System.Linq.IQueryable' + tick + '1', *alternatives.values())):
            return None
        for candidate, definition in alternatives.items():
            if candidate not in candidates:
                continue
            # Ordinary class/struct user-defined conversions are declared
            # on the source or target class chain. Source ancestry was
            # entirely operator-free above; require the same target proof.
            target_seen = set()
            current = definition
            while current and current not in target_seen:
                info = self.external_types.get(current, ())
                if (not info or info[0] not in ('class', 'struct') or current in self.types or
                        len(info) <= 14 or info[14] is not False):
                    return None
                if current == 'System.Object':
                    break
                if current in seen or not info[1] or not info[1][0]:
                    return None
                target_seen.add(current)
                current = info[1][0]
            else:
                return None
        return owner, element

    def framework_data_row_where_parameter(self, node, method, owner, raw, codec, aliases, namespaces):
        """One implicit DataRow predicate parameter after exact DataTable.AsEnumerable."""
        call = self.grouped_linq_call(node, 'Where', 1, raw, codec)
        if not call:
            return None
        source, (selector,) = call
        shape = self.grouped_linq_lambda(selector)
        reference = self.framework_data_table_as_enumerable(source, method, owner, raw, codec, aliases, namespaces,
                                                              allow_nested_static_imports=True)
        if not shape or not reference:
            return None
        tick = chr(96)
        row_collection = 'System.Data.EnumerableRowCollection' + tick + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        typed = 'System.Data.TypedTableBase' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        queryable = 'System.Linq.IQueryable' + tick + '1'
        immutable = 'System.Collections.Immutable.ImmutableArray' + tick + '1'
        ancestry = self.framework_receiver_definitions(reference, 'Where')
        info = self.external_types.get(row_collection, ())
        if (reference[1] != 'external::' + row_collection + '<external::System.Data.DataRow>' or
                not ancestry or enumerable not in ancestry or
                any(definition in ancestry for definition in (typed, parallel, queryable, immutable)) or
                len(info) < 8 or not any(p[0] == enumerable and tuple(p[1]) == (0,) for p in info[7][1])):
            return None
        fn2 = 'System.Func' + tick + '2<$0,#bool>'
        fn3 = 'System.Func' + tick + '3<$0,#int,#bool>'
        expr = 'System.Linq.Expressions.Expression' + tick + '1'
        def sig(source, result, fn):
            return 1, result + '<$0>', (source + '<$0>', fn)
        expected = {
            'System.Data.EnumerableRowCollectionExtensions': (sig(row_collection, row_collection, fn2),),
            'System.Data.TypedTableBaseExtensions': (sig(typed, row_collection, fn2),),
            'System.Linq.Enumerable': (sig(enumerable, enumerable, fn2), sig(enumerable, enumerable, fn3)),
            'System.Linq.ParallelEnumerable': (sig(parallel, parallel, fn2), sig(parallel, parallel, fn3)),
            'System.Linq.Queryable': (sig(queryable, queryable, expr + '<' + fn2 + '>'),
                                      sig(queryable, queryable, expr + '<' + fn3 + '>')),
            'System.Linq.ImmutableArrayExtensions': (sig(immutable, enumerable, fn2),),
        }
        candidates = self.framework_extension_candidates('Where', node, method, namespaces, expected,
                                                         allow_nested_static_imports=True)
        if not candidates or not candidates.intersection(('System.Linq.Enumerable', 'System.Data.EnumerableRowCollectionExtensions')):
            return None
        return owner, 'external::System.Data.DataRow'

    def framework_select_parameter_reference(self, node, reference, method, owner, raw, codec, namespaces,
                                             allow_exact_list=False, require_enumerable_result=False, keyed_base=None):
        """Infer a single implicit selector parameter on exact row/Enumerable sequences."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        if (not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'Select' or
                len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name')):
            return None
        values = [c for c in rows[0].children if c.type != 'comment']
        expression = values[0] if len(values) == 1 else None
        parameter = expression.child_by_field_name('parameters') if expression and expression.type == 'lambda_expression' else None
        if not parameter or parameter.type != 'implicit_parameter':
            return None
        parts = generic_parts(reference[1]) if reference else None
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        row_collection = 'System.Data.EnumerableRowCollection' + tick + '1'
        typed_table = 'System.Data.TypedTableBase' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        queryable = 'System.Linq.IQueryable' + tick + '1'
        immutable = 'System.Collections.Immutable.ImmutableArray' + tick + '1'
        list_name = 'System.Collections.Generic.List' + tick + '1'
        exact_list = bool(allow_exact_list and parts and parts[0] == 'external::' + list_name)
        if (not parts or not exact_list and parts[0] not in ('external::' + enumerable, 'external::' + row_collection) or
                len(parts[1]) != 1 or not self.exact_closed_nominal_slot(owner, parts[1][0])):
            return None
        if exact_list and self.nominal_sequence_element('@' + reference[1], 'Select') != parts[1][0]:
            return None
        ancestry = self.framework_receiver_definitions(reference, 'Select')
        if (not ancestry or enumerable not in ancestry or
                any(name in ancestry for name in (typed_table, parallel, queryable, immutable))):
            return None
        if parts[0] == 'external::' + row_collection:
            info = self.external_types.get(row_collection, ())
            if len(info) < 8 or not any(isinstance(projection, (tuple, list)) and len(projection) == 2 and
                                        projection[0] == enumerable and tuple(projection[1]) == (0,)
                                        for projection in info[7][1]):
                return None
        func2 = 'System.Func' + tick + '2<$0,$1>'
        func3 = 'System.Func' + tick + '3<$0,#int,$1>'
        expression_type = 'System.Linq.Expressions.Expression' + tick + '1'
        def signature(sequence, result, selector):
            return 2, result + '<$1>', (sequence + '<$0>', selector)
        expected = {
            'System.Data.EnumerableRowCollectionExtensions': (signature(row_collection, row_collection, func2),),
            'System.Data.TypedTableBaseExtensions': (signature(typed_table, row_collection, func2),),
            'System.Linq.Enumerable': (signature(enumerable, enumerable, func2), signature(enumerable, enumerable, func3)),
            'System.Linq.ParallelEnumerable': (signature(parallel, parallel, func2), signature(parallel, parallel, func3)),
            'System.Linq.Queryable': (
                signature(queryable, queryable, expression_type + '<' + func2 + '>'),
                signature(queryable, queryable, expression_type + '<' + func3 + '>')),
            'System.Linq.ImmutableArrayExtensions': (signature(immutable, enumerable, func2),),
        }
        candidates = self.framework_extension_candidates('Select', node, method, namespaces, expected)
        if not candidates:
            return None
        if ('System.Linq.Enumerable' not in candidates and
                not (parts[0] == 'external::' + row_collection and
                     'System.Data.EnumerableRowCollectionExtensions' in candidates)):
            return None
        if exact_list or keyed_base:
            # A class receiver could admit user-defined conversions to an
            # unrelated class/struct. The interface-only proof above never
            # needs this extra exclusion. Check all visible nominal rivals.
            competing = {'System.Data.EnumerableRowCollectionExtensions': row_collection,
                         'System.Data.TypedTableBaseExtensions': typed_table,
                         'System.Linq.ParallelEnumerable': parallel,
                         'System.Linq.ImmutableArrayExtensions': immutable}
            if 'System.Linq.Enumerable' not in candidates:
                return None
            def operator_free(names):
                return all(self.external_types[n][0] == 'interface' or
                           self.external_types[n][0] in ('class', 'struct') and
                           len(self.external_types[n]) > 14 and self.external_types[n][14] is False
                           for n in names)
            concrete_ancestry = self.framework_receiver_definitions(keyed_base, 'Select') if keyed_base else ancestry
            concrete = generic_parts(keyed_base[1])[0][10:] if keyed_base else list_name
            if (not concrete_ancestry or enumerable not in concrete_ancestry or
                    queryable in concrete_ancestry or not operator_free(concrete_ancestry)):
                return None
            for candidate, receiver in competing.items():
                if candidate not in candidates:
                    continue
                other = self.grouped_linq_ancestry(receiver)
                if not other or receiver in concrete_ancestry or concrete in other or not operator_free(other):
                    return None
        if require_enumerable_result:
            # The grouped projection needs the Enumerable.Select result,
            # not just a contextual parameter. The exact IEnumerable source
            # cannot implicitly convert to the distinct alternate receiver
            # kinds below. Check every *visible* candidate's metadata;
            # older frameworks need not contain unrelated newer APIs whose
            # declarations are absent from the complete scope inventory.
            if parts[0] != 'external::' + enumerable or 'System.Linq.Enumerable' not in candidates:
                return None
            alternatives = {
                'System.Linq.Queryable': (queryable, 'interface'),
                'System.Linq.ParallelEnumerable': (parallel, 'class'),
                'System.Data.EnumerableRowCollectionExtensions': (row_collection, 'class'),
                'System.Data.TypedTableBaseExtensions': (typed_table, 'class'),
                'System.Linq.ImmutableArrayExtensions': (immutable, 'struct'),
            }
            if any(definition in self.types or self.external_types.get(definition, (None,))[0] != kind
                   for declaring, (definition, kind) in alternatives.items() if declaring in candidates):
                return None
        # Both applicable one-parameter selector shapes have the same
        # input element type. We do not claim a particular framework target.
        return owner, parts[1][0]

    def framework_grouped_data_rows(self, node, method, owner, raw, codec, aliases, namespaces):
        """Exact AsEnumerable().GroupBy(row => row.Field<DateTime>(...).ToString(...))."""
        call = self.grouped_linq_call(node, 'GroupBy', 1, raw, codec)
        if not call:
            return None
        source, (selector,) = call
        shape = self.grouped_linq_lambda(selector)
        reference = self.framework_data_table_as_enumerable(source, method, owner, raw, codec, aliases, namespaces)
        if not shape or not reference:
            return None
        parameter, body = shape
        format_call = self.grouped_linq_call(body, 'ToString', 1, raw, codec)
        if not format_call:
            return None
        field, (format_string,) = format_call
        if (format_string.type not in ('string_literal', 'verbatim_string_literal', 'raw_string_literal') or
                raw[format_string.start_byte:format_string.end_byte].decode(codec).lower().endswith('u8')):
            return None
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        grouping = 'System.Linq.IGrouping' + tick + '2'
        fn = 'System.Func' + tick + '2<$0,$1>'
        signature = 2, enumerable + '<' + grouping + '<$1,$0>>', (enumerable + '<$0>', fn)
        if not self.grouped_linq_signature_proof(node, reference, 'GroupBy', signature, owner, raw, codec, data_row=True):
            return None
        row = owner, 'external::System.Data.DataRow'
        name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        binding = name, row
        previous = self.contextual_parameters.get(selector.id)
        if previous is not None and previous != binding:
            return None
        # Only the exact selector parameter may be the Field receiver.
        function = field.child_by_field_name('function') if field.type == 'invocation_expression' else None
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        if (not receiver or receiver.type != 'identifier' or
                raw[receiver.start_byte:receiver.end_byte] != raw[parameter.start_byte:parameter.end_byte]):
            return None
        self.contextual_parameters[selector.id] = binding
        try:
            result = self.framework_data_row_field_result(field, method, owner, raw, codec, aliases, namespaces)
        finally:
            if previous is None:
                self.contextual_parameters.pop(selector.id, None)
        date = 'external::System.DateTime'
        if (result != '@' + date or self.external_types.get(date[10:], (None,))[0] != 'struct' or
                self.external_scalar_method_result((owner, date), 'ToString', ('string',)) != 'string'):
            return None
        info = self.external_types.get(grouping)
        if (not info or info[0] != 'interface' or grouping in self.types or len(info) <= 34 or
                type(info[34].get('Key')) is not int or info[34]['Key'] != 0 or len(info) <= 7 or
                info[7][0] or len(info[7][1]) != 1 or info[7][1][0][0] != enumerable or
                tuple(info[7][1][0][1]) != (1,) or set(info[1]) != {None, 'System.Collections.IEnumerable'}):
            return None
        group = 'external::' + grouping + '<#string,' + row[1] + '>'
        sequence = owner, 'external::' + enumerable + '<' + group + '>'
        return sequence if self.exact_closed_nominal_slot(owner, sequence[1]) else None

    def framework_grouped_count(self, node, reference, method, owner, raw, codec, namespaces):
        """Exact parameterless Enumerable.Count on the verified grouping interface."""
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        queryable = 'System.Linq.IQueryable' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        ancestry = self.framework_receiver_definitions(reference, 'Count')
        if (not ancestry or enumerable not in ancestry or any(name in ancestry for name in (queryable, parallel)) or
                self.external_types.get(queryable, (None,))[0] != 'interface' or queryable in self.types or
                self.external_types.get(parallel, (None,))[0] != 'class' or parallel in self.types):
            return False
        candidates = self.framework_count_candidates(node, method, namespaces, grouped_count_reference=reference)
        return bool(candidates and 'System.Linq.Enumerable' in candidates)

    def framework_count_candidates(self, node, method, namespaces, grouped_count_reference=None, string_vector_count=False):
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        queryable = 'System.Linq.IQueryable' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        fn = 'System.Func' + tick + '2<$0,#bool>'
        def signatures(collection, predicate):
            return ((1, '#int', (collection + '<$0>',)), (1, '#int', (collection + '<$0>', predicate)))
        span = 'System.Span' + tick + '1<$0>'
        readonly_span = 'System.ReadOnlySpan' + tick + '1<$0>'
        expected = {
            'System.Linq.Enumerable': signatures(enumerable, fn),
            'System.Linq.Queryable': signatures(queryable, 'System.Linq.Expressions.Expression' + tick + '1<' + fn + '>'),
            'System.Linq.ParallelEnumerable': signatures(parallel, fn),
            'System.MemoryExtensions': tuple((1, '#int', (source, value)) for source in (span, readonly_span)
                                             for value in ('$0', readonly_span)),
        }
        return self.framework_extension_candidates('Count', node, method, namespaces, expected,
                                                   metadata_slot=34, grouped_count_reference=grouped_count_reference,
                                                   string_vector_count=string_vector_count)

    def framework_grouped_anonymous_values(self, node, method, owner, raw, codec, aliases, namespaces):
        """Infer only direct Key/Count projections of a fully proven group."""
        from csharp_anonymous_binding import anonymous_properties_syntax
        selector = node.parent
        shape = self.grouped_linq_lambda(selector)
        argument = selector.parent if selector else None
        args = argument.parent if argument and argument.type == 'argument' else None
        call = args.parent if args and args.type == 'argument_list' else None
        selected = self.grouped_linq_call(call, 'Select', 1, raw, codec)
        if not shape or shape[1] != node or not selected or selected[1] != (selector,):
            return None
        sequence = self.framework_grouped_data_rows(selected[0], method, owner, raw, codec, aliases, namespaces)
        group = self.framework_select_parameter_reference(
            call, sequence, method, owner, raw, codec, namespaces, require_enumerable_result=True) if sequence else None
        if not group:
            return None
        values = {}
        entries = anonymous_properties_syntax(node, raw, codec)
        if not entries:
            return None
        for _, _, expression, _ in entries:
            if expression.type == 'member_access_expression':
                root, member = expression.child_by_field_name('expression'), expression.child_by_field_name('name')
                if (root and root.type == 'identifier' and member and member.type == 'identifier' and
                        raw[root.start_byte:root.end_byte] == raw[shape[0].start_byte:shape[0].end_byte] and
                        raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') == 'Key'):
                    values[expression.id] = 'string'
            elif expression.type == 'invocation_expression':
                count = self.grouped_linq_call(expression, 'Count', 0, raw, codec)
                if (count and count[0].type == 'identifier' and
                        raw[count[0].start_byte:count[0].end_byte] == raw[shape[0].start_byte:shape[0].end_byte] and
                        self.framework_grouped_count(expression, group, method, owner, raw, codec, namespaces)):
                    values[expression.id] = 'int'
        # Do not make an anonymous sequence from partially inferred values.
        return values if len(values) == len(entries) else None

    def framework_anonymous_order_read(self, node, properties, method, owner, raw, codec, aliases, namespaces):
        """Read a named member in the immediate OrderBy selector of the proven projection."""
        selector = node.parent
        argument = selector.parent if selector and selector.type == 'lambda_expression' else None
        args = argument.parent if argument and argument.type == 'argument' else None
        select_call = args.parent if args and args.type == 'argument_list' else None
        chain = select_call.parent if select_call and select_call.type == 'invocation_expression' else None
        order = chain.parent if chain and chain.type == 'member_access_expression' else None
        call = self.grouped_linq_call(order, 'OrderBy', 1, raw, codec)
        if not call or call[0] != select_call:
            return None
        if not self.framework_grouped_anonymous_values(node, method, owner, raw, codec, aliases, namespaces):
            return None
        shape = self.grouped_linq_lambda(call[1][0])
        if not shape or shape[1].type != 'member_access_expression':
            return None
        root, member = shape[1].child_by_field_name('expression'), shape[1].child_by_field_name('name')
        if (not root or root.type != 'identifier' or not member or member.type != 'identifier' or
                raw[root.start_byte:root.end_byte] != raw[shape[0].start_byte:shape[0].end_byte]):
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if not any(spelling == name and value in ('string', 'int') for spelling, value, _, _ in properties):
            return None
        # Select on exact IEnumerable<IGrouping<...>> yields an
        # IEnumerable of the anonymous shape. Its interface ancestry is
        # independent of the closed element, so no fake nominal type is used.
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        queryable = 'System.Linq.IQueryable' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        row = 'System.Data.EnumerableRowCollection' + tick + '1'
        typed = 'System.Data.TypedTableBase' + tick + '1'
        ancestry = self.framework_receiver_definitions((owner, 'external::' + enumerable + '<#string>'), 'OrderBy')
        if (not ancestry or any(name in ancestry for name in (queryable, parallel, row, typed)) or
                self.external_types.get(queryable, (None,))[0] != 'interface' or queryable in self.types or
                any(self.external_types.get(name, (None,))[0] != 'class' or name in self.types
                    for name in (parallel, row, typed))):
            return None
        fn = 'System.Func' + tick + '2<$0,$1>'
        comparer = 'System.Collections.Generic.IComparer' + tick + '1<$1>'
        def signatures(collection, result, selector=fn):
            return tuple((2, result + '<$0>', (collection + '<$0>', selector) + args)
                         for args in ((), (comparer,)))
        expected = {
            'System.Linq.Enumerable': signatures(enumerable, 'System.Linq.IOrderedEnumerable' + tick + '1'),
            'System.Linq.Queryable': signatures(queryable, 'System.Linq.IOrderedQueryable' + tick + '1',
                'System.Linq.Expressions.Expression' + tick + '1<' + fn + '>'),
            'System.Linq.ParallelEnumerable': signatures(parallel, 'System.Linq.OrderedParallelQuery' + tick + '1'),
            'System.Data.EnumerableRowCollectionExtensions': signatures(row, 'System.Data.OrderedEnumerableRowCollection' + tick + '1'),
            'System.Data.TypedTableBaseExtensions': signatures(typed, 'System.Data.OrderedEnumerableRowCollection' + tick + '1'),
        }
        candidates = self.framework_extension_candidates('OrderBy', order, method, namespaces, expected, metadata_slot=34)
        return (name, member) if candidates and 'System.Linq.Enumerable' in candidates else None

    def bind_external_array_anonymous_selector(self, node, method, owner, raw, codec, aliases, namespaces):
        """Verify ordinary Select input context from a nominal CLR array."""
        from csharp_extension_binding import declared_array_element
        selector = node.parent
        shape = self.grouped_linq_lambda(selector)
        argument = selector.parent if selector else None
        args = argument.parent if argument and argument.type == 'argument' else None
        call = args.parent if args and args.type == 'argument_list' else None
        selected = self.grouped_linq_call(call, 'Select', 1, raw, codec)
        if not shape or shape[1] != node or not selected or selected[1] != (selector,):
            return None
        source = selected[0]
        element = declared_array_element(source, method, owner, raw, codec, self, aliases)
        if (not element or not element.startswith('@external::') or
                not self.exact_pair_slot(owner, element[1:]) or
                self.external_types.get(element[11:], (None,))[0] != 'class' or
                'System.Array' in self.types or
                not self.external_extension_safe((owner, 'external::System.Array'), 'Select')):
            return None
        # CLR arrays convert to IEnumerable<T>; there is no implicit
        # conversion to a different class/struct/queryable sequence.
        reference = owner, 'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<' + element[1:] + '>'
        proven = self.framework_select_parameter_reference(
            call, reference, method, owner, raw, codec, namespaces, require_enumerable_result=True)
        if not proven:
            return None
        name = raw[shape[0].start_byte:shape[0].end_byte].decode(codec).removeprefix('@')
        existing = self.contextual_parameters.get(selector.id)
        if existing is not None and existing != (name, proven):
            return None
        self.contextual_parameters[selector.id] = name, proven
        return proven

    def bind_data_row_anonymous_selector(self, node, method, owner, raw, codec, aliases, namespaces):
        """Attach the verified DataRow context of an anonymous Select body."""
        expression = node.parent
        if (not expression or expression.type != 'lambda_expression' or expression.child_by_field_name('body') != node):
            return None
        argument = expression.parent
        args = argument.parent if argument and argument.type == 'argument' else None
        call = args.parent if args and args.type == 'argument_list' else None
        function = call.child_by_field_name('function') if call and call.type == 'invocation_expression' else None
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        reference = self.framework_data_table_as_enumerable(receiver, method, owner, raw, codec, aliases, namespaces)
        if not reference:
            return None
        element = self.framework_select_parameter_reference(call, reference, method, owner, raw, codec, namespaces)
        parameter = expression.child_by_field_name('parameters')
        if not element or not parameter or parameter.type != 'implicit_parameter':
            return None
        name = raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
        existing = self.contextual_parameters.get(expression.id)
        if existing is not None and existing != (name, element):
            return None
        self.contextual_parameters[expression.id] = name, element
        return element

    def framework_data_row_field_result(self, node, method, owner, raw, codec, aliases, namespaces):
        """Exact DataRow.Field<T>(string) identity overload and explicit return type."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        source = function.child_by_field_name('expression') if member else None
        if not member or member.type != 'generic_name' or not source:
            return None
        identifier = next((c for c in member.named_children if c.type == 'identifier'), None)
        types = next((c for c in member.named_children if c.type == 'type_argument_list'), None)
        slots = [c for c in types.named_children if c.type != 'comment'] if types else []
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        if (not identifier or raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@') != 'Field' or
                len(slots) != 1 or len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name')):
            return None
        arg = [c for c in rows[0].children if c.type != 'comment']
        if (len(arg) != 1 or arg[0].type not in ('string_literal', 'verbatim_string_literal', 'raw_string_literal') or
                raw[arg[0].start_byte:arg[0].end_byte].decode(codec).lower().endswith('u8')):
            return None
        reference = self.external_expression_reference(source, method, owner, raw, codec, aliases)
        if (not reference or reference[1] != 'external::System.Data.DataRow' or
                not self.framework_receiver_definitions(reference, 'Field')):
            return None
        expected = {'System.Data.DataRowExtensions': tuple(
            (1, '$0', ('System.Data.DataRow', column) + version)
            for column in ('#string', '#int', 'System.Data.DataColumn')
            for version in ((), ('System.Data.DataRowVersion',)))}
        candidates = self.framework_extension_candidates('Field', node, method, namespaces, expected)
        if candidates != {'System.Data.DataRowExtensions'}:
            return None
        # Identity string overload outranks any conversion to the other
        # one-argument formal types; all six CLI signatures were proved.
        value = self.value_type(slots[0], raw, codec, owner, method, aliases)
        from csharp_extension_binding import PRIMITIVES
        return value if value in PRIMITIVES or (value and value.startswith('@') and
                         self.exact_closed_nominal_slot(owner, value[1:])) else None

    def linq_ordering_selector(self, call, method, owner, raw, codec, aliases):
        """A positional ordering selector, optionally with a proven CLR StringComparer."""
        arguments = call.child_by_field_name('arguments')
        rows = [c for c in arguments.named_children if c.type != 'comment'] if arguments else []
        if len(rows) not in (1, 2) or any(c.type != 'argument' or c.child_by_field_name('name') for c in rows):
            return None
        values = [c for c in rows[0].children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'lambda_expression':
            return None
        if len(rows) == 2:
            comparer = [c for c in rows[1].children if c.type != 'comment']
            if len(comparer) != 1 or self.static_external_member_value(comparer[0], method, owner, raw, codec, aliases) != '@external::System.StringComparer':
                return None
        return values[0], len(rows) == 2

    def linq_string_ordering_key(self, selector, reference, owner, raw, codec):
        """StringComparer requires a direct, exact string-valued source key."""
        expression, compared = selector
        if not compared:
            return True
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if (not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'member_access_expression'):
            return False
        receiver, member = body.child_by_field_name('expression'), body.child_by_field_name('name')
        if not receiver or not member or receiver.type != 'identifier' or member.type != 'identifier' or raw[receiver.start_byte:receiver.end_byte] != raw[parameter.start_byte:parameter.end_byte]:
            return False
        target = self.resolve(reference)
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        return bool(target and self.scalar_member(target, name, owner, False, reference) == 'string')

    def linq_group_string_key(self, selector, reference, owner, raw, codec):
        """A direct string key or the exact built-in Substring(int[,int]) key chain."""
        if self.linq_string_ordering_key(selector, reference, owner, raw, codec):
            return True
        expression, compared = selector
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if not compared or not parameter or parameter.type != 'implicit_parameter' or not body:
            return False
        target = self.resolve(reference)
        string_info = self.external_types.get('System.String')
        if not target or not string_info or string_info[0] != 'class' or 'System.String' in self.types:
            return False

        def property_string(node):
            if not node or node.type != 'member_access_expression':
                return False
            root, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if (not root or root.type != 'identifier' or not member or member.type != 'identifier' or
                    raw[root.start_byte:root.end_byte] != raw[parameter.start_byte:parameter.end_byte]):
                return False
            name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
            return self.scalar_member(target, name, owner, False, reference) == 'string'

        def call(node, operation):
            if node.type != 'invocation_expression' or operation not in string_info[2]:
                return None
            function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
            if not function or function.type != 'member_access_expression' or not arguments:
                return None
            name, root = function.child_by_field_name('name'), function.child_by_field_name('expression')
            if not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != operation or not property_string(root):
                return None
            result = []
            for arg in arguments.named_children:
                if arg.type == 'comment':
                    continue
                values = [c for c in arg.named_children if c.type != 'comment']
                if arg.type != 'argument' or arg.child_by_field_name('name') or len(values) != 1:
                    return None
                result.append(values[0])
            return result

        from csharp_scalar_binding import numeric_literal_type
        arguments = call(body, 'Substring')
        if arguments is None or len(arguments) not in (1, 2):
            return False
        for arg in arguments:
            if arg.type == 'integer_literal' and numeric_literal_type(arg.type, raw[arg.start_byte:arg.end_byte].decode(codec)) == 'int':
                continue
            index = call(arg, 'IndexOf')
            if not index or len(index) != 1 or index[0].type not in ('character_literal', 'string_literal'):
                return False
            if index[0].type == 'string_literal' and raw[index[0].start_byte:index[0].end_byte].decode(codec).endswith('u8'):
                return False
        return True

    def linq_ordered_interface_safe(self, owner, operation=None):
        """Exact IOrderedEnumerable<T> -> IEnumerable<T> interface and no member hiding."""
        ordered = 'System.Linq.IOrderedEnumerable' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        info = self.external_types.get(ordered)
        if (not info or info[0] != 'interface' or ordered in self.types or 'GetEnumerator' in info[2] or len(info) < 8):
            return False
        generic = info[7][1]
        if (len(generic) != 1 or generic[0][0] != enumerable or tuple(generic[0][1]) != (0,) or
                sum(base is None for base in info[1]) != 1 or
                not all(base is None or base == 'System.Collections.IEnumerable' for base in info[1])):
            return False
        return operation is None or (operation not in info[2] and
                                     self.external_extension_safe((owner, 'external::' + enumerable), operation))

    def hashset_contains_result(self, invocation, method, owner, raw, codec, aliases):
        """Exact closed CLR HashSet<T>.Contains(T) boolean result."""
        if invocation.type != 'invocation_expression' or invocation.has_error:
            return None
        function = invocation.child_by_field_name('function')
        receiver = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        member = function.child_by_field_name('name') if receiver else None
        args = invocation.child_by_field_name('arguments')
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        values = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
        if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'Contains' or
                len(values) != 1 or values[0].type != 'member_access_expression'):
            return None
        nominal = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
        definition = 'System.Collections.Generic.HashSet' + chr(96) + '1'
        parts = generic_parts(nominal) if nominal else None
        info = self.external_types.get(definition)
        if (not parts or parts[0] != '@external::' + definition or len(parts[1]) != 1 or
                not info or definition in self.types or info[0] != 'class' or
                'Contains' not in info[2] or len(info) <= 25 or not info[25] or
                type(info[25].get('Contains')) is not int or info[25]['Contains'] != 0):
            return None
        slot = parts[1][0]
        if (not slot.startswith('external::') or slot[10:] in self.types or
                self.external_types.get(slot[10:], (None,))[0] != 'class'):
            return None
        argument = self.exact_external_getter_chain(values[0], method, owner, raw, codec, aliases)
        return 'bool' if argument and argument[1] == slot else None

    def source_linq_predicate_body(self, body, parameter, reference, method, owner, raw, codec, aliases, depth=0):
        """Retain the element of a framework Where through proved boolean predicate shapes."""
        if not body or depth > 8 or body.has_error:
            return False
        target = self.resolve(reference)
        parameter_spelling = raw[parameter.start_byte:parameter.end_byte]
        def direct_member(node):
            if not node or node.type != 'member_access_expression':
                return None
            root, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if not root or root.type != 'identifier' or not member or member.type != 'identifier' or raw[root.start_byte:root.end_byte] != parameter_spelling:
                return None
            return self.scalar_member(target, raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@'),
                                      owner, False, reference)
        if body.type == 'member_access_expression':
            return direct_member(body) == 'bool'
        if body.type == 'parenthesized_expression':
            children = [c for c in body.named_children if c.type != 'comment']
            return len(children) == 1 and self.source_linq_predicate_body(children[0], parameter, reference, method,
                                                                          owner, raw, codec, aliases, depth + 1)
        if body.type == 'binary_expression':
            op = body.child_by_field_name('operator')
            if op and op.type in ('==', '!=', '<', '>', '<=', '>='):
                return True  # Existing ordinary comparison predicate proof.
            if op and op.type in ('&&', '||'):
                return all(self.source_linq_predicate_body(body.child_by_field_name(side), parameter, reference,
                                                          method, owner, raw, codec, aliases, depth + 1)
                           for side in ('left', 'right'))
            return False
        if body.type == 'prefix_unary_expression' and body.children[0].type == '!':
            children = [c for c in body.named_children if c.type != 'comment']
            return len(children) == 1 and self.source_linq_predicate_body(children[0], parameter, reference, method,
                                                                          owner, raw, codec, aliases, depth + 1)
        if body.type in ('is_pattern_expression', 'boolean_literal'):
            return True
        if body.type != 'invocation_expression':
            return False
        function, arguments = body.child_by_field_name('function'), body.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments:
            return False
        receiver, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        rows = [c for c in arguments.named_children if c.type != 'comment']
        if (not receiver or not name or name.type != 'identifier' or len(rows) != 1 or rows[0].type != 'argument' or
                rows[0].child_by_field_name('name')):
            return False
        values = [c for c in rows[0].children if c.type != 'comment']
        if len(values) != 1:
            return False
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        value = values[0]
        if spelling in ('StartsWith', 'EndsWith', 'Contains') and direct_member(receiver) == 'string':
            if value.type not in ('string_literal', 'verbatim_string_literal', 'raw_string_literal') or raw[value.start_byte:value.end_byte].decode(codec).lower().endswith('u8'):
                return False
            return self.external_scalar_method_result((owner, 'external::System.String'), spelling, ['string']) == 'bool'
        # Dictionary.ContainsKey's existing closed receiver/element identity
        # and exact decoded VAR key signature, not a method-name guess.
        if spelling == 'ContainsKey':
            nominal = self.linq_source_member_value(receiver, method, owner, raw, codec, aliases)
            if not nominal:
                definitions = frozenset('System.Collections.Generic.' + name + chr(96) + '2'
                                        for name in ('Dictionary', 'IDictionary'))
                result = self.declared_nominal_collection_reference(receiver, method, owner, raw, codec, aliases,
                                                                    definitions, allow_nominal=True)
                nominal = '@' + result[1] if result else None
            parts = generic_parts(nominal) if nominal else None
            if not parts or len(parts[1]) != 2 or parts[0] not in (
                    '@external::System.Collections.Generic.Dictionary' + chr(96) + '2',
                    '@external::System.Collections.Generic.IDictionary' + chr(96) + '2'):
                return False
            info = self.external_types.get(parts[0][11:])
            key = direct_member(value)
            if not key or parts[1][0] != '#' + key:
                return False
            return bool(info and len(info) > 25 and info[25] and info[25].get('ContainsKey') == 0)
        return False

    def lookup_foreach_element(self, node, method, owner, raw, codec, aliases):
        """A captured exact ToLookup local indexed by its proved key yields IEnumerable<TElement>."""
        if node.type != 'element_access_expression' or node.has_error:
            return None
        lookup, subscript = node.child_by_field_name('expression'), node.child_by_field_name('subscript')
        if not lookup or lookup.type != 'identifier' or not subscript:
            return None
        from csharp_extension_binding import captured_index_type
        arguments = [c for c in subscript.named_children if c.type != 'comment']
        if len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name'):
            return None
        values = [c for c in arguments[0].children if c.type != 'comment']
        if len(values) != 1:
            return None
        key_type = captured_index_type(values[0], method, owner, raw, codec, self, aliases)
        if key_type not in ('int', 'string'):
            return None
        spelling = raw[lookup.start_byte:lookup.end_byte].decode(codec).removeprefix('@')
        current, entry, declaring_method = node.parent, None, None
        while current:
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    declaring_method = current.parent
                    while declaring_method and declaring_method.type not in (
                            'method_declaration', 'constructor_declaration', 'property_declaration', 'local_function_statement'):
                        declaring_method = declaring_method.parent
                    break
            elif current.type == 'local_function_statement':
                # A captured value is rooted in the enclosing method only
                # when no local-function declaration can hide its name.
                names = local_names(current, raw, codec)
                if names is None or spelling in names:
                    return None
            elif current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if not variable or variable.type != 'identifier' or raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == spelling:
                    return None
            elif current.type in SCOPED_EXPRESSIONS:
                return None
            elif current.type in ('method_declaration', 'constructor_declaration', 'property_declaration'):
                return None
            current = current.parent
        if not entry or not declaring_method or declaring_method.type == 'local_function_statement':
            return None
        statement, declaration, variables, variable = entry
        kind = declaration.child_by_field_name('type')
        if (statement.end_byte > node.start_byte or not kind or kind.type != 'implicit_type' or len(variables) != 1 or
                self.global_var_alias or 'var' in self.simple_type_names or
                any('var' in scope for scope in aliases.values()) or
                any(c.type not in ('variable_declaration', ';') for c in statement.children)):
            return None
        variable_name = variable.child_by_field_name('name')
        initializer = next((c for c in variable.named_children if c != variable_name and c.type != 'comment'), None)
        if not initializer or initializer.type != 'invocation_expression' or initializer.has_error:
            return None
        function = initializer.child_by_field_name('function')
        if not function or function.type != 'member_access_expression':
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ToLookup' or
                not source or not self.linq_operation_available(initializer, 'ToLookup')):
            return None
        selector = self.linq_ordering_selector(initializer, declaring_method, owner, raw, codec, aliases)
        if not selector:
            return None
        expression, compared = selector
        if compared and key_type != 'string':
            return None
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'member_access_expression':
            return None
        root, member = body.child_by_field_name('expression'), body.child_by_field_name('name')
        if (not root or root.type != 'identifier' or raw[root.start_byte:root.end_byte] != raw[parameter.start_byte:parameter.end_byte] or
                not member or member.type != 'identifier'):
            return None
        lookup_type = 'System.Linq.ILookup' + chr(96) + '2'
        info = self.external_types.get(lookup_type)
        if (not info or info[0] != 'interface' or lookup_type in self.types or len(info) <= 25 or not info[25] or
                tuple(info[25].get('get_Item', ())) != (0, 1)):
            return None
        # ILookup's exact CLI indexer returns IEnumerable<TElement>. Prove
        # its enumeration interface and Current rather than guess from key.
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        iterator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        sequence, current_info = self.external_types.get(enumerable), self.external_types.get(iterator)
        evidence = sequence[13] if sequence and len(sequence) > 13 else None
        if (not sequence or sequence[0] != 'interface' or not evidence or
                evidence[0] != iterator or tuple(evidence[1]) != (0,) or enumerable in self.types or
                not current_info or current_info[0] != 'interface' or iterator in self.types or
                len(current_info) < 9 or current_info[8].get('Current') != 0):
            return None
        if not self.external_extension_safe((owner, 'external::' + enumerable), 'ToLookup'):
            return None
        reference = (self.linq_foreach_source_element(source, declaring_method, owner, raw, codec, aliases)
                     if source.type == 'invocation_expression' else None)
        if not reference:
            collection = self.declared_linq_collection(source, declaring_method, owner, raw, codec, aliases, 'ToLookup')
            sequence_reference = self.receiver_reference(collection, owner) if collection else None
            reference = (sequence_reference[0], sequence_reference[1][:-2]) if sequence_reference and sequence_reference[1].endswith('[]') else None
        target = self.resolve(reference)
        if not target or self.scalar_member(target, raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@'),
                                            owner, False, reference) != key_type:
            return None
        return reference

    def source_implicit_zero_extension_absent(self, name, namespaces):
        """No visible source extension can be applicable with implicit slots and no args."""
        from csharp_assembly_types import valid_extension_namespace
        extensions = self.extension_bindings
        if (not self.source_extension_inventory_complete or not extensions or not namespaces or
                not extensions.global_scope_complete or extensions.static_import):
            return False
        rows = extensions.methods.get(name, ())
        if name in self.source_extension_names and not rows:
            return False
        # Source ordinary instance methods named ToList are irrelevant for
        # an exact CLR interface receiver. Only extension declarations can
        # participate here, and every visible one must be ruled out.
        return all(valid_extension_namespace(row[0]) and (
            row[0] not in namespaces or row[1] in extensions.implicit_zero_inapplicable) for row in rows)

    def framework_tolist_candidates_available(self, node, owner, raw, codec):
        """Prove exact scope/overload set; caller must prove a static interface receiver."""
        from csharp_assembly_types import valid_extension_namespace
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if (node.type != 'invocation_expression' or node.has_error or not function or
                function.type != 'member_access_expression' or not args or
                any(c.type != 'comment' for c in args.named_children)):
            return False
        name = function.child_by_field_name('name')
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ToList' or
                not self.linq_framework_import_available(node, 'ToList')):
            return False
        namespaces = self.grouped_linq_namespaces(node, owner, raw, codec)
        if not self.source_implicit_zero_extension_absent('ToList', namespaces):
            return False
        obj = self.external_types.get('System.Object')
        if (not obj or len(obj) <= 29 or not isinstance(obj[22], (tuple, list, set, frozenset)) or
                not isinstance(obj[26], dict) or set(obj[26]) != set(obj[22]) or not isinstance(obj[29], dict)):
            return False
        origins, shapes = obj[26].get('ToList'), obj[29].get('ToList')
        if (not isinstance(origins, (tuple, list)) or not isinstance(shapes, (tuple, list)) or
                not shapes or any(not valid_extension_namespace(origin) for origin in origins) or
                any(not isinstance(shape, str) for shape in shapes) or 'System.Linq' not in namespaces):
            return False
        standard = {'System.Linq.Enumerable', 'System.Linq.ParallelEnumerable'}
        if all('|' not in shape for shape in shapes):
            # Legacy derived fixtures stored just the exact standard owner;
            # these carry no scope proof for any nonstandard candidate.
            if set(origins) != {'System.Linq'}:
                return False
            visible = list(shapes)
        else:
            if any(shape.count('|') != 2 for shape in shapes):
                return False
            rows = [shape.split('|') for shape in shapes]
            if (any(not valid_extension_namespace(namespace) or not declaring or tag not in ('standard', '?')
                    for namespace, declaring, tag in rows) or set(namespace for namespace, _, _ in rows) != set(origins)):
                return False
            # The proof tag is valid only for the two exact CLR signatures.
            if any(tag == 'standard' and (namespace != 'System.Linq' or declaring not in standard)
                   for namespace, declaring, tag in rows):
                return False
            scoped = [(declaring, tag) for namespace, declaring, tag in rows if namespace in namespaces]
            if any(tag != 'standard' for _, tag in scoped):
                return False
            visible = [declaring for declaring, _ in scoped]
        if (len(visible) != len(set(visible)) or set(visible) not in (
                {'System.Linq.Enumerable'}, standard)):
            return False
        parallel = 'System.Linq.ParallelQuery' + chr(96) + '1'
        if ('System.Linq.ParallelEnumerable' in visible and
                (self.external_types.get(parallel, (None,))[0] != 'class' or parallel in self.types or
                 'System.Linq.ParallelEnumerable' in self.types)):
            return False
        # ParallelQuery<T> is a class, which the exact interface receiver
        # cannot implicitly convert to or supply a user-defined conversion.
        return True

    def framework_tolist_element_reference(self, node, reference, method, owner, raw, codec):
        """Exact argument-free inferred CLR ToList on a closed framework interface."""
        # The static receiver must be an exact collection interface, not
        # the legacy List/array encoding or a user-defined receiver.
        element = self.external_interface_sequence_element(reference, 'ToList', allow_ordered=True)
        if not element or not self.framework_tolist_candidates_available(node, owner, raw, codec):
            return None
        list_type = '@external::System.Collections.Generic.List' + chr(96) + '1<' + element + '>'
        return (owner, element) if self.nominal_sequence_element(list_type) == element else None

    def linq_scalar_interface_list_element(self, node, method, owner, raw, codec, aliases):
        """A closed framework interface's zero-argument LINQ ToList foreach."""
        from csharp_method_candidates import SCALAR_TYPES
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if (node.type != 'invocation_expression' or node.has_error or not function or
                function.type != 'member_access_expression' or not args or
                any(c.type != 'comment' for c in args.named_children)):
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ToList' or not source:
            return None
        reference = self.external_expression_reference(source, method, owner, raw, codec, aliases)
        element = self.framework_tolist_element_reference(node, reference, method, owner, raw, codec)
        return element if element and element[1].startswith('#') and element[1][1:] in SCALAR_TYPES else None

    def linq_cast_sequence_reference(self, node, method, owner, raw, codec, aliases, namespaces):
        """Explicit framework Cast<TResult> on a fully known non-query sequence."""
        if not node or node.type != 'invocation_expression' or node.has_error or not namespaces or 'System.Linq' not in namespaces:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or any(
                c.type != 'comment' for c in args.named_children):
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if not name or name.type != 'generic_name' or not source:
            return None
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        types = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        slots = [c for c in types.named_children if c.type != 'comment'] if types else []
        if (not identifier or raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@') != 'Cast' or
                len(slots) != 1 or not self.linq_operation_available(node, 'Cast') or
                not self.source_extension_inventory_complete):
            return None
        value = self.value_type(slots[0], raw, codec, owner, method, aliases)
        if not value or not value.startswith('@') or not self.exact_pair_slot(owner, value[1:]):
            return None
        reference = self.external_expression_reference(source, method, owner, raw, codec, aliases)
        if not reference:
            root = self.receiver(source, method, owner, raw, codec, aliases)
            reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        return self.verified_framework_cast_source(reference, value, owner)

    def verified_framework_cast_source(self, reference, value, owner):
        """Exact Cast candidate signatures and complete receiver ancestry."""
        # Exact global CLI candidate owners, not a namespace name heuristic.
        # Queryable/ParallelEnumerable are allowed only with their verified
        # original receiver types, which are excluded by the full ancestry.
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        candidates = {
            'System.Linq.Enumerable': ('System.Collections.IEnumerable', enumerable),
            'System.Linq.Queryable': ('System.Linq.IQueryable', 'System.Linq.IQueryable' + chr(96) + '1'),
            'System.Linq.ParallelEnumerable': ('System.Linq.ParallelQuery', 'System.Linq.ParallelQuery' + chr(96) + '1'),
            'System.Data.EnumerableRowCollectionExtensions': ('System.Data.EnumerableRowCollection', 'System.Data.EnumerableRowCollection' + chr(96) + '1'),
        }
        inventory = self.external_types.get('System.Object', ())
        if (len(inventory) <= 22 or not isinstance(inventory[22], (tuple,list,set,frozenset)) or
                'Cast' not in inventory[22]):
            return None
        names = inventory[29].get('Cast') if len(inventory) > 29 and isinstance(inventory[29], dict) else None
        if (not isinstance(names, (tuple,list)) or 'System.Linq.Enumerable' not in names or
                not all(isinstance(name,str) and name in candidates for name in names) or
                len(names) != len(set(names))):
            return None
        for candidate in names:
            info = self.external_types.get(candidate)
            if (not info or info[0] != 'class' or candidate in self.types or len(info) <= 30 or
                    not isinstance(info[30], dict) or tuple(info[30].get('Cast', ())) != candidates[candidate]):
                return None
        if not reference or not reference[1].startswith('external::') or not self.exact_closed_nominal_slot(owner, reference[1]):
            return None
        definition = generic_parts(reference[1])
        start = (definition[0] if definition else reference[1])[10:]
        pending, seen = [start], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            if (len(seen) >= 64 or current in ('System.Linq.IQueryable','System.Linq.IQueryable' + chr(96) + '1',
                                                'System.Linq.ParallelQuery','System.Linq.ParallelQuery' + chr(96) + '1',
                                                'System.Data.EnumerableRowCollection','System.Data.EnumerableRowCollection' + chr(96) + '1')):
                return None
            seen.add(current)
            info = self.external_types.get(current)
            if not info or current in self.types or info[0] not in ('class','interface') or 'Cast' in info[2]:
                return None
            generic_base, generic_interfaces = info[7] if len(info) >= 8 else (None, ())
            generic = ([generic_base] if generic_base else []) + list(generic_interfaces)
            closed = info[38].get('ConcreteInterfaces', ()) if len(info) > 38 and isinstance(info[38], dict) else ()
            if (not isinstance(closed, (tuple,list)) or
                    sum(base is None for base in info[1]) != len(generic) + len(closed)):
                return None
            closed_definitions = []
            for signature in closed:
                if (not isinstance(signature,str) or not signature.startswith('external::') or
                        not self.exact_closed_nominal_slot(owner, signature)):
                    return None
                parts = generic_parts(signature)
                if (not parts or self.external_types.get(parts[0][10:], (None,))[0] != 'interface'):
                    return None
                closed_definitions.append(parts[0][10:])
            pending.extend(base for base in info[1] if base is not None)
            pending.extend(parent[0] for parent in generic)
            pending.extend(closed_definitions)
        if 'System.Collections.IEnumerable' not in seen or not self.external_extension_safe(
                (owner, 'external::' + enumerable), 'Cast'):
            return None
        return owner, 'external::' + enumerable + '<' + value[1:] + '>'

    def typed_datarow_query_reference(self, node, method, owner, raw, codec, aliases, namespaces):
        """Exact typed DataRow from/where/identity-select local result."""
        from csharp_extension_binding import indexer_key_expression
        if (not node or node.type != 'identifier' or method.type != 'method_declaration' or
                node.has_error or not namespaces or 'System.Linq' not in namespaces or
                not self.source_extension_inventory_complete or
                any(name in self.source_extension_names for name in ('Cast','Where','Select'))):
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        current = node.parent
        query = None
        while current and current != method:
            if current.type in SCOPED_EXPRESSIONS or current.type in ('switch_section','labeled_statement'):
                return None
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, variable = entry
                    kind = declaration.child_by_field_name('type')
                    if (not kind or kind.type != 'implicit_type' or len(variables) != 1 or
                            statement.end_byte > node.start_byte or self.global_var_alias or 'var' in self.simple_type_names or
                            any('var' in scope for scope in aliases.values()) or
                            any(c.type not in ('variable_declaration',';') for c in statement.children)):
                        return None
                    ranges = local_scope_ranges(method,raw,codec)
                    if ranges is None or sum(begin <= node.start_byte < end for begin, end in (ranges.get(spelling) or ())) != 1:
                        return None
                    query = next((c for c in variable.named_children if c.type == 'query_expression'),None)
                    break
            current = current.parent
        if not query or query.has_error:
            return None
        clauses = [c for c in query.named_children if c.type != 'comment']
        if [c.type for c in clauses] != ['from_clause','where_clause','select_clause']:
            return None
        source_clause, where, select = clauses
        kind, variable = source_clause.child_by_field_name('type'), source_clause.child_by_field_name('name')
        parts = [c for c in source_clause.named_children if c.type != 'comment']
        if (not kind or not variable or variable.type != 'identifier' or len(parts) != 3 or
                self.value_type(kind,raw,codec,owner,method,aliases) != '@external::System.Data.DataRow'):
            return None
        selected = [c for c in select.named_children if c.type != 'comment']
        if len(selected) != 1 or selected[0].type != 'identifier' or raw[selected[0].start_byte:selected[0].end_byte] != raw[variable.start_byte:variable.end_byte]:
            return None
        source = self.external_expression_reference(parts[-1], method, owner, raw, codec, aliases)
        if not source or source[1] != 'external::System.Data.DataRowCollection':
            return None
        if not self.linq_framework_import_available(query,'Cast'):
            return None
        cast = self.verified_framework_cast_source(source,'@external::System.Data.DataRow',owner)
        if not cast:
            return None
        # Verify the particular primitive comparison predicate. Its exact
        # object indexer result chooses the one-argument Convert overload.
        bodies = [c for c in where.named_children if c.type != 'comment']
        predicate = bodies[0] if len(bodies)==1 else None
        operator = predicate.child_by_field_name('operator') if predicate and predicate.type == 'binary_expression' else None
        lhs, rhs = (predicate.child_by_field_name('left'),predicate.child_by_field_name('right')) if operator else (None,None)
        if (not operator or operator.type not in ('>','<','>=','<=','==','!=') or not lhs or
                lhs.type != 'invocation_expression' or not rhs or rhs.type != 'integer_literal' or
                self.value_type(kind,raw,codec,owner,method,aliases) != '@external::System.Data.DataRow'):
            return None
        from csharp_scalar_binding import numeric_literal_type
        if numeric_literal_type(rhs.type,raw[rhs.start_byte:rhs.end_byte].decode(codec)) != 'int':
            return None
        function,args = lhs.child_by_field_name('function'),lhs.child_by_field_name('arguments')
        qualifier,called = (function.child_by_field_name('expression'),function.child_by_field_name('name')) if function and function.type == 'member_access_expression' else (None,None)
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        if (not qualifier or qualifier.type != 'identifier' or not called or called.type != 'identifier' or
                raw[called.start_byte:called.end_byte].decode(codec).removeprefix('@') != 'ToInt32' or
                len(rows)!=1 or rows[0].type!='argument' or rows[0].child_by_field_name('name')):
            return None
        values = [c for c in rows[0].children if c.type != 'comment']
        shape = indexer_key_expression(values[0]) if len(values)==1 and values[0].type=='element_access_expression' else None
        if (not shape or shape[0].type!='identifier' or raw[shape[0].start_byte:shape[0].end_byte]!=raw[variable.start_byte:variable.end_byte]
                or shape[1].type not in ('string_literal','verbatim_string_literal') or
                raw[shape[1].start_byte:shape[1].end_byte].decode(codec).endswith('u8') or
                self.external_indexer((owner,'external::System.Data.DataRow'),'string')!='object'):
            return None
        label = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        scopes = local_scope_ranges(method,raw,codec,excluded_query=query)
        if (scopes is None or label in scopes or label == raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') or
                not self.unshadowed_qualifier(owner,label,require_type_name=False) or
                self.value_type(qualifier,raw,codec,owner,method,aliases)!='@external::System.Convert'):
            return None
        convert = self.external_types.get('System.Convert',())
        group = convert[37].get('ToInt32') if len(convert)>37 and isinstance(convert[37],dict) else None
        expected_convert = {(kind,) for kind in ('#object', '#bool', '#char', '#sbyte', '#byte',
                            '#short', '#ushort', '#int', '#uint', '#long', '#ulong', '#float', '#double',
                            'System.Decimal', '#string', 'System.DateTime')} | {
                                ('#object', 'System.IFormatProvider'), ('#string', 'System.IFormatProvider'),
                                ('#string', '#int')}
        if (not convert or convert[0] != 'class' or convert[1][:1] != ('System.Object',) or
                'System.Convert' in self.types or not group or len(group) != len(expected_convert) or
                any(row[0] != 0 or row[1] != '#int' for row in group) or
                {tuple(row[2]) for row in group} != expected_convert):
            return None
        if not self.framework_receiver_definitions(cast,'Where'):
            return None
        tick=chr(96)
        enumerable='System.Collections.Generic.IEnumerable'+tick+'1'
        row_collection='System.Data.EnumerableRowCollection'+tick+'1'
        typed='System.Data.TypedTableBase'+tick+'1'
        parallel='System.Linq.ParallelQuery'+tick+'1'
        queryable='System.Linq.IQueryable'+tick+'1'
        immutable='System.Collections.Immutable.ImmutableArray'+tick+'1'
        fn2='System.Func'+tick+'2<$0,#bool>'
        fn3='System.Func'+tick+'3<$0,#int,#bool>'
        expr='System.Linq.Expressions.Expression'+tick+'1'
        def sig(source_type,result,fn):
            return 1,result+'<$0>',(source_type+'<$0>',fn)
        expected={
            'System.Data.EnumerableRowCollectionExtensions':(sig(row_collection,row_collection,fn2),),
            'System.Data.TypedTableBaseExtensions':(sig(typed,row_collection,fn2),),
            'System.Linq.Enumerable':(sig(enumerable,enumerable,fn2),sig(enumerable,enumerable,fn3)),
            'System.Linq.ParallelEnumerable':(sig(parallel,parallel,fn2),sig(parallel,parallel,fn3)),
            'System.Linq.Queryable':(sig(queryable,queryable,expr+'<'+fn2+'>'),sig(queryable,queryable,expr+'<'+fn3+'>')),
            'System.Linq.ImmutableArrayExtensions':(sig(immutable,enumerable,fn2),),
        }
        candidates = self.framework_extension_candidates('Where', query, method, namespaces, expected)
        if not candidates or 'System.Linq.Enumerable' not in candidates:
            return None
        alternative = {'System.Data.EnumerableRowCollectionExtensions': (row_collection, 'class'),
                       'System.Data.TypedTableBaseExtensions': (typed, 'class'),
                       'System.Linq.ParallelEnumerable': (parallel, 'class'),
                       'System.Linq.Queryable': (queryable, 'interface'),
                       'System.Linq.ImmutableArrayExtensions': (immutable, 'struct')}
        ancestry = self.framework_receiver_definitions(cast, 'Where')
        if any(definition in ancestry or definition in self.types or self.external_types.get(definition, (None,))[0] != kind
               for declaring, (definition, kind) in alternative.items() if declaring in candidates):
            return None
        # C# translates a terminal identity select following where without
        # another Select call. The exact Where result preserves the element.
        return cast

    def oftype_source_list_reference(self, source, method, owner, raw, codec, aliases):
        """Own readable List<T> when T is an exact open class slot or closed element."""
        if not source:
            return None
        if source.type == 'identifier':
            name = source
            shadows = local_names(method, raw, codec)
            if shadows is None or not self.implicit_member(source, method, owner, raw, codec, shadows):
                return None
        elif source.type == 'member_access_expression':
            expression, name = source.child_by_field_name('expression'), source.child_by_field_name('name')
            if not expression or expression.type != 'this' or not name or name.type != 'identifier':
                return None
        else:
            return None
        if static_scope(method, raw, codec):
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        row = self.scalar_members.get((owner, spelling))
        if not row or row[1] or not row[2]:
            return None
        value = row[0]
        parts = generic_parts(value)
        list_name = '@external::System.Collections.Generic.List' + chr(96) + '1'
        if not parts or parts[0] != list_name or len(parts[1]) != 1:
            return None
        element = parts[1][0]
        # An open member slot is declared by this exact generic class;
        # it does not become a nominal element inferred from a method name.
        if (element.startswith('!') and element[1:] in self.type_parameters.get(owner, ()) or
                self.exact_closed_nominal_slot(owner, element)):
            return owner, value[1:]
        return None

    def linq_oftype_sequence_reference(self, node, method, owner, raw, codec, aliases):
        """Exact OfType<TSource> on a proved non-query CLR IEnumerable receiver."""
        from csharp_assembly_types import valid_extension_namespace
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or any(
                c.type != 'comment' for c in args.named_children):
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if not name or name.type != 'generic_name' or not source:
            return None
        identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
        types = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
        slots = [c for c in types.named_children if c.type != 'comment'] if types else []
        if (not identifier or raw[identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@') != 'OfType' or
                len(slots) != 1 or not self.linq_framework_import_available(node, 'OfType')):
            return None
        value = self.value_type(slots[0], raw, codec, owner, method, aliases)
        if (not value or not value.startswith('@global::') or not self.exact_pair_slot(owner, value[1:]) or
                self.kinds.get(self.resolve((owner, value[1:]))) not in ('class', 'record')):
            return None
        namespaces = self.grouped_linq_namespaces(node, owner, raw, codec)
        extensions = self.extension_bindings
        if not namespaces or not extensions or 'System.Linq' not in namespaces:
            return None
        rows = extensions.methods.get('OfType', ())
        if ('OfType' in self.source_extension_names and not rows or
                any(not valid_extension_namespace(row[0]) or row[0] in namespaces for row in rows)):
            return None
        obj = self.external_types.get('System.Object')
        if (not obj or len(obj) <= 29 or not isinstance(obj[22], (tuple, list, set, frozenset)) or
                not isinstance(obj[26], dict) or set(obj[26]) != set(obj[22]) or not isinstance(obj[29], dict)):
            return None
        origins, inventory = obj[26].get('OfType'), obj[29].get('OfType')
        if (not isinstance(origins, (tuple, list)) or not isinstance(inventory, (tuple, list)) or
                any(not valid_extension_namespace(origin) for origin in origins) or
                any(not isinstance(row, str) or row.count('|') != 1 for row in inventory)):
            return None
        candidates = [row.split('|') for row in inventory]
        if set(namespace for namespace, _ in candidates) != set(origins):
            return None
        visible = [declaring for namespace, declaring in candidates if namespace in namespaces]
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        expected = {
            'System.Linq.Enumerable': ('System.Collections.IEnumerable', enumerable),
            'System.Linq.Queryable': ('System.Linq.IQueryable', 'System.Linq.IQueryable' + chr(96) + '1'),
            'System.Linq.ParallelEnumerable': ('System.Linq.ParallelQuery', 'System.Linq.ParallelQuery' + chr(96) + '1'),
        }
        if ('System.Linq.Enumerable' not in visible or len(visible) != len(set(visible)) or
                any(candidate not in expected for candidate in visible)):
            return None
        for candidate in visible:
            info = self.external_types.get(candidate)
            if (not info or info[0] != 'class' or candidate in self.types or len(info) <= 30 or
                    not isinstance(info[30], dict) or tuple(info[30].get('OfType', ())) != expected[candidate]):
                return None
        reference = self.oftype_source_list_reference(source, method, owner, raw, codec, aliases)
        if not reference:
            reference = self.external_expression_reference(source, method, owner, raw, codec, aliases)
            if not reference:
                root = self.receiver(source, method, owner, raw, codec, aliases)
                reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
            if not reference or not self.exact_closed_nominal_slot(owner, reference[1]):
                return None
        if not reference[1].startswith('external::'):
            return None
        parts = generic_parts(reference[1])
        definition = (parts[0] if parts else reference[1])[10:]
        ancestry = self.grouped_linq_ancestry(definition)
        if (not ancestry or 'System.Collections.IEnumerable' not in ancestry or any(
                self.external_types[current][0] not in ('class', 'interface') or 'OfType' in self.external_types[current][2] or
                current in ('System.Linq.IQueryable', 'System.Linq.IQueryable' + chr(96) + '1',
                            'System.Linq.ParallelQuery', 'System.Linq.ParallelQuery' + chr(96) + '1') for current in ancestry)):
            return None
        if 'System.Linq.Queryable' in visible and (self.external_types.get('System.Linq.IQueryable', (None,))[0] != 'interface' or
                                                        'System.Linq.IQueryable' in self.types):
            return None
        if 'System.Linq.ParallelEnumerable' in visible:
            parallel = 'System.Linq.ParallelQuery'
            if self.external_types.get(parallel, (None,))[0] != 'class' or parallel in self.types:
                return None
            if self.external_types[definition][0] != 'interface':
                other = self.grouped_linq_ancestry(parallel)
                if (not other or definition in other or any(self.external_types[current][0] == 'class' and (
                        len(self.external_types[current]) <= 14 or self.external_types[current][14] is not False)
                        for current in ancestry | other)):
                    return None
        if not self.external_extension_safe((owner, 'external::' + enumerable), 'OfType'):
            return None
        return owner, 'external::' + enumerable + '<' + value[1:] + '>'

    def linq_oftype_list_reference(self, node, method, owner, raw, codec, aliases):
        """Preserve exact nominal List<T> through scoped ToList after explicit OfType<T>."""
        if not node or node.type != 'invocation_expression':
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args or any(
                c.type != 'comment' for c in args.named_children):
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ToList' or not source:
            return None
        sequence = self.linq_oftype_sequence_reference(source, method, owner, raw, codec, aliases)
        element = self.framework_tolist_element_reference(node, sequence, method, owner, raw, codec) if sequence else None
        return (owner, 'external::System.Collections.Generic.List' + chr(96) + '1<' + element[1] + '>') if element else None

    def linq_foreach_source_element(self, node, method, owner, raw, codec, aliases, required_interface=None):
        """Infer a foreach element from a verified source Where/OrderBy pipeline."""
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        ordered = 'System.Linq.IOrderedEnumerable' + chr(96) + '1'
        enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
        sequence_info, iterator_info = (self.external_types.get(n) for n in (enumerable, enumerator))
        evidence = sequence_info[13] if sequence_info and len(sequence_info) > 13 else None
        if (not sequence_info or sequence_info[0] != 'interface' or not evidence or
                'GetEnumerator' not in sequence_info[2] or evidence[0] != enumerator or tuple(evidence[1]) != (0,) or
                not iterator_info or iterator_info[0] != 'interface' or len(iterator_info) < 9 or
                iterator_info[8].get('Current') != 0 or enumerable in self.types or enumerator in self.types):
            return None

        def prove(call, depth=0):
            if depth > 12 or call.type != 'invocation_expression':
                return None
            function, args = call.child_by_field_name('function'), call.child_by_field_name('arguments')
            if not function or function.type != 'member_access_expression' or not args:
                return None
            name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
            if not name or name.type != 'identifier' or not source:
                return None
            operation = raw[name.start_byte:name.end_byte].decode(codec)
            if operation not in LINQ_ORDERING | LINQ_SECONDARY_ORDERING | {'Where'} or not self.linq_operation_available(call, operation):
                return None
            selector = self.linq_ordering_selector(call, method, owner, raw, codec, aliases)
            if not selector or operation == 'Where' and selector[1]:
                return None
            parameter, body = selector[0].child_by_field_name('parameters'), selector[0].child_by_field_name('body')
            if not parameter or parameter.type != 'implicit_parameter' or not body:
                return None
            previous = prove(source, depth + 1) if source.type == 'invocation_expression' else None
            if previous:
                reference, interface = previous
                if (operation in LINQ_SECONDARY_ORDERING and interface != ordered or
                        not (self.linq_ordered_interface_safe(owner, operation) if interface == ordered else
                             self.external_extension_safe((owner, 'external::' + interface), operation))):
                    return None
            else:
                if operation in LINQ_SECONDARY_ORDERING:
                    return None
                root = self.declared_linq_collection(source, method, owner, raw, codec, aliases, operation, depth + 1)
                sequence = self.receiver_reference(root, owner) if root else None
                reference = (sequence[0], sequence[1][:-2]) if sequence and sequence[1].endswith('[]') else None
            target = self.resolve(reference)
            if not target:
                return None
            if operation == 'Where':
                if not self.source_linq_predicate_body(body, parameter, reference, method, owner, raw, codec, aliases):
                    return None
                return reference, enumerable
            return (reference, ordered) if self.linq_ordered_interface_safe(owner) and self.linq_string_ordering_key(selector, reference, owner, raw, codec) else None

        result = prove(node)
        return result[0] if result and (required_interface is None or result[1] == required_interface) else None

    def materialized_where_list_reference(self, node, method, owner, raw, codec, aliases):
        """Preserve the real List<T> identity of a verified LINQ Where().ToList()."""
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if node.type != 'invocation_expression' or not function or function.type != 'member_access_expression' or not args:
            return None
        name, filtered = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ToList' or
                any(c.type != 'comment' for c in args.named_children) or not filtered or
                filtered.type != 'invocation_expression' or not self.linq_framework_import_available(node, 'ToList')):
            return None
        previous = filtered.child_by_field_name('function')
        where = previous.child_by_field_name('name') if previous and previous.type == 'member_access_expression' else None
        if not where or where.type != 'identifier' or raw[where.start_byte:where.end_byte].decode(codec) != 'Where':
            return None
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        if not self.external_extension_safe((owner, 'external::' + enumerable), 'ToList'):
            return None
        element = self.linq_foreach_source_element(filtered, method, owner, raw, codec, aliases, required_interface=enumerable)
        target = self.resolve(element)
        if not target or target.startswith('file:') or '!' in element[1]:
            return None
        spelling = element[1] if element[1].startswith('global::') else (
            'global::' + target.replace('+', '.') if chr(96) not in target else None)
        if not spelling:
            return None
        if (not self.linq_operation_available(node, 'ToList') and
                self.framework_tolist_element_reference(node, (owner, 'external::' + enumerable + '<' + spelling + '>'),
                                                        method, owner, raw, codec) != (owner, spelling)):
            return None
        list_type = 'external::System.Collections.Generic.List' + chr(96) + '1<' + spelling + '>'
        return (owner, list_type) if self.nominal_sequence_element('@' + list_type) == spelling else None

    def materialized_where_array(self, node, method, owner, raw, codec, aliases, depth=0):
        """Prove the element type of framework Where(predicate).ToArray()."""
        if depth > 12 or node.type != 'invocation_expression':
            return None
        reflection = self.materialized_reflection_property_array(node, method, owner, raw, codec, aliases)
        if reflection:
            return reflection
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        name, filtered = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ToArray' or
                any(c.type != 'comment' for c in args.named_children) or not filtered or
                filtered.type != 'invocation_expression' or not self.linq_operation_available(node, 'ToArray')):
            return None
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        if (self.external_types.get(enumerable, (None,))[0] != 'interface' or
                enumerable in self.types or not self.external_extension_safe((owner, 'external::' + enumerable), 'ToArray')):
            return None
        function, args = filtered.child_by_field_name('function'), filtered.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        rows = [c for c in args.named_children if c.type != 'comment']
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'Where' or
                not source or not self.linq_operation_available(filtered, 'Where') or len(rows) != 1 or
                rows[0].type != 'argument' or rows[0].child_by_field_name('name')):
            return None
        values = [c for c in rows[0].children if c.type != 'comment']
        if len(values) != 1 or values[0].type != 'lambda_expression':
            return None
        parameter, body = values[0].child_by_field_name('parameters'), values[0].child_by_field_name('body')
        if not parameter or parameter.type != 'implicit_parameter' or not body:
            return None
        # The standard one-parameter predicate returns bool. Restrict this
        # proof to ordinary comparison/pattern/boolean literal bodies.
        if body.type == 'binary_expression':
            operator = body.child_by_field_name('operator')
            if not operator or operator.type not in ('==', '!=', '<', '>', '<=', '>='):
                return None
        elif body.type not in ('is_pattern_expression', 'boolean_literal'):
            return None
        root = self.declared_linq_collection(source, method, owner, raw, codec, aliases, 'Where', depth + 1)
        reference = self.receiver_reference(root, owner) if root else None
        if (not reference or not reference[1].startswith('global::') or not reference[1].endswith('[]') or
                not self.resolve((reference[0], reference[1][:-2]))):
            return None
        return reference

    def ordered_linq_collection(self, node, method, owner, raw, codec, aliases, operation, depth):
        """Preserve element identity only through OrderBy[Descending](lambda).ToList()."""
        if depth > 12 or node.type != 'invocation_expression':
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        name, ordered = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if (not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ToList' or
                any(c.type != 'comment' for c in args.named_children) or not ordered or
                ordered.type != 'invocation_expression' or not self.linq_framework_import_available(node, 'ToList')):
            return None
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        ordered_name = 'System.Linq.IOrderedEnumerable' + chr(96) + '1'
        list_info, ordered_info = self.external_types.get(list_name), self.external_types.get(ordered_name)
        if (not list_info or list_info[0] != 'class' or operation in list_info[2] or list_name in self.types or
                not ordered_info or ordered_info[0] != 'interface' or 'ToList' in ordered_info[2] or
                ordered_name in self.types):
            return None
        function, args = ordered.child_by_field_name('function'), ordered.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        name, source = function.child_by_field_name('name'), function.child_by_field_name('expression')
        selector = [c for c in args.named_children if c.type != 'comment']
        if (not name or name.type != 'identifier' or not source or len(selector) != 1 or
                selector[0].type != 'argument' or selector[0].child_by_field_name('name')):
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec)
        children = [c for c in selector[0].children if c.type != 'comment']
        if (spelling not in LINQ_ORDERING or not self.linq_operation_available(ordered, spelling) or
                len(children) != 1 or children[0].type != 'lambda_expression'):
            return None
        parameter = children[0].child_by_field_name('parameters')
        if not parameter or parameter.type != 'implicit_parameter':
            return None
        if self.linq_operation_available(node, 'ToList'):
            return self.declared_linq_collection(source, method, owner, raw, codec, aliases, spelling, depth + 1)
        # A source ToList name used to block even an exact ordered interface.
        # Do not relax the legacy path unless the existing OrderBy pipeline
        # independently proves IOrderedEnumerable<T> and the scoped exact
        # ToList signature proves the same closed element.
        element = self.linq_foreach_source_element(ordered, method, owner, raw, codec, aliases, required_interface=ordered_name)
        target = self.resolve(element)
        if not target or target.startswith('file:') or '!' in element[1]:
            return None
        nominal = element[1] if element[1].startswith('global::') else (
            'global::' + target.replace('+', '.') if chr(96) not in target else None)
        if (not nominal or self.framework_tolist_element_reference(node, (owner, 'external::' + ordered_name + '<' + nominal + '>'),
                                                                  method, owner, raw, codec) != (owner, nominal)):
            return None
        return 'type', (owner, nominal + '[]')

    def keyed_collection_element(self, reference, operation, foreach=False):
        """Prove a source class's closed KeyedCollection<TKey,TItem> base and element."""
        seen = set()
        blocking_name = 'GetEnumerator' if foreach else operation
        while reference and reference[1].startswith('global::'):
            owner = self.resolve(reference)
            if (not owner or owner in seen or owner not in self.classes or owner in self.incomplete_type_bases or
                    (owner, blocking_name) in self.scalar_members or (owner, blocking_name) in self.nested_names or
                    foreach and (owner, blocking_name) in self.method_returns):
                return None
            seen.add(owner)
            base = self.bases.get(owner)
            if not base or self.type_bases.get(owner) != [base]:
                return None
            reference = self.substitute(reference, base)
        if not reference:
            return None
        parts = generic_parts(reference[1])
        keyed = 'System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2'
        collection = 'System.Collections.ObjectModel.Collection' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        if not parts or parts[0] != 'external::' + keyed or len(parts[1]) != 2 or '!' in reference[1]:
            return None
        key_info, coll_info, obj_info = (self.external_types.get(name) for name in (keyed, collection, 'System.Object'))
        if (not all(info and info[0] == 'class' and operation not in info[2] for info in (key_info, coll_info, obj_info)) or
                len(key_info) < 8 or len(coll_info) < 8 or
                not key_info[7][0] or key_info[7][0][0] != collection or tuple(key_info[7][0][1]) != (1,) or
                coll_info[1][:1] != ('System.Object',) or coll_info[7][0]):
            return None
        if foreach:
            enumerator = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
            evidence = coll_info[13] if len(coll_info) > 13 else None
            info = self.external_types.get(enumerator)
            # IEnumerable<T> alone does not prove the pattern-based foreach
            # element: a source class can hide GetEnumerator. Require the
            # exact public Collection<T> inherited method and its Current slot.
            if ('GetEnumerator' in key_info[2] or 'GetEnumerator' in obj_info[2] or
                    'GetEnumerator' not in coll_info[2] or not evidence or
                    evidence[0] != enumerator or tuple(evidence[1]) != (0,) or
                    not info or info[0] != 'interface' or enumerator in self.types or
                    len(info) < 9 or info[8].get('Current') != 0):
                return None
        # Confirm the framework's generic enumerable maps to TItem, not TKey.
        pending = [(collection, (1,)), (keyed, (0, 1))]
        seen = set()
        elements = set()
        while pending:
            name, arguments = pending.pop()
            if (name, arguments) in seen:
                continue
            seen.add((name, arguments))
            if name == enumerable:
                if self.external_types.get(name, (None,))[0] != 'interface' or len(arguments) != 1:
                    return None
                elements.add(arguments[0])
                continue
            info = self.external_types.get(name)
            if not info:
                return None
            generic = info[7][1] if len(info) >= 8 else ()
            # TypeSpec positions not decoded must not silently hide an
            # alternative implemented generic enumerable.
            unseen = info[1][1:] if info[0] == 'class' else info[1]
            if sum(base is None for base in unseen) != len(generic):
                return None
            for parent, positions in generic:
                if any(not isinstance(index, int) or not 0 <= index < len(arguments) for index in positions):
                    return None
                pending.append((parent, tuple(arguments[index] for index in positions)))
        element = parts[1][1]
        return element if elements == {1} and (element.startswith('#') or self.resolve(('', element))) else None

    def source_dictionary_linq_element(self, reference, operation):
        """Prove a closed source class's single complete base/interface chain."""
        obj = self.external_types.get('System.Object')
        if not obj or obj[0] != 'class' or operation in obj[2]:
            return None
        seen = set()
        while reference and reference[1].startswith('global::'):
            owner = self.resolve(reference)
            if (not owner or owner in seen or owner not in self.classes or owner in self.incomplete_type_bases or
                    (owner, operation) in self.scalar_members or (owner, operation) in self.nested_names):
                return None
            seen.add(owner)
            bases = self.type_bases.get(owner, ())
            if len(bases) != 1:
                return None
            reference = self.substitute(reference, bases[0])
        return self.dictionary_linq_element(reference, operation)

    def dictionary_linq_element(self, reference, operation, allow_nominal_slots=False):
        """Prove the element of a closed nominal IDictionary from CLI ancestry."""
        prefix = 'System.Collections.Generic.'
        dictionary, concrete, enumerable, pair = (prefix + name + chr(96) + arity for name, arity in
                                                 (('IDictionary', '2'), ('Dictionary', '2'), ('IEnumerable', '1'), ('KeyValuePair', '2')))
        parts = generic_parts(reference[1]) if reference else None
        if (not parts or parts[0] not in ('external::' + dictionary, 'external::' + concrete) or len(parts[1]) != 2 or
                not all(self.exact_pair_slot(reference[0], value) if allow_nominal_slots else scalar_or_tuple_slot(value)
                        for value in parts[1])):
            return None
        root = parts[0][10:]
        if root == concrete:
            obj = self.external_types.get('System.Object')
            info = self.external_types.get(root)
            if (not obj or obj[0] != 'class' or operation in obj[2] or not info or info[0] != 'class' or
                    info[1][:1] != ('System.Object',) or len(info) < 8 or info[7][0]):
                return None
        pair_info = self.external_types.get(pair)
        if not pair_info or pair_info[0] != 'struct' or pair in self.types:
            return None

        def substitute(expression, arguments, depth=0):
            if isinstance(expression, int):
                return arguments[expression] if 0 <= expression < len(arguments) else None
            if depth > 8 or not isinstance(expression, (list, tuple)) or len(expression) != 2:
                return None
            parent, positions = expression
            values = tuple(substitute(position, arguments, depth + 1) for position in positions)
            return (parent, values) if all(value is not None for value in values) else None

        pending, seen, elements = [(root, (0, 1))], set(), set()
        while pending:
            name, arguments = pending.pop()
            if (name, arguments) in seen:
                continue
            if len(seen) >= 64:
                return None
            seen.add((name, arguments))
            info = self.external_types.get(name)
            if not info or info[0] != ('class' if name == concrete else 'interface') or operation in info[2] or name in self.types:
                return None
            if name == enumerable:
                if len(arguments) != 1:
                    return None
                elements.add(arguments[0])
                continue
            generic = info[7][1] if len(info) >= 8 else ()
            nominal = info[1][1:] if name == concrete else info[1]
            if sum(base is None for base in nominal) != len(generic):
                return None
            for parent, positions in generic:
                values = tuple(substitute(position, arguments) for position in positions)
                if any(value is None for value in values):
                    return None
                pending.append((parent, values))
            pending.extend((base, ()) for base in nominal if base is not None)
        return 'external::' + pair + '<' + ','.join(parts[1]) + '>' if elements == {(pair, (0, 1))} else None

    def linq_source_member_value(self, node, method, owner, raw, codec, aliases, depth=0):
        """Read instance members through the declaration prepass with lexical shadow checks."""
        if depth > 12:
            return None
        if node.type == 'identifier':
            spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            names = local_names(method, raw, codec)
            if names is None:
                return None
            if static_scope(method, raw, codec):
                # The simple name of an own static value member can be a
                # nominal receiver even when a type has the same name.
                # Do not reinterpret an unknown local or contextual parameter.
                scoped = anonymous_shadows(node, method, raw, codec)
                outer = enclosing_shadows(method, raw, codec) if method.type == 'local_function_statement' else set()
                if (scoped is None or outer is None or spelling in names | scoped | outer or
                        method.type in ('property_declaration', 'indexer_declaration') and spelling == 'value' or
                        (owner, spelling) not in self.scalar_members):
                    return None
                return self.scalar_member(owner, spelling, owner, True)
            if not self.implicit_member(node, method, owner, raw, codec, names):
                return None
            return self.scalar_member(owner, spelling, owner, False)
        if node.type != 'member_access_expression':
            return None
        expression, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not expression or not member or member.type != 'identifier':
            return None
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if expression.type == 'this':
            return None if static_scope(method, raw, codec) else self.scalar_member(owner, spelling, owner, False)
        pair_name = expression.child_by_field_name('name') if expression.type == 'member_access_expression' else None
        root = self.receiver(expression, method, owner, raw, codec, aliases) if (expression.type in (
            'identifier', 'parenthesized_expression', 'cast_expression', 'object_creation_expression') or
            pair_name and pair_name.type == 'identifier' and
            raw[pair_name.start_byte:pair_name.end_byte].decode(codec).removeprefix('@') in ('Key', 'Value', 'Current')) else None
        if root:
            reference = self.receiver_reference(root, owner) if root[0] in ('type', 'call_result') else None
        else:
            value = self.linq_source_member_value(expression, method, owner, raw, codec, aliases, depth + 1)
            reference = (owner, value[1:]) if value and value.startswith('@global::') else None
        target = self.resolve(reference)
        if target:
            return self.scalar_member(target, spelling, owner, False, reference)
        # A type-qualified static getter is a distinct proven root; never
        # infer a static interpretation for an unresolved value chain.
        return self.static_source_member_value(node, method, owner, raw, codec, aliases)

    def source_concurrent_bag_member_root(self, node, method, owner, raw, codec, aliases, operation, value=None):
        """Recover a source element only from a proven closed CLI ConcurrentBag getter."""
        value = value or self.linq_source_member_value(node, method, owner, raw, codec, aliases)
        bag = 'System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1'
        if not value or not value.startswith('@external::' + bag + '<'):
            return None
        element = self.nominal_sequence_element(value, operation, allow_bag=True)
        if (element and element.startswith('global::') and self.resolve((owner, element)) and
                self.external_extension_safe((owner, 'external::' + bag), operation)):
            return 'type', (owner, element + '[]')
        return None

    def source_collection_member_root(self, node, method, owner, raw, codec, aliases, operation):
        value = self.linq_source_member_value(node, method, owner, raw, codec, aliases)
        if not value:
            return None
        bag = self.source_concurrent_bag_member_root(node, method, owner, raw, codec, aliases, operation, value)
        if bag:
            return bag
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        parts = generic_parts(value)
        if parts and parts[0] in ('@external::' + list_name, '@external::' + enumerable) and len(parts[1]) == 1:
            definition, element = parts[0][11:], parts[1][0]
            info = self.external_types.get(definition)
            if (element.startswith('global::') and self.resolve((owner, element)) and
                    info and info[0] == ('class' if definition == list_name else 'interface') and definition not in self.types and
                    self.external_extension_safe((owner, 'external::' + definition), operation)):
                return 'type', (owner, element + '[]')
            return None
        if not value.startswith('@global::'):
            return None
        reference = owner, value[1:]
        element = (self.keyed_collection_element(reference, operation) or
                   self.source_dictionary_linq_element(reference, operation))
        return ('type', (owner, element + '[]')) if element else None

    def declared_linq_collection(self, node, method, owner, raw, codec, aliases, operation, depth=0):
        """Prove the nominal array/List declaration, not just the [] reference suffix."""
        if depth > 12 or method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration'):
            return None
        if node.type == 'invocation_expression':
            array = self.materialized_where_array(node, method, owner, raw, codec, aliases, depth)
            if array:
                return 'type', array
            return self.ordered_linq_collection(node, method, owner, raw, codec, aliases, operation, depth)
        if node.type == 'member_access_expression':
            return self.source_collection_member_root(node, method, owner, raw, codec, aliases, operation)
        if node.type != 'identifier':
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        current, kind = node.parent, None
        while current != method:
            if not current:
                return None
            if current.type in SCOPED_EXPRESSIONS:
                # An unqualified bag getter inside a nested LINQ callback
                # is still a source member when every lexical shadow check
                # in linq_source_member_value succeeds. Keep other captured
                # local/collection forms outside this narrow proof.
                return (self.source_concurrent_bag_member_root(node, method, owner, raw, codec, aliases, operation)
                        if current.type == 'lambda_expression' else None)
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, _, _ = entry
                    if (statement.end_byte > node.start_byte or
                            any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                        return None
                    kind = declaration.child_by_field_name('type')
                    if kind and kind.type == 'implicit_type':
                        if (self.global_var_alias or 'var' in self.simple_type_names or
                                any('var' in scope for scope in aliases.values()) or len(entry[2]) != 1):
                            return None
                        initializer = next((c for c in entry[3].named_children if c.type not in ('identifier', 'comment')), None)
                        return (self.declared_linq_collection(initializer, method, owner, raw, codec, aliases, operation, depth + 1)
                                if initializer and initializer.type == 'invocation_expression' else None)
                    break
            current = current.parent
        if kind is None:
            parameters = method.child_by_field_name('parameters')
            matches = [p for p in parameters.named_children if p.type == 'parameter' and
                       (name := p.child_by_field_name('name')) and
                       raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == spelling] if parameters else []
            if not matches:
                return self.source_collection_member_root(node, method, owner, raw, codec, aliases, operation)
            if len(matches) != 1:
                return None
            kind = matches[0].child_by_field_name('type')
        value = self.value_type(kind, raw, codec, owner, method, aliases)
        if not value or not kind:
            return None
        if kind.type == 'array_type':
            if not value.endswith('[]') or value[:-2].endswith('[]'):
                return None
            array = self.external_types.get('System.Array')
            if array and operation in array[2]:
                return None
        else:
            parts = generic_parts(value)
            typename = 'System.Collections.Generic.List' + chr(96) + '1'
            info = self.external_types.get(typename)
            if value.startswith('@global::'):
                root = self.receiver(node, method, owner, raw, codec, aliases)
                if not root or root[0] != 'type' or root[1] != self.reference(kind, owner, method, raw, codec, aliases):
                    return None
                element = (self.keyed_collection_element(root[1], operation) or
                           self.source_dictionary_linq_element(root[1], operation))
                return ('type', (owner, element + '[]')) if element else None
            dictionary = '@external::System.Collections.Generic.IDictionary' + chr(96) + '2'
            if parts and parts[0] == dictionary:
                root = self.receiver(node, method, owner, raw, codec, aliases)
                if not root or root[0] != 'type' or root[1] != self.reference(kind, owner, method, raw, codec, aliases):
                    return None
                element = self.dictionary_linq_element((owner, value[1:]), operation)
                return ('type', (owner, element + '[]')) if element else None
            if parts and parts[0] != '@external::' + typename:
                interfaces = frozenset('System.Collections.Generic.' + name + chr(96) + '1' for name in
                                       ('IEnumerable', 'IList', 'ICollection', 'IReadOnlyList', 'IReadOnlyCollection'))
                nominal = self.declared_nominal_collection_reference(node, method, owner, raw, codec, aliases,
                                                                     interfaces, allow_nominal=True)
                element = self.external_interface_sequence_element(nominal, operation)
                if element and element.startswith('global::') and self.resolve((owner, element)):
                    return 'type', (owner, element + '[]')
            if not parts or parts[0] != '@external::' + typename or not info or operation in info[2]:
                return None
        root = self.receiver(node, method, owner, raw, codec, aliases)
        if root and root[0] == 'type' and root[1] == self.reference(kind, owner, method, raw, codec, aliases):
            return root
        if kind.type != 'array_type' and parts and parts[0] == '@external::' + typename and len(parts[1]) == 1:
            # A fully qualified CLR List type has no legacy [] receiver
            # encoding, but its exact declaration still proves TSource.
            nominal = self.declared_nominal_collection_reference(node, method, owner, raw, codec, aliases,
                                                                 frozenset({typename}), allow_nominal=True)
            element = parts[1][0]
            if nominal and element.startswith('global::') and self.resolve((owner, element)):
                return 'type', (owner, element + '[]')
        return None

    def direct_created_local_list_value(self, node, method, owner, raw, codec, aliases):
        """Exact ordinary local var = new CLR List<T>(), not an inferred return."""
        if (node.type != 'identifier' or method.type not in ('method_declaration','constructor_declaration') or
                self.global_var_alias or 'var' in self.simple_type_names or
                any('var' in scope for scope in aliases.values())):
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        current = node.parent
        while current and current != method:
            if current.type in SCOPED_EXPRESSIONS or current.type == 'switch_section':
                return None
            if current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    statement, declaration, variables, variable = entry
                    kind = declaration.child_by_field_name('type')
                    if (statement.end_byte > node.start_byte or len(variables) != 1 or
                            not kind or kind.type != 'implicit_type' or statement.has_error or
                            any(c.type not in ('variable_declaration',';') for c in statement.children)):
                        return None
                    name = variable.child_by_field_name('name')
                    values = [c for c in variable.named_children if c != name and c.type != 'comment']
                    creation = values[0] if len(values) == 1 else None
                    if not creation or creation.type != 'object_creation_expression' or creation.has_error:
                        return None
                    kind = creation.child_by_field_name('type')
                    value = self.value_type(kind, raw, codec, owner, method, aliases)
                    parts = generic_parts(value) if value else None
                    if not parts or parts[0] != '@external::System.Collections.Generic.List`1' or len(parts[1]) != 1:
                        return None
                    scopes = local_scope_ranges(method, raw, codec)
                    anonymous = anonymous_shadows(node, method, raw, codec)
                    if scopes is None or anonymous is None or spelling in anonymous:
                        return None
                    ranges = [r for r in scopes.get(spelling, ()) if r[0] <= node.start_byte < r[1]]
                    if ranges != [(current.start_byte, current.end_byte)]:
                        return None
                    root = self.receiver(node, method, owner, raw, codec, aliases)
                    expected = self.reference(kind, owner, method, raw, codec, aliases)
                    if not root or root[0] != 'type' or not expected or root[1] != expected:
                        return None
                    return value
            current = current.parent
        return None

    def direct_list_property_select_reference(self, invocation, expression, collection, method, owner, raw, codec, aliases):
        """A direct scalar selector on an exact CLR List<T> source member or created local."""
        from csharp_method_candidates import SCALAR_TYPES
        if (not invocation or invocation.has_error or method.type not in ('method_declaration', 'constructor_declaration') or
                collection.type not in ('member_access_expression','identifier') or expression.has_error or
                not self.linq_framework_import_available(invocation, 'Select')):
            return None
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'member_access_expression':
            return None
        root, member = body.child_by_field_name('expression'), body.child_by_field_name('name')
        if (not root or root.type != 'identifier' or not member or member.type != 'identifier' or
                raw[root.start_byte:root.end_byte] != raw[parameter.start_byte:parameter.end_byte]):
            return None
        value = (self.linq_source_member_value(collection, method, owner, raw, codec, aliases)
                 if collection.type == 'member_access_expression' else
                 self.direct_created_local_list_value(collection, method, owner, raw, codec, aliases))
        parts = generic_parts(value) if value else None
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        if not parts or parts[0] != '@external::' + list_name or len(parts[1]) != 1:
            return None
        element = parts[1][0]
        target = self.resolve((owner, element))
        if not element.startswith('global::') or target not in self.classes or not self.exact_closed_nominal_slot(owner, element):
            return None
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if self.scalar_member(target, spelling, owner, False, (owner, element)) not in SCALAR_TYPES:
            return None
        namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
        return self.framework_select_parameter_reference(invocation, (owner, value[1:]), method, owner, raw, codec,
                                                         namespaces, allow_exact_list=True) if namespaces else None

    def nested_list_select_member_reference(self, invocation, expression, collection, method, owner, raw, codec, aliases):
        """Prove a direct nested-class List selector used to return an enumerator."""
        if (not invocation or invocation.has_error or method.type != 'method_declaration' or
                collection.type != 'identifier' or expression.has_error or
                not self.linq_framework_import_available(invocation, 'Select')):
            return None
        terminal = invocation.parent
        outer = terminal.parent if terminal and terminal.type == 'member_access_expression' else None
        name = terminal.child_by_field_name('name') if outer else None
        args = outer.child_by_field_name('arguments') if outer and outer.type == 'invocation_expression' else None
        if (not outer or not name or name.type != 'identifier' or
                raw[name.start_byte:name.end_byte].decode(codec) != 'GetEnumerator' or
                terminal.child_by_field_name('expression') != invocation or
                outer.child_by_field_name('function') != terminal or not args or
                any(c.type != 'comment' for c in args.named_children) or
                not outer.parent or outer.parent.type != 'return_statement'):
            return None
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'member_access_expression':
            return None
        qualifier, member = body.child_by_field_name('expression'), body.child_by_field_name('name')
        if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
                raw[qualifier.start_byte:qualifier.end_byte] != raw[parameter.start_byte:parameter.end_byte]):
            return None
        value = self.linq_source_member_value(collection, method, owner, raw, codec, aliases)
        parts = generic_parts(value) if value else None
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        if not parts or parts[0] != '@external::' + list_name or len(parts[1]) != 1:
            return None
        element = parts[1][0]
        target = self.resolve((owner, element))
        if (not element.startswith('global::') or target not in self.classes or
                target.rpartition('+')[0] != owner or self.type_parameters.get(owner) or
                self.type_parameters.get(target) or target in self.incomplete_type_bases or
                owner in self.incomplete_type_bases):
            return None
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        reference = owner, element
        if not self.scalar_member(target, spelling, owner, False, reference):
            return None
        namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
        return self.framework_select_parameter_reference(invocation, (owner, value[1:]), method, owner, raw, codec,
                                                         namespaces, allow_exact_list=True)

    def exact_group_orderby_comparer(self, call, reference, method, owner, raw, codec, aliases):
        """Only the standard OrderBy comparer overload on an exact interface."""
        selector = self.linq_ordering_selector(call, method, owner, raw, codec, aliases)
        if not selector or not selector[1] or not self.linq_ordered_interface_safe(owner):
            return False
        namespaces = self.grouped_linq_namespaces(call, owner, raw, codec)
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        grouping = 'System.Linq.IGrouping' + tick + '2'
        parts = generic_parts(reference[1]) if reference else None
        if not parts or parts[0] not in ('external::' + enumerable, 'external::' + grouping):
            return False
        ancestry = self.framework_receiver_definitions(reference, 'OrderBy')
        queryable = 'System.Linq.IQueryable' + tick + '1'
        parallel = 'System.Linq.ParallelQuery' + tick + '1'
        row = 'System.Data.EnumerableRowCollection' + tick + '1'
        typed = 'System.Data.TypedTableBase' + tick + '1'
        comp = 'System.Collections.Generic.IComparer' + tick + '1'
        if (not ancestry or enumerable not in ancestry or any(name in ancestry for name in (queryable, parallel, row, typed)) or
                self.external_types.get(queryable, (None,))[0] != 'interface' or queryable in self.types or
                self.external_types.get(comp, (None,))[0] != 'interface' or comp in self.types or
                any(self.external_types.get(name, (None,))[0] != 'class' or name in self.types
                    for name in (parallel, row, typed))):
            return False
        fn = 'System.Func' + tick + '2<$0,$1>'
        comparer = comp + '<$1>'
        def signatures(collection, result, selector=fn):
            return tuple((2, result + '<$0>', (collection + '<$0>', selector) + args)
                         for args in ((), (comparer,)))
        expected = {
            'System.Linq.Enumerable': signatures(enumerable, 'System.Linq.IOrderedEnumerable' + tick + '1'),
            'System.Linq.Queryable': signatures(queryable, 'System.Linq.IOrderedQueryable' + tick + '1',
                'System.Linq.Expressions.Expression' + tick + '1<' + fn + '>'),
            'System.Linq.ParallelEnumerable': signatures(parallel, 'System.Linq.OrderedParallelQuery' + tick + '1'),
            'System.Data.EnumerableRowCollectionExtensions': signatures(row, 'System.Data.OrderedEnumerableRowCollection' + tick + '1'),
            'System.Data.TypedTableBaseExtensions': signatures(typed, 'System.Data.OrderedEnumerableRowCollection' + tick + '1'),
        }
        candidates = self.framework_extension_candidates('OrderBy', call, method, namespaces, expected, metadata_slot=34)
        return bool(candidates and 'System.Linq.Enumerable' in candidates)

    def ordered_group_foreach_parameter(self, invocation, expression, collection, method, owner, raw, codec, aliases):
        """An inner typed foreach OrderBy selector over a proven outer ordered group."""
        inner = invocation.parent
        if (collection.type != 'identifier' or not inner or inner.type != 'foreach_statement' or
                inner.child_by_field_name('right') != invocation or method.type not in (
                    'method_declaration', 'constructor_declaration')):
            return None
        inner_kind = inner.child_by_field_name('type')
        if not inner_kind or inner_kind.type == 'implicit_type':
            return None
        selector = self.linq_ordering_selector(invocation, method, owner, raw, codec, aliases)
        if not selector or not selector[1] or selector[0] != expression:
            return None
        spelling = raw[collection.start_byte:collection.end_byte].decode(codec).removeprefix('@')
        current, outer = inner.parent, None
        while current and current != method:
            if current.type == 'block' and spelling in self.local_declarations(current, raw, codec):
                return None
            if current.type != 'foreach_statement' and (current.type in SCOPED_EXPRESSIONS or current.type in ('for_statement', 'catch_clause', 'using_statement', 'labeled_statement')):
                return None
            if current.type == 'foreach_statement':
                left = current.child_by_field_name('left')
                if not left or left.type != 'identifier':
                    return None
                if raw[left.start_byte:left.end_byte].decode(codec).removeprefix('@') == spelling:
                    outer = current
                    break
                return None
            current = current.parent
        if not outer or outer.has_error or self.global_var_alias or 'var' in self.simple_type_names or any('var' in scope for scope in aliases.values()):
            return None
        kind, body = outer.child_by_field_name('type'), outer.child_by_field_name('body')
        ordered = outer.child_by_field_name('right')
        if not kind or kind.type != 'implicit_type' or not body or not body.start_byte <= inner.start_byte < body.end_byte:
            return None
        order_call = self.grouped_linq_call(ordered, 'OrderBy', 2, raw, codec)
        group_call = self.grouped_linq_call(order_call[0], 'GroupBy', 2, raw, codec) if order_call else None
        if not group_call:
            return None
        group_selector = self.linq_ordering_selector(order_call[0], method, owner, raw, codec, aliases)
        outer_selector = self.linq_ordering_selector(ordered, method, owner, raw, codec, aliases)
        if not group_selector or not outer_selector or not group_selector[1] or not outer_selector[1]:
            return None
        source = self.grouped_source_collection(group_call[0], method, owner, raw, codec, aliases)
        if not source and group_call[0].type == 'member_access_expression':
            value = self.linq_source_member_value(group_call[0], method, owner, raw, codec, aliases)
            parts = generic_parts(value) if value else None
            if parts and parts[0] in ('@external::System.Collections.Generic.IEnumerable' + chr(96) + '1',
                                     '@external::System.Collections.Generic.List' + chr(96) + '1'):
                source = owner, value[1:]
        element = self.grouped_linq_element(source, 'GroupBy')
        target = self.resolve(element)
        explicit = self.reference(inner_kind, owner, method, raw, codec, aliases)
        if (not element or not target or self.kinds.get(target) not in ('class', 'record') or
                self.type_parameters.get(target) or '<' in element[1] or not explicit or '<' in explicit[1] or
                self.resolve(explicit) != target or
                not self.linq_group_string_key(group_selector, element, owner, raw, codec) or
                not self.linq_string_ordering_key(selector, element, owner, raw, codec)):
            return None
        tick = chr(96)
        enumerable = 'System.Collections.Generic.IEnumerable' + tick + '1'
        grouping = 'System.Linq.IGrouping' + tick + '2'
        fn = 'System.Func' + tick + '2<$0,$1>'
        equality = 'System.Collections.Generic.IEqualityComparer' + tick + '1'
        signature = (2, enumerable + '<' + grouping + '<$1,$0>>',
                     (enumerable + '<$0>', fn, equality + '<$1>'))
        if (self.external_types.get(equality, (None,))[0] != 'interface' or equality in self.types or
                not self.grouped_linq_signature_proof(order_call[0], source, 'GroupBy', signature, owner, raw, codec, string_group_comparer=True)):
            return None
        group = owner, 'external::' + grouping + '<#string,' + element[1] + '>'
        sequence = owner, 'external::' + enumerable + '<' + group[1] + '>'
        shape = self.grouped_linq_lambda(outer_selector[0])
        info = self.external_types.get(grouping)
        if not shape or shape[1].type != 'member_access_expression' or not self.grouping_element_reference(group) or not info or len(info) <= 8 or info[8].get('Key') != 0:
            return None
        root, member = shape[1].child_by_field_name('expression'), shape[1].child_by_field_name('name')
        if (not root or root.type != 'identifier' or not member or member.type != 'identifier' or
                raw[root.start_byte:root.end_byte] != raw[shape[0].start_byte:shape[0].end_byte] or
                raw[member.start_byte:member.end_byte].decode(codec) != 'Key' or
                not self.exact_group_orderby_comparer(ordered, sequence, method, owner, raw, codec, aliases) or
                not self.exact_group_orderby_comparer(invocation, group, method, owner, raw, codec, aliases)):
            return None
        ordered_result = owner, 'external::System.Linq.IOrderedEnumerable' + tick + '1<' + group[1] + '>'
        enumerator = 'System.Collections.Generic.IEnumerator' + tick + '1'
        seq_info, iter_info = self.external_types.get(enumerable), self.external_types.get(enumerator)
        evidence = seq_info[13] if seq_info and len(seq_info) > 13 else None
        return element if (self.external_interface_sequence_element(ordered_result, None, allow_ordered=True) == group[1] and
                           evidence and 'GetEnumerator' in seq_info[2] and evidence[0] == enumerator and tuple(evidence[1]) == (0,) and
                           iter_info and iter_info[0] == 'interface' and enumerator not in self.types and
                           len(iter_info) > 8 and iter_info[8].get('Current') == 0) else None

    def scoped_select_after_source_pipeline(self, invocation, expression, collection, method, owner, raw, codec, aliases):
        """An unrelated ordinary source Select cannot hide a verified CLR sequence's extensions."""
        if ('Select' not in self.linq_methods or 'Select' in self.source_extension_names or
                not self.linq_framework_import_available(invocation, 'Select') or
                collection.type != 'invocation_expression'):
            return None
        function = collection.child_by_field_name('function')
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        previous = raw[member.start_byte:member.end_byte].decode(codec) if member and member.type == 'identifier' else ''
        if previous not in {'Where', 'OrderBy', 'OrderByDescending'}:
            return None
        enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
        if previous != 'Where' and not self.linq_ordered_interface_safe(owner, 'Select'):
            return None
        element = self.linq_foreach_source_element(collection, method, owner, raw, codec, aliases)
        target = self.resolve(element)
        if (not element or not target or self.type_parameters.get(target) or
                any(c in target for c in ('+', chr(96))) or target.startswith('file:')):
            return None
        element = owner, 'global::' + target
        if not self.exact_closed_nominal_slot(owner, element[1]):
            return None
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'member_access_expression':
            return None
        root, name = body.child_by_field_name('expression'), body.child_by_field_name('name')
        if (not root or root.type != 'identifier' or not name or name.type != 'identifier' or
                raw[root.start_byte:root.end_byte] != raw[parameter.start_byte:parameter.end_byte]):
            return None
        # Only the direct scalar member selector is accepted. The exact
        # terminal Select family, including all visible competitors, must
        # permit inference of the source element rather than a name guess.
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        from csharp_method_candidates import SCALAR_TYPES
        if self.scalar_member(self.resolve(element), spelling, owner, False, element) not in SCALAR_TYPES:
            return None
        sequence = owner, 'external::' + enumerable + '<' + element[1] + '>'
        namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
        return self.framework_select_parameter_reference(invocation, sequence, method, owner, raw, codec, namespaces,
                                                         require_enumerable_result=True) if namespaces else None

    def concrete_list_property_action_parameter(self, invocation, method, owner, raw, codec, aliases):
        """Exact CLR instance List<T>.ForEach(Action<T>) on a proved source member."""
        from csharp_extension_binding import lambda_action_shape

        if (not invocation or invocation.has_error or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration', 'indexer_declaration')):
            return None
        function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not args:
            return None
        collection, name = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if (not collection or collection.type not in ('identifier', 'member_access_expression') or
                not name or name.type != 'identifier' or raw[name.start_byte:name.end_byte].decode(codec) != 'ForEach'):
            return None
        list_name = 'System.Collections.Generic.List' + chr(96) + '1'
        action = 'System.Action' + chr(96) + '1'
        info, delegate, obj = (self.external_types.get(n) for n in (list_name, action, 'System.Object'))
        if (not info or info[0] != 'class' or info[1][:1] != ('System.Object',) or 'ForEach' not in info[2] or
                len(info) <= 39 or not isinstance(info[39], dict) or type(info[39].get('ForEach')) is not int or info[39]['ForEach'] != 0 or
                not delegate or delegate[0] != 'class' or delegate[1][:1] != ('System.MulticastDelegate',) or
                not obj or obj[0] != 'class' or obj[1] or 'ForEach' in obj[2] or
                any(n in self.types for n in (list_name, action, 'System.Object'))):
            return None
        value = self.linq_source_member_value(collection, method, owner, raw, codec, aliases)
        parts = generic_parts(value) if value else None
        if not parts or parts[0] != '@external::' + list_name or len(parts[1]) != 1:
            return None
        element = parts[1][0]
        target = self.resolve((owner, element))
        if (not element.startswith('global::') or target not in self.classes or
                not self.exact_closed_nominal_slot(owner, element)):
            return None
        shape = lambda_action_shape(invocation, '@' + element, method, owner, raw, codec, self, aliases)
        if not shape or shape[0] != 1:
            return None
        argument = next((c for c in args.named_children if c.type == 'argument'), None)
        expression = next((c for c in argument.named_children if c.type == 'lambda_expression'), None) if argument else None
        parameter = expression.child_by_field_name('parameters') if expression else None
        if not parameter or parameter.type != 'implicit_parameter':
            return None
        return expression, raw[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@'), (owner, element)

    def scalar_source_list_select_parameter_reference(self, invocation, collection, method, owner, raw, codec, aliases):
        """Exact closed CLR List scalar slot through a source field/property selector."""
        from csharp_method_candidates import SCALAR_TYPES

        if (method.type not in ('method_declaration', 'constructor_declaration') or
                collection.type not in ('identifier', 'member_access_expression') or
                not self.linq_framework_import_available(invocation, 'Select')):
            return None
        value = self.linq_source_member_value(collection, method, owner, raw, codec, aliases)
        parts = generic_parts(value) if value else None
        if (not parts or parts[0] != '@external::System.Collections.Generic.List' + chr(96) + '1' or
                len(parts[1]) != 1 or parts[1][0] not in {'#' + v for v in SCALAR_TYPES | {'object'}}):
            return None
        namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
        return self.framework_select_parameter_reference(invocation, (owner, value[1:]), method, owner, raw, codec,
                                                         namespaces, allow_exact_list=True) if namespaces else None

    def keyed_property_select_parameter_reference(self, invocation, expression, collection, method, owner, raw, codec, aliases):
        """Contextual direct getter selector on a proved source KeyedCollection property."""
        if (method.type not in ('property_declaration', 'method_declaration', 'constructor_declaration') or
                collection.type != 'identifier' or not self.linq_framework_import_available(invocation, 'Select')):
            return None
        parameter, body = expression.child_by_field_name('parameters'), expression.child_by_field_name('body')
        if not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'member_access_expression':
            return None
        root, member = body.child_by_field_name('expression'), body.child_by_field_name('name')
        if (not root or root.type != 'identifier' or not member or member.type != 'identifier' or
                raw[root.start_byte:root.end_byte] != raw[parameter.start_byte:parameter.end_byte]):
            return None
        value = self.linq_source_member_value(collection, method, owner, raw, codec, aliases)
        if not value or not value.startswith('@global::') or not self.conversion_safe([value]):
            return None
        reference = owner, value[1:]
        element = self.keyed_collection_element(reference, 'Select')
        target = self.resolve((owner, element)) if element else None
        if (not element or not element.startswith('global::') or target not in self.classes or
                self.type_parameters.get(target) or not self.exact_pair_slot(owner, element)):
            return None
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        selected = self.scalar_member(target, spelling, owner, False, (owner, element))
        if (not selected or not selected.startswith('@external::') or
                not self.exact_closed_nominal_slot(owner, selected[1:])):
            return None
        # The exact keyed base is already proved; retain it instead of
        # discarding the concrete receiver's competing-conversion evidence.
        keyed_base = self.substitute(reference, self.bases.get(self.resolve(reference)))
        parts = generic_parts(keyed_base[1]) if keyed_base else None
        if (not parts or parts[0] != 'external::System.Collections.ObjectModel.KeyedCollection' + chr(96) + '2' or
                len(parts[1]) != 2 or parts[1][1] != element):
            return None
        enumerable = 'external::System.Collections.Generic.IEnumerable' + chr(96) + '1<' + element + '>'
        namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
        return self.framework_select_parameter_reference(invocation, (owner, enumerable), method, owner, raw, codec,
                                                         namespaces, require_enumerable_result=True,
                                                         keyed_base=keyed_base) if namespaces else None

    def captured_source_tolist_any_parameter(self, invocation, expression, collection, method, owner, raw, codec, aliases):
        """Exact captured CLR List<T> from an interface ToList and nested Any."""
        from csharp_method_candidates import SCALAR_TYPES
        if (method.type not in ('method_declaration','constructor_declaration') or
                collection.type != 'identifier' or invocation.has_error or
                not self.linq_framework_import_available(invocation,'Any') or
                self.global_var_alias or 'var' in self.simple_type_names or
                any('var' in scope for scope in aliases.values())):
            return None
        shape = self.grouped_linq_call(invocation,'Any',1,raw,codec)
        if not shape or shape[1][0] != expression:
            return None
        parameter = expression.child_by_field_name('parameters')
        body = expression.child_by_field_name('body')
        if (not parameter or parameter.type != 'implicit_parameter' or not body or body.type != 'invocation_expression' or
                any(c.type in ('modifier','async') for c in expression.children)):
            return None
        def spelling(n):
            return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n else ''
        name = spelling(collection)
        # The receiver is a dominating var local outside the enclosing
        # one-parameter lambda. Neither its own nor the nested lambda's
        # parameter can shadow the local. Opaque scopes remain blockers.
        current, outer, initializer = collection.parent, None, None
        while current and current != method:
            if current.type == 'lambda_expression':
                if (outer is not None or current.has_error or any(c.type in ('modifier','async') for c in current.children)):
                    return None
                names = local_names(current,raw,codec)
                outer = current.child_by_field_name('parameters')
                if not outer or outer.type != 'implicit_parameter' or names is None or name in names:
                    return None
            elif current.type in SCOPED_EXPRESSIONS:
                return None
            if current.type == 'block':
                entry = self.local_declarations(current,raw,codec).get(name)
                if entry:
                    statement,declaration,variables,variable = entry
                    kind = declaration.child_by_field_name('type')
                    if (statement.end_byte > collection.start_byte or statement.has_error or
                            not kind or kind.type != 'implicit_type' or len(variables)!=1 or
                            any(c.type not in ('variable_declaration',';') for c in statement.children)):
                        return None
                    var_name = variable.child_by_field_name('name')
                    values = [c for c in variable.named_children if c!=var_name and c.type!='comment']
                    initializer = values[0] if len(values)==1 else None
                    break
            current=current.parent
        if not outer or not initializer or initializer.type!='invocation_expression':
            return None
        call = self.grouped_linq_call(initializer,'ToList',0,raw,codec)
        source = call[0] if call else None
        if not source or source.type!='identifier':
            return None
        tick=chr(96)
        enumerable='System.Collections.Generic.IEnumerable'+tick+'1'
        nominal=self.declared_nominal_collection_reference(source,method,owner,raw,codec,aliases,
                                                            frozenset({enumerable}),allow_nominal=True)
        element=self.framework_tolist_element_reference(initializer,nominal,method,owner,raw,codec)
        target=self.resolve(element)
        if (not element or not element[1].startswith('global::') or target not in self.classes or
                not self.exact_closed_nominal_slot(owner,element[1])):
            return None
        # For the bounded nested predicate, the captured outer argument
        # and direct readable source getter are exact lexical operands.
        function,args=body.child_by_field_name('function'),body.child_by_field_name('arguments')
        qualifier,member=(function.child_by_field_name('expression'),function.child_by_field_name('name')) if function and function.type=='member_access_expression' else (None,None)
        if (not qualifier or qualifier.type!='predefined_type' or spelling(qualifier)!='object' or
                not member or spelling(member)!='Equals' or not args):
            return None
        rows=[c for c in args.named_children if c.type!='comment']
        operands=[]
        for row in rows:
            parts=[c for c in row.children if c.type!='comment'] if row.type=='argument' else []
            if len(parts)!=1:
                return None
            operands.append(parts[0])
        if (len(operands)!=2 or operands[0].type!='member_access_expression' or
                operands[1].type!='identifier' or spelling(operands[1])!=spelling(outer) or
                spelling(outer)==spelling(parameter)):
            return None
        instance,member=operands[0].child_by_field_name('expression'),operands[0].child_by_field_name('name')
        if (not instance or instance.type!='identifier' or spelling(instance)!=spelling(parameter) or
                not member or member.type!='identifier' or
                self.scalar_member(target,spelling(member),owner,False,element) not in SCALAR_TYPES | {'object'}):
            return None
        # The exact nominal List result fixes Any's receiver. Every visible
        # framework overload group must match its complete CLI signatures;
        # alternate receiver classes/structs cannot compete through a
        # user-defined conversion or an unproved ancestry.
        list_name='System.Collections.Generic.List'+tick+'1'
        reference=owner,'external::'+list_name+'<'+element[1]+'>'
        ancestry=self.framework_receiver_definitions(reference,'Any')
        parallel='System.Linq.ParallelQuery'+tick+'1'
        queryable='System.Linq.IQueryable'+tick+'1'
        immutable='System.Collections.Immutable.ImmutableArray'+tick+'1'
        if (not ancestry or enumerable not in ancestry or any(n in ancestry for n in (parallel,queryable,immutable))):
            return None
        fn='System.Func'+tick+'2<$0,#bool>'
        expr='System.Linq.Expressions.Expression'+tick+'1<'+fn+'>'
        def group(receiver,predicate):
            return ((1,'#bool',(receiver+'<$0>',)),(1,'#bool',(receiver+'<$0>',predicate)))
        expected={
            'System.Linq.Enumerable':group(enumerable,fn),
            'System.Linq.ParallelEnumerable':group(parallel,fn),
            'System.Linq.Queryable':group(queryable,expr),
            'System.Linq.ImmutableArrayExtensions':(*group(immutable,fn),(1,'#bool',(immutable+'+Builder<$0>',))),
        }
        namespaces=self.grouped_linq_namespaces(invocation,owner,raw,codec)
        candidates=self.framework_extension_candidates('Any',invocation,method,namespaces,expected)
        if not candidates or 'System.Linq.Enumerable' not in candidates:
            return None
        def operator_free(names):
            return all(n not in self.types and (self.external_types[n][0]=='interface' or
                       self.external_types[n][0] in ('class','struct') and len(self.external_types[n])>14 and
                       self.external_types[n][14] is False) for n in names)
        if not operator_free(ancestry):
            return None
        for declaring,receiver in (('System.Linq.ParallelEnumerable',parallel),
                                   ('System.Linq.ImmutableArrayExtensions',immutable)):
            if declaring not in candidates:
                continue
            other=self.grouped_linq_ancestry(receiver)
            if not other or list_name in other or receiver in ancestry or not operator_free(other):
                return None
        if ('System.Linq.Queryable' in candidates and (queryable in self.types or
                self.external_types.get(queryable,(None,))[0]!='interface')):
            return None
        return element
    def string_split_count_parameter(self, invocation, collection, expression, method, owner, raw, codec, aliases):
        """Exact one-char CLR String.Split vector and a framework Count predicate."""
        from csharp_extension_binding import positional_primitive_arguments, primitive_receiver

        call = self.grouped_linq_call(invocation, 'Count', 1, raw, codec)
        split = self.grouped_linq_call(collection, 'Split', 1, raw, codec)
        shape = self.grouped_linq_lambda(expression)
        if not call or call[1] != (expression,) or not split or not shape or not self.string_vector_sequence_conversion():
            return None
        info = self.external_types.get('System.String', ())
        obj = self.external_types.get('System.Object', ())
        if (len(info) <= 47 or not info[47] or info[47].get('SplitCharVector') is not True or
                'Split' not in info[2] or not obj or 'Split' in obj[2] or
                not self.external_extension_safe((owner, 'external::System.Array'), 'Count')):
            return None
        def infer(node):
            return primitive_receiver(node, method, owner, raw, codec, self, aliases)
        if infer(split[0]) != 'string' or positional_primitive_arguments(collection, infer) != ['char']:
            return None
        namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
        candidates = self.framework_count_candidates(invocation, method, namespaces, string_vector_count=True)
        if not candidates or 'System.Linq.Enumerable' not in candidates:
            return None
        # A string[] only reference-converts to its array interfaces, not
        # IQueryable/ParallelQuery. The exact span Count competitors take
        # a string value or another span, not an implicitly typed lambda.
        # Such a lambda has no natural delegate type without a target.
        if ('System.Linq.Queryable' in candidates and
                (self.external_types.get('System.Linq.IQueryable' + chr(96) + '1', (None,))[0] != 'interface' or
                 'System.Linq.IQueryable' + chr(96) + '1' in self.types)):
            return None
        if ('System.Linq.ParallelEnumerable' in candidates and
                (self.external_types.get('System.Linq.ParallelQuery' + chr(96) + '1', (None,))[0] != 'class' or
                 'System.Linq.ParallelQuery' + chr(96) + '1' in self.types)):
            return None
        if 'System.MemoryExtensions' in candidates and any(
                self.external_types.get(name, (None,))[0] != 'struct' or name in self.types
                for name in ('System.Span' + chr(96) + '1', 'System.ReadOnlySpan' + chr(96) + '1')):
            return None
        return owner, '#string'

    def source_list_dictionary_extensions_absent(self, reference, namespaces):
        """Exclude only exact visible unrelated DataTable/DataView receiver groups."""
        from csharp_assembly_types import valid_extension_namespace
        list_name='System.Collections.Generic.List'+chr(96)+'1'
        parts=generic_parts(reference[1]) if reference else None
        ancestry=self.framework_receiver_definitions(reference,'ToDictionary')
        extensions=self.extension_bindings
        if (not parts or parts[0]!='external::'+list_name or len(parts[1])!=1 or
                self.nominal_sequence_element('@'+reference[1],'ToDictionary')!=parts[1][0] or
                not ancestry or not self.source_extension_inventory_complete or not namespaces or
                not extensions or not extensions.global_scope_complete or extensions.static_import):
            return False
        rows=extensions.methods.get('ToDictionary',())
        if 'ToDictionary' in self.source_extension_names and not rows:
            return False
        unrelated={'@external::System.Data.DataTable','@external::System.Data.DataView'}
        for row in rows:
            if not valid_extension_namespace(row[0]):
                return False
            if row[0] not in namespaces:
                continue
            receiver=row[7]
            if (receiver not in unrelated or receiver[11:] in self.types or receiver[11:] in ancestry or
                    self.external_types.get(receiver[11:],(None,))[0]!='class'):
                return False
        return True

    def source_generic_list_one_key_dictionary_parameter(self, invocation, expression, collection, method, owner, raw, codec, aliases):
        """One-key ToDictionary after an independently proved source generic List result."""
        call=self.grouped_linq_call(invocation,'ToDictionary',1,raw,codec)
        if not call or call[1][0]!=expression or collection.type!='invocation_expression':
            return None
        reference=self.generic_source_result_reference(collection,method,owner,raw,codec,aliases)
        parts=generic_parts(reference[1]) if reference else None
        tick=chr(96)
        list_name='System.Collections.Generic.List'+tick+'1'
        enumerable='System.Collections.Generic.IEnumerable'+tick+'1'
        if (not parts or parts[0]!='external::'+list_name or len(parts[1])!=1 or
                self.nominal_sequence_element('@'+reference[1],'ToDictionary')!=parts[1][0]):
            return None
        element=owner,parts[1][0]
        target=self.resolve(element)
        shape=self.grouped_linq_lambda(expression)
        if (not element[1].startswith('global::') or target not in self.classes or
                not self.exact_closed_nominal_slot(owner,element[1]) or not shape or
                not self.grouped_linq_string_member(shape[1],shape[0],element,owner,raw,codec)):
            return None
        ancestry=self.framework_receiver_definitions(reference,'ToDictionary')
        namespaces=self.grouped_linq_namespaces(invocation,owner,raw,codec)
        parallel='System.Linq.ParallelQuery'+tick+'1'
        immutable='System.Collections.Immutable.ImmutableArray'+tick+'1'
        if (not ancestry or enumerable not in ancestry or any(n in ancestry for n in (parallel,immutable)) or
                not self.source_list_dictionary_extensions_absent(reference,namespaces)):
            return None
        def operator_free(names):
            return all(n not in self.types and (self.external_types[n][0]=='interface' or
                       self.external_types[n][0] in ('class','struct') and len(self.external_types[n])>14 and
                       self.external_types[n][14] is False) for n in names)
        if not operator_free(ancestry):
            return None
        dictionary='System.Collections.Generic.Dictionary'+tick+'2'
        comparer='System.Collections.Generic.IEqualityComparer'+tick+'1'
        func='System.Func'+tick+'2'
        def standard(receiver):
            return (
                (2,dictionary+'<$1,$0>',(receiver+'<$0>',func+'<$0,$1>')),
                (2,dictionary+'<$1,$0>',(receiver+'<$0>',func+'<$0,$1>',comparer+'<$1>')),
                (3,dictionary+'<$1,$2>',(receiver+'<$0>',func+'<$0,$1>',func+'<$0,$2>')),
                (3,dictionary+'<$1,$2>',(receiver+'<$0>',func+'<$0,$1>',func+'<$0,$2>',comparer+'<$1>')))
        expected={
            'System.Linq.Enumerable':standard(enumerable),
            'System.Linq.ParallelEnumerable':standard(parallel),
            'System.Linq.ImmutableArrayExtensions':(
                (2,dictionary+'<$0,$1>',(immutable+'<$1>',func+'<$1,$0>')),
                (2,dictionary+'<$0,$1>',(immutable+'<$1>',func+'<$1,$0>',comparer+'<$0>')),
                (3,dictionary+'<$0,$1>',(immutable+'<$2>',func+'<$2,$0>',func+'<$2,$1>')),
                (3,dictionary+'<$0,$1>',(immutable+'<$2>',func+'<$2,$0>',func+'<$2,$1>',comparer+'<$0>'))),
        }
        # Modern Enumerable additionally has exact tuple/KeyValuePair
        # sequence overloads. A List of a source reference class cannot
        # implement IEnumerable of either distinct value-type construction.
        obj=self.external_types.get('System.Object',())
        inventory=obj[29].get('ToDictionary') if len(obj)>29 and isinstance(obj[29],dict) else None
        count=inventory.count('System.Linq|System.Linq.Enumerable') if isinstance(inventory,(list,tuple)) else 0
        if count==8:
            pair='System.Collections.Generic.KeyValuePair'+tick+'2'
            tuple_type='System.ValueTuple'+tick+'2'
            if any(n in self.types or self.external_types.get(n,(None,))[0]!='struct' for n in (pair,tuple_type)):
                return None
            for struct in (pair,tuple_type):
                receiver=enumerable+'<'+struct+'<$0,$1>>'
                expected['System.Linq.Enumerable']+=(
                    (2,dictionary+'<$0,$1>',(receiver,)),
                    (2,dictionary+'<$0,$1>',(receiver,comparer+'<$0>')),)
        elif count!=4:
            return None
        candidates=self.framework_extension_candidates('ToDictionary',invocation,method,namespaces,expected,
                                                          metadata_slot=32,source_dictionary_reference=reference)
        if not candidates or 'System.Linq.Enumerable' not in candidates:
            return None
        for declaring,receiver in (('System.Linq.ParallelEnumerable',parallel),('System.Linq.ImmutableArrayExtensions',immutable)):
            if declaring in candidates:
                other=self.grouped_linq_ancestry(receiver)
                if not other or list_name in other or not operator_free(other):
                    return None
        return element

    def linq_parameter(self, expression, method, owner, raw, codec, aliases):
        """Infer a single selector parameter for a known array or list."""
        argument = expression.parent
        arguments = argument.parent if argument else None
        invocation = arguments.parent if arguments else None
        function = invocation.child_by_field_name('function') if invocation and invocation.type == 'invocation_expression' else None
        if (not argument or argument.type != 'argument' or not arguments or arguments.type != 'argument_list' or
                not function or function.type != 'member_access_expression'):
            return None
        name, collection = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if not name or name.type != 'identifier' or not collection:
            return None
        operation = raw[name.start_byte:name.end_byte].decode(codec)
        if operation == 'Any':
            captured = self.captured_source_tolist_any_parameter(invocation,expression,collection,method,owner,raw,codec,aliases)
            if captured:
                return 'type',captured
        if operation == 'Count' and collection.type == 'invocation_expression':
            split_element = self.string_split_count_parameter(invocation, collection, expression, method, owner, raw, codec, aliases)
            if split_element:
                return 'type', split_element
        if operation == 'ToDictionary':
            direct = self.source_generic_list_one_key_dictionary_parameter(invocation,expression,collection,method,owner,raw,codec,aliases)
            if direct:
                return 'type',direct
        if operation == 'ForEach':
            action = self.concrete_list_property_action_parameter(invocation, method, owner, raw, codec, aliases)
            if action and action[0] == expression:
                return 'type', action[2]
        if operation == 'OrderBy' and collection.type == 'identifier':
            grouped_foreach = self.ordered_group_foreach_parameter(invocation, expression, collection, method, owner, raw, codec, aliases)
            if grouped_foreach:
                return 'type', grouped_foreach
        grouped = self.grouped_linq_parameter_reference(invocation, expression, operation, method, owner, raw, codec, aliases)
        if grouped:
            return 'type', grouped
        if operation == 'Select':
            keyed = self.keyed_property_select_parameter_reference(invocation, expression, collection, method, owner, raw, codec, aliases)
            if keyed:
                return 'type', keyed
            scalar = self.scalar_source_list_select_parameter_reference(invocation, collection, method, owner, raw, codec, aliases)
            if scalar:
                return 'type', scalar
            nested = self.nested_list_select_member_reference(invocation, expression, collection, method, owner, raw, codec, aliases)
            if nested:
                return 'type', nested
            direct = self.direct_list_property_select_reference(invocation, expression, collection, method, owner, raw, codec, aliases)
            if direct:
                return 'type', direct
            scoped = self.scoped_select_after_source_pipeline(invocation, expression, collection, method, owner, raw, codec, aliases)
            if scoped:
                return 'type', scoped
        if operation not in LINQ_OPERATIONS or operation in ('ToList', 'ToArray', 'Cast', 'ToDictionary'):
            return None
        # GroupBy(key, StringComparer) has a single framework key-selector
        # parameter type. Keep older one-argument GroupBy paths unchanged.
        if operation == 'GroupBy' and len(arguments.named_children) == 2:
            selector = self.linq_ordering_selector(invocation, method, owner, raw, codec, aliases)
            if not selector or not selector[1] or selector[0] != expression or not self.linq_operation_available(expression, operation):
                return None
            root = self.declared_linq_collection(collection, method, owner, raw, codec, aliases, operation)
            sequence = self.receiver_reference(root, owner) if root else None
            reference = (sequence[0], sequence[1][:-2]) if sequence and sequence[1].endswith('[]') else None
            return ('type', reference) if reference and self.resolve(reference) and self.linq_group_string_key(selector, reference, owner, raw, codec) else None
        if operation in ('Select', 'GroupBy', 'ToLookup') and self.linq_operation_available(expression, operation):
            selector = (self.linq_ordering_selector(invocation, method, owner, raw, codec, aliases)
                        if operation == 'ToLookup' else (expression, False) if len(arguments.named_children) == 1 else None)
            parameter = expression.child_by_field_name('parameters')
            if selector and selector[0] == expression and parameter and parameter.type == 'implicit_parameter' and not argument.child_by_field_name('name'):
                reference = None
                if collection.type == 'invocation_expression':
                    enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
                    previous = collection.child_by_field_name('function')
                    previous_name = previous.child_by_field_name('name') if previous and previous.type == 'member_access_expression' else None
                    previous_operation = raw[previous_name.start_byte:previous_name.end_byte].decode(codec) if previous_name else ''
                    if (self.external_extension_safe((owner, 'external::' + enumerable), operation) and
                            (previous_operation not in LINQ_ORDERING | LINQ_SECONDARY_ORDERING or
                             self.linq_ordered_interface_safe(owner, operation))):
                        reference = self.linq_foreach_source_element(collection, method, owner, raw, codec, aliases)
                if not reference:
                    root = self.declared_linq_collection(collection, method, owner, raw, codec, aliases, operation)
                    sequence = self.receiver_reference(root, owner) if root else None
                    reference = (sequence[0], sequence[1][:-2]) if sequence and sequence[1].endswith('[]') else None
                if reference and self.resolve(reference) and self.linq_string_ordering_key(selector, reference, owner, raw, codec):
                    return 'type', reference
            if operation == 'ToLookup':
                return None
        if operation == 'ToLookup':
            return None
        selector = None
        if operation in LINQ_ORDERING | LINQ_SECONDARY_ORDERING:
            selector = self.linq_ordering_selector(invocation, method, owner, raw, codec, aliases)
            if not selector or selector[0] != expression:
                return None
        elif len(arguments.named_children) != 1:
            return None
        if operation in LINQ_SECONDARY_ORDERING:
            ordered = 'System.Linq.IOrderedEnumerable' + chr(96) + '1'
            if (collection.type != 'invocation_expression' or not self.linq_operation_available(expression, operation) or
                    not self.linq_ordered_interface_safe(owner, operation)):
                return None
            reference = self.linq_foreach_source_element(collection, method, owner, raw, codec, aliases, required_interface=ordered)
            return ('type', reference) if reference and self.linq_string_ordering_key(selector, reference, owner, raw, codec) else None
        if operation in LINQ_PREDICATES | LINQ_ORDERING:
            if not self.linq_operation_available(expression, operation) or argument.child_by_field_name('name'):
                return None
            if operation in ('First', 'FirstOrDefault') and collection.type == 'invocation_expression':
                namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
                sequence = self.linq_cast_sequence_reference(collection, method, owner, raw, codec, aliases, namespaces)
                element = self.external_cast_predicate_element(sequence)
                if element:
                    tick = chr(96)
                    expected = 1, '$0', ('System.Collections.Generic.IEnumerable' + tick + '1<$0>',
                                         'System.Func' + tick + '2<$0,#bool>')
                    if self.grouped_linq_signature_proof(invocation, sequence, operation, expected, owner, raw, codec,
                                                         external_cast=True):
                        return 'type', element
            if operation == 'Where':
                namespaces = self.grouped_linq_namespaces(invocation, owner, raw, codec)
                element = self.concrete_external_where_element(invocation, method, owner, raw, codec, aliases, namespaces)
                if element:
                    return 'type', element
            root = None
            if collection.type == 'invocation_expression':
                function = collection.child_by_field_name('function')
                name = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
                enumerable = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
                # The preceding verified Where returns IEnumerable<T>, not
                # an array. Use its element only for the next lambda context.
                if (name and name.type == 'identifier' and raw[name.start_byte:name.end_byte].decode(codec) == 'Where' and
                        self.external_extension_safe((owner, 'external::' + enumerable), operation)):
                    element = self.linq_foreach_source_element(collection, method, owner, raw, codec, aliases)
                    if element:
                        root = 'type', (element[0], element[1] + '[]')
            if not root:
                root = self.declared_linq_collection(collection, method, owner, raw, codec, aliases, operation)
        else:
            if collection.type != 'identifier':
                return None
            scope, imported = expression, self.implicit_collections or self.global_linq
            while scope:
                imported = imported or scope.id in self.linq_scopes
                scope = scope.parent
            if not imported:
                return None
            root = self.receiver(collection, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root else None
        if selector and selector[1] and (not reference or not reference[1].endswith('[]') or
                not self.linq_string_ordering_key(selector, (reference[0], reference[1][:-2]), owner, raw, codec)):
            return None
        return ('linq_iteration', (root, owner, operation)) if reference and reference[1].endswith('[]') else None

    def initial_query_source_implicit_member(self, node, method, owner, raw, codec):
        """First from collection evaluates before the query introduces a range variable."""
        if node.type != 'identifier' or method.type != 'method_declaration' or method.has_error or static_scope(method, raw, codec):
            return None
        chain = node
        while chain.parent and chain.parent.type == 'member_access_expression' and chain.parent.child_by_field_name('expression') == chain:
            chain = chain.parent
        clause = chain.parent
        if chain == node or not clause or clause.type != 'from_clause':
            return None
        query = clause.parent
        if not query or query.type != 'query_expression' or query.has_error:
            return None
        clauses = [c for c in query.named_children if c.type != 'comment']
        parts = [c for c in clause.named_children if c.type != 'comment']
        variable = clause.child_by_field_name('name')
        if (not clauses or clauses[0] != clause or not variable or not parts or parts[-1] != chain):
            return None
        current = query.parent
        while current != method:
            if not current or current.type in SCOPED_EXPRESSIONS:
                return None
            current = current.parent
        name = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        scopes = local_scope_ranges(method, raw, codec, excluded_query=query)
        if (scopes is None or name in scopes or self.static_imports(method) or
                not self.declared_value_member(owner, name)):
            return None
        return 'member', (owner, name)

    def implicit_member(self, node, method, owner, raw, codec, shadows):
        if node.type != 'identifier':
            return None
        name = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        current = node.parent
        while current != method:
            if not current:
                return None
            if (current.type == 'accessor_declaration' and name == 'value' and
                    any(c.type in ('set', 'init') for c in current.children)):
                return None
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if (not variable or variable.type != 'identifier' or
                        raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == name):
                    return None
            elif current.type in ('for_statement', 'using_statement', 'catch_clause'):
                if scope_shadows(current, name, raw, codec) is not False:
                    return None
            elif current.type == 'switch_statement':
                names = local_names(current, raw, codec)
                if names is None or name in names:
                    return None
            elif current.type in SCOPED_EXPRESSIONS - {'lambda_expression', 'anonymous_method_expression'}:
                return (self.initial_query_source_implicit_member(node, method, owner, raw, codec)
                        if current.type == 'query_expression' else None)
            current = current.parent
        scoped = anonymous_shadows(node, method, raw, codec)
        outer = enclosing_shadows(method, raw, codec) if method.type == 'local_function_statement' else set()
        if (scoped is None or outer is None or name in scoped or name in outer or
                name in shadows and not disjoint_local_shadow(method, node, name, raw, codec) or
                static_scope(method, raw, codec)):
            return None
        return 'member', (owner, name)

    def chain_receiver(self, node, method, owner, raw, codec, aliases, shadows):
        """Resolve a member chain rooted in this, base, a local or an instance member."""
        tuple_slot = self.named_tuple_item_reference(node, method, owner, raw, codec, aliases)
        if tuple_slot:
            return 'type', tuple_slot
        names, current = [], node
        while current and current.type == 'member_access_expression':
            name = current.child_by_field_name('name')
            if not name or name.type != 'identifier':
                return None
            names.append(raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))
            current = current.child_by_field_name('expression')
        if not current:
            return None
        if current.type in ('this', 'base'):
            root = ('owner' if current.type == 'this' else 'base', owner)
        elif current.type == 'identifier':
            root = self.receiver(current, method, owner, raw, codec, aliases)
            if not root:
                root = self.implicit_member(current, method, owner, raw, codec, shadows)
        elif current.type == 'element_access_expression':
            root = self.element_receiver(current, method, owner, raw, codec, aliases, shadows)
        elif current.type in ('parenthesized_expression', 'cast_expression', 'object_creation_expression'):
            root = self.receiver(current, method, owner, raw, codec, aliases)
        else:
            return None
        return ('chain', (root, tuple(reversed(names)), owner)) if root and names else None

    def element_receiver(self, node, method, owner, raw, codec, aliases, shadows):
        """Resolve one-dimensional source arrays without assuming indexer semantics."""
        subscript = node.child_by_field_name('subscript')
        arguments = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
        if len(arguments) != 1 or arguments[0].type != 'argument' or arguments[0].child_by_field_name('name'):
            return None
        expression = node.child_by_field_name('expression')
        if not expression:
            return None
        root = self.receiver(expression, method, owner, raw, codec, aliases)
        if not root and expression.type == 'identifier':
            root = self.implicit_member(expression, method, owner, raw, codec, shadows)
        elif not root and expression.type == 'member_access_expression':
            root = self.chain_receiver(expression, method, owner, raw, codec, aliases, shadows)
        return ('element', (root, owner)) if root else None

    def instance_member_reference(self, target, name, caller, reference=None, base_access=False):
        pending, seen = [(target, reference)], set()
        while pending:
            level, found, next_level = pending, [], []
            for owner, current in level:
                if not owner or owner in seen:
                    continue
                seen.add(owner)
                key = owner, name
                if key in self.members or key in self.method_returns:
                    if not self.instance_accessible(key, caller, target, base_access=base_access):
                        return None
                    found.append(self.substitute(self.specialize(current, owner), self.members.get(key)))
                    continue
                for base in self.type_bases.get(owner, ()):
                    bound = self.substitute(current, base)
                    parent = self.resolve(bound, base=True)
                    if parent:
                        next_level.append((parent, bound))
            if found:
                return found[0] if len(found) == 1 else None
            pending = next_level
        return None

    def same_name_foreach_static_string_reference(self, invocation, receiver, method, owner, raw, codec, aliases):
        """Exact same-name local/type qualifier and two proved string operands."""
        if (receiver.type != 'identifier' or method.type != 'method_declaration' or
                invocation.has_error or method.has_error or self.static_imports(method)):
            return None
        spelling = raw[receiver.start_byte:receiver.end_byte].decode(codec)
        if not re.fullmatch(r'[A-Za-z_]\w*', spelling) or spelling not in self.simple_type_names:
            return None
        reference = self.reference(receiver, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        if (target not in self.classes or self.type_parameters.get(target) or target in self.base_types or
                target in self.incomplete_type_bases or target in self.external_types or
                not self.unshadowed_qualifier(owner, spelling, require_type_name=False)):
            return None
        function = invocation.child_by_field_name('function')
        member = function.child_by_field_name('name') if function and function.type == 'member_access_expression' else None
        if not member or member.type != 'identifier':
            return None
        name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        # Do not intercept an existing instance or competing method group.
        group = self.callback_parameter_groups.get((target, name), ())
        if (len(group) != 1 or group[0][0] not in ((0, 1), (1, 1)) or
                group[0][1] != (('string',), True)):
            return None
        root = self.receiver(receiver, method, owner, raw, codec, aliases)
        if not root or root[0] != 'type' or self.resolve(root[1]) != target:
            return None
        current, loop, declaration = invocation.parent, None, None
        ranges = local_scope_ranges(method, raw, codec)
        if ranges is None:
            return None
        while current and current != method:
            if current.type in (SCOPED_EXPRESSIONS - {'foreach_statement'}) | {'switch_section', 'labeled_statement'}:
                return None
            if current.type == 'foreach_statement':
                if loop is not None:
                    return None
                loop = current
                item = loop.child_by_field_name('left')
                if not item or item.type != 'identifier' or raw[item.start_byte:item.end_byte].decode(codec) == spelling:
                    return None
            elif current.type == 'for_statement':
                return None
            elif current.type == 'block':
                entry = self.local_declarations(current, raw, codec).get(spelling)
                if entry:
                    if declaration is not None or loop is not None or ranges.get(spelling) != ((current.start_byte, current.end_byte),):
                        return None
                    declaration = entry
            current = current.parent
        if current != method or not loop or not declaration:
            return None
        statement, declared, variables, variable = declaration
        kind = declared.child_by_field_name('type')
        initializers = [c for c in variable.named_children if c != variable.child_by_field_name('name') and c.type != 'comment']
        if (statement.end_byte > invocation.start_byte or len(variables) != 1 or
                any(c.type not in ('variable_declaration', ';', 'comment') for c in statement.children) or
                not kind or kind.type != 'identifier' or raw[kind.start_byte:kind.end_byte].decode(codec) != spelling or
                self.resolve(self.reference(kind, owner, method, raw, codec, aliases)) != target or
                len(initializers) != 1 or initializers[0].type != 'object_creation_expression' or
                self.resolve(self.reference(initializers[0].child_by_field_name('type'), owner, method, raw, codec, aliases)) != target):
            return None
        args = invocation.child_by_field_name('arguments')
        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
        values = [c for c in rows[0].children if c.type != 'comment'] if len(rows) == 1 and rows[0].type == 'argument' else []
        if len(values) != 1 or rows[0].child_by_field_name('name') or values[0].type != 'binary_expression':
            return None
        binary = values[0]
        operator, left, right = (binary.child_by_field_name(name) for name in ('operator', 'left', 'right'))
        if (not operator or operator.type != '+' or not left or left.type != 'member_access_expression' or
                not right or right.type != 'member_access_expression' or
                self.static_source_member_value(left, method, owner, raw, codec, aliases) != 'string'):
            return None
        element, member = right.child_by_field_name('expression'), right.child_by_field_name('name')
        if (not element or element.type != 'identifier' or not member or member.type != 'identifier' or
                raw[element.start_byte:element.end_byte] != raw[item.start_byte:item.end_byte]):
            return None
        element_root = self.receiver(element, method, owner, raw, codec, aliases)
        element_ref = self.receiver_reference(element_root, owner) if element_root and element_root[0] == 'type' else None
        if (not element_ref or self.resolve(element_ref) not in self.classes or
                self.linq_source_member_value(right, method, owner, raw, codec, aliases) != 'string'):
            return None
        return reference

    def static_setter_vector_initializer_reference(self, invocation, receiver, method, owner, raw, codec, aliases):
        """Exact static source call in a same-type local initialized from byte[] setter value."""
        if (method.type != 'property_declaration' or invocation.has_error or method.has_error or
                receiver.type != 'identifier' or self.static_imports(method) or
                self.value_type(method.child_by_field_name('type'), raw, codec, owner, method, aliases) != 'byte[]'):
            return None
        args = invocation.child_by_field_name('arguments')
        rows = [row for row in args.named_children if row.type != 'comment'] if args else []
        values = [child for child in rows[0].children if child.type != 'comment'] if len(rows) == 1 else []
        if (len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name') or
                len(values) != 1 or values[0].type != 'identifier' or raw[values[0].start_byte:values[0].end_byte].decode(codec) != 'value'):
            return None
        variable = invocation.parent
        declaration = variable.parent if variable and variable.type == 'variable_declarator' else None
        if (not declaration or declaration.type != 'variable_declaration' or
                len([child for child in declaration.named_children if child.type == 'variable_declarator']) != 1 or
                declaration.parent.type != 'local_declaration_statement'):
            return None
        kind = declaration.child_by_field_name('type')
        reference = self.reference(receiver, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        if (not kind or kind.type != 'identifier' or not target or target not in self.classes or
                self.type_parameters.get(target) or target in self.external_types or
                self.resolve(self.reference(kind, owner, method, raw, codec, aliases)) != target):
            return None
        spelling = raw[receiver.start_byte:receiver.end_byte].decode(codec)
        if (not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', spelling) or
                raw[kind.start_byte:kind.end_byte].decode(codec) != spelling or
                not self.unshadowed_qualifier(owner, spelling, require_type_name=False)):
            return None
        locals_, scoped = local_names(method, raw, codec), anonymous_shadows(receiver, method, raw, codec)
        if locals_ is None or scoped is None or spelling in locals_ | scoped or 'value' in locals_ | scoped:
            return None
        current, setter = invocation.parent, False
        while current and current != method:
            if current.type in SCOPED_EXPRESSIONS | {'for_statement', 'foreach_statement', 'using_statement', 'catch_clause', 'switch_section'}:
                return None
            if current.type == 'accessor_declaration':
                setter = any(child.type in ('set', 'init') for child in current.children)
            current = current.parent
        if current != method or not setter:
            return None
        pending = [method]
        while pending:
            item = pending.pop()
            pending.extend(item.named_children)
            if item.type not in ('identifier', 'implicit_parameter') or raw[item.start_byte:item.end_byte].decode(codec).removeprefix('@') != spelling:
                continue
            parent = item.parent
            if item.type != 'identifier' or raw[item.start_byte:item.end_byte].decode(codec) != spelling:
                return None
            if parent.type == 'member_access_expression' and item in (
                    parent.child_by_field_name('name'), parent.child_by_field_name('expression')):
                continue
            if (parent.type not in ('variable_declaration', 'object_creation_expression', 'parameter') or
                    parent.child_by_field_name('type') != item or
                    self.resolve(self.reference(item, owner, method, raw, codec, aliases)) != target):
                return None
        return reference

    def static_external_image_from_stream_result(self, node, method, owner, raw, codec, aliases):
        """Exact Image.FromStream(Stream) on a statically proved CLR stream."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, args = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        qualifier = function.child_by_field_name('expression') if function and function.type == 'member_access_expression' else None
        member = function.child_by_field_name('name') if qualifier else None
        if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'FromStream' or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration')):
            return None
        rows = [row for row in args.named_children if row.type != 'comment'] if args else []
        operands = [child for child in rows[0].children if child.type != 'comment'] if len(rows) == 1 else []
        if (len(rows) != 1 or rows[0].type != 'argument' or rows[0].child_by_field_name('name') or
                len(operands) != 1 or operands[0].type != 'identifier'):
            return None
        name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        locals_, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if (locals_ is None or scoped is None or name in locals_ or name in scoped or
                method.type == 'property_declaration' and name == 'value' or
                self.receiver(qualifier, method, owner, raw, codec, aliases) or
                not self.unshadowed_qualifier(owner, name, require_type_name=False)):
            return None
        image, stream, memory = 'System.Drawing.Image', 'System.IO.Stream', 'System.IO.MemoryStream'
        info = self.external_types.get(image)
        if (self.value_type(qualifier, raw, codec, owner, method, aliases) != '@external::' + image or
                image in self.types or not info or info[0] != 'class' or 'FromStream' not in info[2] or
                len(info) <= 43 or info[43].get('FromStream') != 'stream_image'):
            return None
        root = self.receiver(operands[0], method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root and root[0] == 'type' else None
        if not reference or reference[1] not in ('external::' + stream, 'external::' + memory):
            return None
        if stream in self.types or self.external_types.get(stream, (None,))[0] != 'class':
            return None
        if reference[1] == 'external::' + memory:
            actual = self.external_types.get(memory)
            if memory in self.types or not actual or actual[0] != 'class' or actual[1][:1] != (stream,):
                return None
        return owner, 'external::' + image

    def static_external_nominal_method_result(self, node, method, owner, raw, codec, aliases):
        """A public zero-argument Guid.NewGuid call with a proved type qualifier."""
        if not node or node.type != 'invocation_expression' or node.has_error:
            return None
        function, arguments = node.child_by_field_name('function'), node.child_by_field_name('arguments')
        if not function or function.type != 'member_access_expression' or not arguments or any(
                c.type != 'comment' for c in arguments.named_children):
            return None
        qualifier, member = function.child_by_field_name('expression'), function.child_by_field_name('name')
        if (not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier' or
                raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@') != 'NewGuid'):
            return None
        name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        locals_, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if (locals_ is None or scoped is None or name in locals_ or name in scoped or
                method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration') or
                method.type == 'property_declaration' and name == 'value' or
                self.receiver(qualifier, method, owner, raw, codec, aliases) or
                not self.unshadowed_qualifier(owner, name, require_type_name=False)):
            return None
        value = self.value_type(qualifier, raw, codec, owner, method, aliases)
        info = self.external_types.get('System.Guid')
        if (value != '@external::System.Guid' or 'System.Guid' in self.types or
                not info or info[0] != 'struct' or 'NewGuid' not in info[2] or len(info) <= 23 or
                not info[23] or info[23].get('NewGuid') != value):
            return None
        return owner, value[1:]

    def static_external_member_value(self, node, method, owner, raw, codec, aliases, allow_direct_field=False):
        """Prove a direct public static external nominal field/getter on a type qualifier."""
        if node.type != 'member_access_expression':
            return None
        qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
            return None
        name = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
        locals_, scoped = local_names(method, raw, codec), anonymous_shadows(qualifier, method, raw, codec)
        if (locals_ is None or scoped is None or name in locals_ or name in scoped or
                (method.type not in ('method_declaration', 'constructor_declaration', 'property_declaration') and
                 not (allow_direct_field and method.type == 'variable_declarator')) or
                not self.unshadowed_qualifier(owner, name, require_type_name=False)):
            return None
        reference = self.reference(qualifier, owner, method, raw, codec, aliases)
        if not reference or not reference[1].startswith('external::'):
            return None
        typename = reference[1][10:]
        info = self.external_types.get(typename)
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        if (not info or typename in self.types or info[0] not in ('class', 'struct') or len(info) <= 21
                or spelling not in info[2] or not info[21]):
            return None
        value = info[21].get(spelling)
        if (not value or not value.startswith('@external::') or value[11:] in self.types or
                self.external_types.get(value[11:], (None,))[0] not in ('class', 'struct', 'interface')):
            return None
        return value

    def static_external_argument_value(self, node, method, owner, raw, codec, aliases):
        """Use a verified static nominal getter as its intrinsic scalar argument."""
        value = self.static_external_member_value(node, method, owner, raw, codec, aliases)
        if value == '@external::System.String':
            info = self.external_types.get('System.String')
            if (info and info[0] == 'class' and info[1][:1] == ('System.Object',) and
                    'System.String' not in self.types):
                return 'string'
        return value

    def static_source_member_value(self, node, method, owner, raw, codec, aliases):
        """Read a static source scalar via a proven unshadowed type qualifier."""
        if node.type != 'member_access_expression':
            return None
        expression, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not expression or not member or member.type != 'identifier':
            return None
        root = expression
        while root and root.type == 'member_access_expression':
            part = root.child_by_field_name('name')
            if not part or part.type != 'identifier':
                return None
            root = root.child_by_field_name('expression')
        if not root or root.type != 'identifier':
            return None
        name = raw[root.start_byte:root.end_byte].decode(codec).removeprefix('@')
        locals_ = local_names(method, raw, codec)
        scoped = anonymous_shadows(root, method, raw, codec)
        outer = enclosing_shadows(method, raw, codec) if method.type == 'local_function_statement' else set()
        if (locals_ is None or scoped is None or outer is None or name in scoped or name in outer or
                name in locals_ and not disjoint_local_shadow(method, root, name, raw, codec) or
                method.type in ('property_declaration', 'indexer_declaration') and name == 'value' or
                not self.unshadowed_qualifier(owner, name, require_type_name=False)):
            return None
        reference = self.reference(expression, owner, method, raw, codec, aliases)
        target = self.resolve(reference)
        spelling = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
        return self.scalar_member(target, spelling, owner, True, reference) if target else None

    def static_chain_reference(self, reference, names, caller):
        target = self.resolve(reference)
        if not target or not names:
            return None
        key = target, names[0]
        if key not in self.static_readable or target != caller and key not in self.assembly_static_readable:
            return None
        current = self.static_member_types.get(key)
        for name in names[1:]:
            current = self.instance_member_reference(self.resolve(current), name, caller, current)
            if not current:
                return None
        return current

    def receiver_reference(self, receiver, owner):
        kind, value = receiver
        if kind in ('type', 'source_tuple_item'):
            return value
        if kind == 'linq_iteration':
            root, caller, operation = value
            reference = self.receiver_reference(root, caller)
            pair = 'external::System.Collections.Generic.KeyValuePair' + chr(96) + '2<'
            if (operation in LINQ_PREDICATES | LINQ_ORDERING and operation not in self.linq_methods and
                    reference and reference[1].startswith(pair) and reference[1].endswith('>[]')):
                return reference[0], reference[1][:-2]
            return None
        if kind == 'call_result':
            owner, name, explicit_this, static_context, count = value
            entry = (self.inherited_call_return(owner, name) if owner in self.base_types else
                     self.method_returns.get((owner, name)))
            if not entry:
                return None
            reference, static, bounds = entry
            if explicit_this and static or static_context and not static or not bounds[0] <= count <= bounds[1]:
                return None
            return reference
        if kind == 'member':
            target, name = value
            return self.instance_member_reference(target, name, owner)
        if kind == 'chain':
            root, names, caller = value
            target = self.resolve_receiver(root)
            reference = self.receiver_reference(root, caller)
            for i, name in enumerate(names):
                reference = self.instance_member_reference(target, name, caller, reference,
                                                           base_access=i == 0 and root[0] == 'base')
                target = self.resolve(reference)
            return reference
        if kind in ('element', 'iteration'):
            root, caller = value
            reference = self.receiver_reference(root, caller)
            if reference and reference[1].endswith(('[]', '[key]')):
                suffix = '[]' if reference[1].endswith('[]') else '[key]'
                return reference[0], reference[1][:-len(suffix)]
        return None

    def resolve_receiver(self, receiver):
        if not receiver:
            return None
        kind, value = receiver
        if kind == 'nested_open_member':
            return None  # Declaration-only identity is handled by the access pass.
        if kind == 'base':
            target = self.resolve(self.bases.get(value), base=True)
            return target if target in self.classes else None
        if kind == 'owner':
            return value
        if kind == 'call_result':
            return self.resolve(self.receiver_reference(receiver, value[0]))
        if kind == 'element':
            root, owner = value
            reference = self.receiver_reference(root, owner)
            if not reference or not reference[1].endswith(('[]', '[key]')):
                return None
            suffix = '[]' if reference[1].endswith('[]') else '[key]'
            return self.resolve((reference[0], reference[1][:-len(suffix)]))
        if kind == 'iteration':
            root, owner = value
            reference = self.receiver_reference(root, owner)
            if not reference or not reference[1].endswith('[]'):
                return None
            return self.resolve((reference[0], reference[1][:-2]))
        if kind == 'linq_iteration':
            root, owner, operation = value
            if operation in self.linq_methods:
                return None
            return self.resolve_receiver(('iteration', (root, owner)))
        if kind == 'chain':
            return self.resolve(self.receiver_reference(receiver, value[2]))
        if kind == 'member':
            return self.resolve(self.receiver_reference(receiver, value[0]))
        return self.resolve(value)
