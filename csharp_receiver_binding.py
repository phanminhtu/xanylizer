"""Conservative source-type candidates for explicit C# receivers."""
import re
from functools import lru_cache, wraps

GLOBAL_TYPE = re.compile(r'global::([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\Z')
SIMPLE_TYPE = re.compile(r'[A-Za-z_]\w*\Z')
SCOPED_EXPRESSIONS = {
    'lambda_expression', 'anonymous_method_expression', 'local_function_statement',
    'for_statement', 'foreach_statement', 'using_statement', 'catch_clause', 'switch_statement',
    'query_expression', 'declaration_expression', 'declaration_pattern',
}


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


@scope_cache
def local_names(method, raw, codec):
    """Collect names that can shadow an instance member anywhere in the body."""
    names, pending = set(), [method]
    while pending:
        node = pending.pop()
        if node != method and node.type in ('lambda_expression', 'anonymous_method_expression'):
            continue
        if node.type == 'implicit_parameter':
            names.add(raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@'))
            continue
        if node.type in ('query_expression', 'recursive_pattern', 'var_pattern',
                         'tuple_pattern', 'single_variable_designation'):
            # Complex scopes can introduce names in several syntax forms.
            # Treat every identifier in the scope as a possible shadow.
            scoped = [node]
            while scoped:
                part = scoped.pop()
                if part.type in ('identifier', 'implicit_parameter'):
                    names.add(raw[part.start_byte:part.end_byte].decode(codec).removeprefix('@'))
                scoped.extend(part.named_children)
            continue
        if node.type in ('parameter', 'variable_declarator', 'type_parameter', 'catch_declaration',
                         'declaration_expression', 'declaration_pattern', 'local_function_statement',
                         'foreach_statement'):
            name = node.child_by_field_name('left' if node.type == 'foreach_statement' else 'name')
            if node.type == 'foreach_statement' and (not name or name.type != 'identifier'):
                return None
            if name:
                names.add(raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@'))
        if node != method and node.type == 'local_function_statement':
            continue
        pending.extend(node.named_children)
    return names


def anonymous_shadows(node, method, raw, codec):
    """Collect declarations in the anonymous functions enclosing this expression."""
    names, current = set(), node.parent
    while current and current != method:
        if current.type in ('lambda_expression', 'anonymous_method_expression'):
            scoped = local_names(current, raw, codec)
            if scoped is None:
                return None
            names.update(scoped)
        current = current.parent
    return names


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
                            'property_declaration'):
            scoped = local_names(current, raw, codec)
            if scoped is None:
                return None
            names.update(scoped)
            if current.type == 'property_declaration':
                names.add('value')
        current = current.parent
    return names


def static_scope(method, raw, codec):
    current = method
    while current and current.type not in ('class_declaration', 'struct_declaration',
                                           'record_declaration', 'interface_declaration'):
        if current.type in ('method_declaration', 'constructor_declaration', 'local_function_statement',
                            'property_declaration') and any(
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
    for function in (possible_shadows, local_names, enclosing_shadows):
        function.cache_clear()


class ReceiverBindings:
    def __init__(self, types, implicit_collections=False):
        self.types = set(types)
        self.block_locals = {}
        self.qualified_types = {}
        for name in self.types:
            if '`' not in name and not name.startswith('file:'):
                self.qualified_types.setdefault(name.replace('+', '.'), set()).add(name)
        self.simple_type_names = {name.rsplit('.', 1)[-1].rsplit('+', 1)[-1].split('`')[0] for name in self.types}
        self.nested_names = {(name.rsplit('+', 1)[0], name.rsplit('+', 1)[1].split('`')[0])
                             for name in self.types if '+' in name}
        self.accessible_nested = set()
        self.members = {}
        self.method_returns = {}
        self.public_members = set()
        self.instance_members = set()
        self.writable_members = set()
        self.public_writable_members = set()
        self.static_readable = set()
        self.static_writable = set()
        self.public_static_readable = set()
        self.public_static_writable = set()
        self.base_types = set()
        self.classes = set()
        self.bases = {}
        self.global_aliases = {}
        self.global_static_import = False
        self.static_scopes = {}
        self.kinds = {}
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
                if re.fullmatch(r'global\s+using\s+(?:global::)?System\.Collections\.Generic\s*;', spelling):
                    self.global_collections = True
                if re.fullmatch(r'global\s+using\s+(?:global::)?System\.Linq\s*;', spelling):
                    self.global_linq = True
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

    def aliases(self, tree, raw, codec):
        aliases, pending = {}, [tree.root_node]
        self.block_locals = {}
        self.collection_scopes = set()
        self.linq_scopes = set()
        self.static_scopes = {}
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
                    value = 'global::' + (namespace + '.' if namespace else '') + value
                local = aliases.setdefault(scope.id, {})
                local[name] = value if name not in local else None
                if re.match(r'global\s+using\b', spelling):
                    self.global_aliases[name] = value if name not in self.global_aliases else None
        return aliases

    def static_imports(self, node):
        if self.global_static_import:
            return ()
        imports = []
        while node:
            imports.extend(self.static_scopes.get(node.id, ()))
            node = node.parent
        return tuple(imports)

    def reference(self, node, owner, context, raw, codec, aliases):
        if node and node.type in ('generic_name', 'qualified_name'):
            name = node if node.type == 'generic_name' else node.child_by_field_name('name')
            if name and name.type == 'generic_name':
                identifier = next((c for c in name.named_children if c.type == 'identifier'), None)
                arguments = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
                spelling = raw[identifier.start_byte:identifier.end_byte].decode(codec) if identifier else ''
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
            return (reference[0], reference[1] + '[]') if reference else None
        if not node or node.type not in ('identifier', 'qualified_name', 'alias_qualified_name', 'member_access_expression'):
            return None
        spelling = raw[node.start_byte:node.end_byte].decode(codec)
        if GLOBAL_TYPE.fullmatch(spelling):
            return owner, spelling
        qualified = re.fullmatch(r'([A-Za-z_]\w*)(?:::|\.)([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)', spelling)
        if not (SIMPLE_TYPE.fullmatch(spelling) or qualified) or '\x60' in owner:
            return None
        current = context
        alias_name = qualified[1] if qualified else spelling
        alias = None
        while current:
            if any(c.type == 'type_parameter_list' for c in current.named_children):
                return None
            if alias is None and alias_name in aliases.get(current.id, {}):
                alias = (aliases[current.id][alias_name],)
            current = current.parent
        if alias is not None:
            return (owner, alias[0] + ('.' + qualified[2] if qualified else '')) if alias[0] else None
        return owner, spelling

    def resolve(self, reference, base=False):
        if not reference:
            return None
        owner, spelling = reference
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
                            return self.visible_type(matches)
                    return None
                for part in qualified[2].split('.'):
                    target = target + '+' + part if target else None
                    if target not in self.accessible_nested:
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
            return self.visible_type(self.qualified_types.get(absolute.group(1), set()))
        else:
            scope = owner
            while scope:
                nested = scope + '+' + spelling
                if nested in self.types:
                    return nested
                if scope in self.base_types and not base:
                    current, seen = scope, set()
                    while current in self.base_types:
                        if current in seen or (current, spelling) in self.nested_names:
                            return None
                        seen.add(current)
                        parent = self.resolve(self.bases.get(current), base=True)
                        if not parent:
                            return None
                        current = parent
                        if self.kinds.get(current) == 'interface':
                            break
                    if (current, spelling) in self.nested_names:
                        return None
                if (scope, spelling) in self.nested_names:
                    return None
                if '+' not in scope:
                    break
                scope = scope.rsplit('+', 1)[0]
            namespace = scope.rpartition('.')[0]
            target = (namespace + '.' if namespace else '') + spelling
        return target if target in self.types and '\x60' not in target and '+' not in target and not target.startswith('file:') else None

    def visible_type(self, matches):
        if len(matches) != 1:
            return None
        target = next(iter(matches))
        current = target
        while '+' in current:
            if current not in self.accessible_nested:
                return None
            current = current.rsplit('+', 1)[0]
        return target

    def add_member(self, owner, name, reference, public=False, readable_instance=False,
                   writable_instance=False, public_writable=False, static=False,
                   readable=False, writable=False, public_write=False):
        key = owner, name
        self.members[key] = reference if key not in self.members else None
        if public:
            self.public_members.add(key)
        if readable_instance:
            self.instance_members.add(key)
        if writable_instance:
            self.writable_members.add(key)
        if public_writable:
            self.public_writable_members.add(key)
        if static:
            if readable:
                self.static_readable.add(key)
                if public:
                    self.public_static_readable.add(key)
            if writable:
                self.static_writable.add(key)
                if public_write:
                    self.public_static_writable.add(key)

    def add_type(self, owner, kind, base_list, reference, modifiers=()):
        self.kinds[owner] = kind
        if '+' in owner and ('public' in modifiers or 'internal' in modifiers) and 'private' not in modifiers:
            self.accessible_nested.add(owner)
        if kind == 'class':
            self.classes.add(owner)
            if base_list:
                self.base_types.add(owner)
                self.bases[owner] = reference if owner not in self.bases else None
        elif base_list:
            self.base_types.add(owner)

    def add_method_return(self, owner, name, reference, static, supported):
        key = owner, name
        self.method_returns[key] = (reference, static) if supported and key not in self.method_returns else None

    def method_owner(self, owner, name, methods, nonmethods, mode):
        """Find one declaring type only when the whole source hierarchy is known."""
        chain, seen = [], set()
        current = owner
        while current:
            if current in seen or current not in self.kinds:
                return None
            seen.add(current)
            chain.append(current)
            if current not in self.base_types:
                break
            if current not in self.classes:
                return None
            base = self.resolve(self.bases.get(current), base=True)
            if not base:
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
            if (current, name) in nonmethods:
                return None
            if (current, name) in methods:
                found.append(current)
        # Overload sets spanning multiple types require full C# member lookup.
        return found[0] if len(found) == 1 else None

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

    def receiver(self, node, method, owner, raw, codec, aliases):
        def text(n):
            return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n else ''

        if node.type == 'member_access_expression':
            instance, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
            if instance and instance.type == 'this' and name and name.type == 'identifier':
                return 'member', (owner, text(name))
            return None
        if node.type != 'identifier':
            return None

        name = text(node)
        blocks, current = [], node
        while current != method:
            current = current.parent
            if not current:
                return None
            if current.type in ('lambda_expression', 'anonymous_method_expression'):
                parameters = current.child_by_field_name('parameters')
                if parameters and parameters.type == 'implicit_parameter' and text(parameters) == name:
                    return self.linq_parameter(current, method, owner, raw, codec, aliases)
                for parameter in parameters.named_children if parameters and parameters.type == 'parameter_list' else ():
                    if parameter.type == 'parameter' and text(parameter.child_by_field_name('name')) == name:
                        ref = self.reference(parameter.child_by_field_name('type'), owner, method, raw, codec, aliases)
                        return ('type', ref) if ref else None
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
                    root = self.receiver(collection, method, owner, raw, codec, aliases)
                    if not root and collection.type == 'identifier':
                        names = local_names(method, raw, codec)
                        if names is not None:
                            root = self.implicit_member(collection, method, owner, raw, codec, names)
                    return ('iteration', (root, owner)) if root else None
            elif current.type in ('for_statement', 'using_statement', 'catch_clause'):
                if scope_shadows(current, name, raw, codec) is not False:
                    return None
            elif current.type in SCOPED_EXPRESSIONS:
                return None
            if current.type == 'block':
                blocks.append(current)
        for block in blocks:
            entry = self.local_declarations(block, raw, codec).get(name)
            if not entry:
                continue
            statement, declaration, variables, variable = entry
            if (statement.end_byte > node.start_byte or
                    any(c.type == 'modifier' for c in statement.named_children) or
                    any(c.type not in ('variable_declaration', ';') for c in statement.children)):
                return None
            type_node = declaration.child_by_field_name('type')
            if type_node.type == 'implicit_type':
                if (len(variables) != 1 or self.global_var_alias or 'var' in self.simple_type_names or
                        any('var' in scope for scope in aliases.values())):
                    return None
                initializer = next((c for c in variable.named_children
                                    if c.type not in ('identifier', 'comment')), None)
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
                if initializer and initializer.type == 'invocation_expression':
                    arguments = initializer.child_by_field_name('arguments')
                    function = initializer.child_by_field_name('function')
                    if (method.type not in ('method_declaration', 'constructor_declaration') or
                            not arguments or any(c.type != 'comment' for c in arguments.named_children) or
                            not function):
                        return None
                    explicit_this = function.type == 'member_access_expression'
                    if explicit_this:
                        receiver = function.child_by_field_name('expression')
                        function = function.child_by_field_name('name')
                        if not receiver or receiver.type != 'this':
                            return None
                    if not function or function.type != 'identifier':
                        return None
                    spelling = text(function)
                    scoped = anonymous_shadows(initializer, method, raw, codec)
                    if scoped is None or spelling in scoped or (
                            not explicit_this and spelling in possible_shadows(method, raw, codec)):
                        return None
                    return ('call_result', (owner, spelling, explicit_this, static_scope(method, raw, codec)))
                if not initializer or initializer.type not in ('object_creation_expression', 'cast_expression'):
                    return None
                type_node = initializer.child_by_field_name('type')
            ref = self.reference(type_node, owner, method, raw, codec, aliases)
            return ('type', ref) if ref else None

        parameters = method.child_by_field_name('parameters')
        if not parameters:
            return None
        matches = [p for p in parameters.named_children if p.type == 'parameter' and
                   text(p.child_by_field_name('name')) == name]
        if len(matches) != 1:
            return None
        ref = self.reference(matches[0].child_by_field_name('type'), owner, method, raw, codec, aliases)
        return ('type', ref) if ref else None

    def linq_parameter(self, expression, method, owner, raw, codec, aliases):
        """Infer a single selector parameter for a known array or list."""
        argument = expression.parent
        arguments = argument.parent if argument else None
        invocation = arguments.parent if arguments else None
        function = invocation.child_by_field_name('function') if invocation and invocation.type == 'invocation_expression' else None
        if (not argument or argument.type != 'argument' or not arguments or arguments.type != 'argument_list' or
                len(arguments.named_children) != 1 or not function or function.type != 'member_access_expression'):
            return None
        name, collection = function.child_by_field_name('name'), function.child_by_field_name('expression')
        if not name or name.type != 'identifier' or not collection or collection.type != 'identifier':
            return None
        operation = raw[name.start_byte:name.end_byte].decode(codec)
        if operation not in ('Select', 'GroupBy'):
            return None
        scope, imported = expression, self.implicit_collections or self.global_linq
        while scope:
            imported = imported or scope.id in self.linq_scopes
            scope = scope.parent
        if not imported:
            return None
        root = self.receiver(collection, method, owner, raw, codec, aliases)
        reference = self.receiver_reference(root, owner) if root else None
        return ('linq_iteration', (root, owner, operation)) if reference and reference[1].endswith('[]') else None

    def implicit_member(self, node, method, owner, raw, codec, shadows):
        if node.type != 'identifier':
            return None
        name = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
        current = node.parent
        while current != method:
            if not current:
                return None
            if current.type == 'foreach_statement':
                variable = current.child_by_field_name('left')
                if (not variable or variable.type != 'identifier' or
                        raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@') == name):
                    return None
            elif current.type in ('for_statement', 'using_statement', 'catch_clause'):
                if scope_shadows(current, name, raw, codec) is not False:
                    return None
            elif current.type in SCOPED_EXPRESSIONS - {'lambda_expression', 'anonymous_method_expression'}:
                return None
            current = current.parent
        scoped = anonymous_shadows(node, method, raw, codec)
        outer = enclosing_shadows(method, raw, codec) if method.type == 'local_function_statement' else set()
        if (scoped is None or outer is None or name in scoped or name in outer or name in shadows or
                static_scope(method, raw, codec)):
            return None
        return 'member', (owner, name)

    def chain_receiver(self, node, method, owner, raw, codec, aliases, shadows):
        """Resolve a member chain rooted in this, base, a local or an instance member."""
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

    def receiver_reference(self, receiver, owner):
        kind, value = receiver
        if kind == 'type':
            return value
        if kind == 'member':
            return self.members.get(value) if value in self.instance_members else None
        if kind == 'chain':
            root, names, _ = value
            target = self.resolve_receiver(root)
            for i, name in enumerate(names):
                key = target, name
                if not target or key not in self.instance_members or target != owner and key not in self.public_members:
                    return None
                reference = self.members.get(key)
                if i == len(names) - 1:
                    return reference
                target = self.resolve(reference)
        return None

    def resolve_receiver(self, receiver):
        if not receiver:
            return None
        kind, value = receiver
        if kind == 'base':
            target = self.resolve(self.bases.get(value), base=True)
            return target if target in self.classes else None
        if kind == 'owner':
            return value
        if kind == 'call_result':
            owner, name, explicit_this, static_context = value
            entry = self.method_returns.get((owner, name))
            if not entry or owner in self.base_types:
                return None
            reference, static = entry
            if explicit_this and static or static_context and not static:
                return None
            return self.resolve(reference)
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
            root, names, owner = value
            target = self.resolve_receiver(root)
            for name in names:
                key = target, name
                if not target or (target != owner and key not in self.public_members):
                    return None
                target = self.resolve(self.members.get(key))
            return target
        return self.resolve(self.members.get(value) if kind == 'member' else value)
