"""Optional source-class bridge for exact external property lookup.

The source declaration prepass records complete ordinary direct names
(including unsupported, private, static, and hidden declarations). Only a
lexically proved this/base/source declaration or direct source member can enter the
bridge. It returns the first external class; the CLR hierarchy/catalog
resolver must independently prove the exact external property.
"""
import re

from csharp_receiver_binding import local_names, local_scope_ranges, static_scope
from csharp_external_property_binding import METHOD_KINDS, SCOPE_BLOCKERS, spelling


NAMED = frozenset(('method_declaration', 'property_declaration', 'event_declaration',
                   'class_declaration', 'struct_declaration', 'record_declaration',
                   'interface_declaration', 'enum_declaration', 'delegate_declaration'))
IGNORABLE = frozenset(('comment', 'documentation_comment', 'preproc_region', 'preproc_endregion',
                       'constructor_declaration', 'destructor_declaration',
                       'operator_declaration', 'conversion_operator_declaration'))


def record_source_class_inventory(bindings, owner, node, raw, codec):
    """Record every partial declaration; one unsupported part poisons absence."""
    inventory = getattr(bindings, 'external_source_class_names', None)
    if inventory is None:
        bindings.external_source_class_names = inventory = {}
    if owner in inventory and inventory[owner] is None:
        return
    body = node.child_by_field_name('body')
    if (node.type != 'class_declaration' or node.has_error or not body or
            body.type != 'declaration_list' or
            any(child.type == 'parameter_list' for child in node.named_children)):
        inventory[owner] = None
        return
    names = set(inventory.get(owner, ()))
    for child in body.named_children:
        if child.has_error:
            inventory[owner] = None
            return
        if child.type in IGNORABLE:
            continue
        if child.type in NAMED:
            nodes = [child.child_by_field_name('name')]
        elif child.type in ('field_declaration', 'event_field_declaration'):
            declaration = next((n for n in child.named_children if n.type == 'variable_declaration'), None)
            nodes = [n.child_by_field_name('name') for n in declaration.named_children
                     if n.type == 'variable_declarator'] if declaration else []
        elif child.type == 'indexer_declaration':
            # Ordinary indexer is not referable by a property name, but
            # conservatively exclude Item; attributed custom names are opaque.
            if any(n.type == 'attribute_list' for n in child.named_children):
                inventory[owner] = None
                return
            names.add('Item')
            continue
        else:
            inventory[owner] = None
            return
        if not nodes or any(n is None or n.type != 'identifier' for n in nodes):
            inventory[owner] = None
            return
        values = [spelling(n, raw, codec) for n in nodes]
        # Escaped Unicode or unsupported identifier spellings can denote
        # an apparently absent ordinary name. Poison the declaration
        # rather than trust raw spelling as a complete C# name inventory.
        if any(not value or not re.fullmatch(r'[^\W\d]\w*', value) for value in values):
            inventory[owner] = None
            return
        names.update(values)
    inventory[owner] = frozenset(names)


def ordinary_source_loop_receiver(loop, receiver, raw, codec, allow_foreach_header=False):
    """Reuse exact nonshadowing loop body / ordinary foreach header guards."""
    from csharp_external_property_binding import ordinary_outer_loop_receiver
    if ordinary_outer_loop_receiver(loop,receiver,raw,codec):
        return True
    if allow_foreach_header and loop.type == 'foreach_statement' and receiver.type == 'identifier':
        from csharp_external_using_receiver import ordinary_foreach_collection
        return ordinary_foreach_collection(loop,receiver,spelling(receiver,raw,codec),raw,codec)
    return False


def source_external_property_owner(receiver, method, owner, raw, codec, bindings, aliases, name, implicit_this=False, allow_inferred=True, type_only=False, return_declared_value=False, allow_outer_loop=False, allow_foreach_header=False):
    inventory = getattr(bindings, 'external_source_class_names', None)
    if (not inventory or not receiver or receiver.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS or not isinstance(name, str) or not name):
        return None
    element=None
    current, blocks = receiver.parent, []
    while current and current != method:
        if current.type in SCOPE_BLOCKERS:
            if current.type=='foreach_statement' and not implicit_this and receiver.type=='identifier':
                from csharp_external_foreach_receiver import exact_explicit_foreach_value, exact_foreach_value
                element=exact_explicit_foreach_value(receiver,method,owner,raw,codec,bindings,aliases)
                if not element and allow_inferred:
                    element=exact_foreach_value(receiver,method,owner,raw,codec,bindings,aliases)
                if not element:
                    if not allow_outer_loop:
                        return None
                    if not ordinary_source_loop_receiver(current,receiver,raw,codec,allow_foreach_header):
                        return None
            elif allow_outer_loop:
                if not ordinary_source_loop_receiver(current,receiver,raw,codec,allow_foreach_header):
                    return None
            else:
                return None
        if current.type == 'block':
            blocks.append(current)
        current = current.parent
    if current != method:
        return None

    def safe_source_class(target):
        return bool(target in bindings.classes and target in inventory and inventory[target] is not None and
                    target not in bindings.external_types and target not in bindings.incomplete_type_bases and
                    not bindings.type_parameters.get(target) and not target.startswith('file:') and
                    not any(c in target for c in ('<','!','~','?',chr(96))))

    def exact_source_type(kind):
        if not kind or kind.type not in ('identifier', 'qualified_name', 'alias_qualified_name'):
            return None
        value = bindings.value_type(kind, raw, codec, owner, method, aliases)
        if not value or not value.startswith('@global::') or any(c in value for c in ('<','!','~','?','[',chr(96))):
            return None
        target = bindings.resolve((owner, value[1:]))
        if not safe_source_class(target):
            return None
        # Independently check the receiver resolver sees that exact
        # lexical declaration, not a field or a shadowing local.
        root = bindings.receiver(receiver, method, owner, raw, codec, aliases)
        reference = bindings.receiver_reference(root, owner) if root and root[0] == 'type' else None
        return target if reference and bindings.resolve(reference) == target and not any(
            c in reference[1] for c in ('<','!','~','?','[',chr(96))) else None

    def direct_source_member(member, qualified=False):
        """Nearest complete source declaration, never inferred from a name."""
        if not member or member.type != 'identifier' or static_scope(method, raw, codec):
            return None
        value_name = spelling(member, raw, codec)
        if not value_name or not re.fullmatch(r'[^\W\d]\w*', value_name):
            return None
        if not qualified:
            shadows = local_names(method, raw, codec)
            if (shadows is None or value_name in shadows or
                    not bindings.implicit_member(member, method, owner, raw, codec, shadows)):
                return None
        declaring, seen = owner, set()
        while safe_source_class(declaring) and declaring not in seen and len(seen) < 64:
            seen.add(declaring)
            key = declaring, value_name
            if value_name in inventory[declaring]:
                row = bindings.scalar_members.get(key)
                # Scalar inventory records actual readable value declarations,
                # never call results or a guessed field type. A competing
                # hidden method/type or inaccessible declaration blocks lookup.
                if (not row or row[1] or not row[2] or key in bindings.nested_names or
                        key in bindings.method_returns):
                    return None
                value = bindings.scalar_member(owner, value_name, owner, False)
                if (not value or value != row[0] or not value.startswith('@global::') or
                        any(c in value for c in ('<','!','~','?','[',chr(96)))):
                    return None
                target = bindings.resolve((owner, value[1:]))
                return target if safe_source_class(target) else None
            # Unknown declaration data cannot be treated as absence.
            if (key in bindings.scalar_members or key in bindings.nested_names or
                    key in bindings.method_returns or key in bindings.members):
                return None
            reference = bindings.bases.get(declaring)
            if (declaring not in bindings.base_types or not reference or
                    any(c in reference[1] for c in ('<','!','~','?','[',chr(96)))):
                return None
            declaring = bindings.resolve(reference, base=True)
        return None

    def call_source_type(invocation):
        from csharp_external_source_call import source_call_result
        value=source_call_result(invocation,method,owner,raw,codec,bindings,aliases)
        if not value or not value.startswith('@global::'):
            return None
        target=bindings.resolve((owner,value[1:]))
        return target if safe_source_class(target) else None

    skip_own = receiver.type == 'base'
    if element:
        current=bindings.resolve((owner,element[1:])) if element.startswith('@global::') else None
        if not safe_source_class(current):
            return None
    elif implicit_this:
        # An ordinary unqualified call starts at this class only when a
        # local/parameter/local-function/anonymous scope cannot bind it.
        # The caller supplies the invocation's identifier, not a value
        # expression reinterpreted as 'this'.
        parent = receiver.parent
        names = local_names(method, raw, codec)
        if (receiver.type != 'identifier' or not parent or parent.type != 'invocation_expression' or
                parent.child_by_field_name('function') != receiver or spelling(receiver, raw, codec) != name or
                method.type not in ('method_declaration','constructor_declaration') or
                names is None or name in names or static_scope(method,raw,codec) or not safe_source_class(owner)):
            return None
        current = owner
    elif receiver.type in ('this','base'):
        if static_scope(method,raw,codec) or not safe_source_class(owner):
            return None
        current = owner
    elif receiver.type == 'invocation_expression':
        current=call_source_type(receiver)
        if not current:
            return None
    elif receiver.type == 'member_access_expression':
        expression = receiver.child_by_field_name('expression')
        if not expression or expression.type != 'this':
            return None
        current = direct_source_member(receiver.child_by_field_name('name'), qualified=True)
        if not current:
            return None
    elif receiver.type == 'identifier':
        variable = spelling(receiver,raw,codec)
        if variable == 'value' and method.type in ('property_declaration','indexer_declaration'):
            return None
        current = None
        for block in blocks:
            entry = bindings.local_declarations(block,raw,codec).get(variable)
            if not entry:
                continue
            statement,declaration,variables,declared_variable = entry
            ranges = local_scope_ranges(method,raw,codec)
            visible = [r for r in (ranges or {}).get(variable) or () if r[0] <= receiver.start_byte < r[1]]
            if (statement.has_error or statement.end_byte > receiver.start_byte or len(variables) != 1 or
                    any(c.type not in ('variable_declaration',';','comment') for c in statement.children) or
                    visible != [(block.start_byte,block.end_byte)]):
                return None
            kind = declaration.child_by_field_name('type')
            if allow_inferred and kind and kind.type == 'implicit_type':
                from csharp_external_var_receiver import inferred_local_initializer, explicit_creation_type
                initializer = inferred_local_initializer(receiver, method, statement, declaration,
                                                         declared_variable, raw, codec, bindings, aliases)
                kind = explicit_creation_type(initializer)
                if not kind and initializer and initializer.type in ('identifier','member_access_expression','invocation_expression'):
                    return source_external_property_owner(initializer, method, owner, raw, codec,
                                                          bindings, aliases, name, allow_inferred=False,
                                                          return_declared_value=return_declared_value, allow_outer_loop=allow_outer_loop,
                                                          allow_foreach_header=allow_foreach_header)
            current = exact_source_type(kind)
            if not current:
                return None
            break
        else:
            parameters = method.child_by_field_name('parameters')
            matches = [p for p in parameters.named_children if p.type=='parameter' and
                       spelling(p.child_by_field_name('name'),raw,codec)==variable] if parameters else []
            if not matches:
                current = direct_source_member(receiver)
            elif len(matches) == 1:
                parameter = matches[0]
                body = method.child_by_field_name('body')
                body_names = local_names(body,raw,codec) if body else set()
                if (body_names is None or variable in body_names or any(c.type=='modifier' or c.type in
                        ('ref','out','in','params','this','scoped') for c in parameter.children)):
                    return None
                current = exact_source_type(parameter.child_by_field_name('type'))
            else:
                return None
            if not current:
                return None
    else:
        return None

    seen = set()
    initial = current
    while safe_source_class(current) and current not in seen and len(seen)<64:
        seen.add(current)
        if return_declared_value and name in inventory[current]:
            from csharp_external_property_binding import external_owner
            key = current, name
            row = bindings.scalar_members.get(key)
            # One complete readable source field/property declaration. Its
            # exact static result type, not any source implementation or
            # runtime value, is the next external receiver.
            if (not row or row[1] or not row[2] or key in bindings.nested_names or
                    key in bindings.method_returns):
                return None
            value = bindings.scalar_member(initial, name, owner, False,
                                              (owner, 'global::' + initial.replace('+', '.')))
            if callable(return_declared_value):
                return return_declared_value(value) if value == row[0] else None
            result = external_owner(value, bindings) if value == row[0] else None
            return result if bindings.external_types.get(result, (None,))[0] in ('class', 'interface') else None
        # base.Name intentionally starts at the immediate base, even
        # when the calling source class overrides/hides Name.
        if not type_only and not skip_own and (name in inventory[current] or (current,name) in bindings.nested_names or
                (current,name) in bindings.scalar_members or (current,name) in bindings.method_returns or
                (current,name) in bindings.members):
            return None
        skip_own = False
        reference = bindings.bases.get(current)
        if (current not in bindings.base_types or not reference or
                any(c in reference[1] for c in ('<','!','~','?','[',chr(96)))):
            return None
        if reference[1].startswith('external::'):
            if return_declared_value:
                return None  # Only a source declaration can prove this result.
            external = reference[1][10:]
            info = bindings.external_types.get(external)
            return external if external not in bindings.types and info and info[0]=='class' else None
        current = bindings.resolve(reference,base=True)
    return None
