"""Optional source-class bridge for exact external property lookup.

The source declaration prepass records complete ordinary direct names
(including unsupported, private, static, and hidden declarations). Only a
lexically proved this/base/explicit source local/parameter can enter the
bridge. It returns the first external class; the CLR hierarchy/catalog
resolver must independently prove the exact external property.
"""
import re

from csharp_receiver_binding import local_names, local_scope_ranges, static_scope
from csharp_external_property_binding import METHOD_KINDS, SCOPE_BLOCKERS, spelling


NAMED = frozenset(('method_declaration', 'property_declaration', 'event_declaration',
                   'class_declaration', 'struct_declaration', 'record_declaration',
                   'interface_declaration', 'enum_declaration', 'delegate_declaration'))
IGNORABLE = frozenset(('comment', 'preproc_region', 'preproc_endregion',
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


def source_external_property_owner(receiver, method, owner, raw, codec, bindings, aliases, name):
    inventory = getattr(bindings, 'external_source_class_names', None)
    if (not inventory or not receiver or receiver.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS or not isinstance(name, str) or not name):
        return None
    current, blocks = receiver.parent, []
    while current and current != method:
        if current.type in SCOPE_BLOCKERS:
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

    skip_own = receiver.type == 'base'
    if receiver.type in ('this','base'):
        if static_scope(method,raw,codec) or not safe_source_class(owner):
            return None
        current = owner
    elif receiver.type == 'identifier':
        variable = spelling(receiver,raw,codec)
        if variable == 'value' and method.type in ('property_declaration','indexer_declaration'):
            return None
        current = None
        for block in blocks:
            entry = bindings.local_declarations(block,raw,codec).get(variable)
            if not entry:
                continue
            statement,declaration,variables,_ = entry
            ranges = local_scope_ranges(method,raw,codec)
            visible = [r for r in (ranges or {}).get(variable) or () if r[0] <= receiver.start_byte < r[1]]
            if (statement.has_error or statement.end_byte > receiver.start_byte or len(variables) != 1 or
                    any(c.type not in ('variable_declaration',';','comment') for c in statement.children) or
                    visible != [(block.start_byte,block.end_byte)]):
                return None
            current = exact_source_type(declaration.child_by_field_name('type'))
            if not current:
                return None
            break
        else:
            parameters = method.child_by_field_name('parameters')
            matches = [p for p in parameters.named_children if p.type=='parameter' and
                       spelling(p.child_by_field_name('name'),raw,codec)==variable] if parameters else []
            if len(matches) != 1:
                return None
            parameter = matches[0]
            body = method.child_by_field_name('body')
            body_names = local_names(body,raw,codec) if body else set()
            if (body_names is None or variable in body_names or any(c.type=='modifier' or c.type in
                    ('ref','out','in','params','this','scoped') for c in parameter.children)):
                return None
            current = exact_source_type(parameter.child_by_field_name('type'))
            if not current:
                return None
    else:
        return None

    seen = set()
    while safe_source_class(current) and current not in seen and len(seen)<64:
        seen.add(current)
        # base.Name intentionally starts at the immediate base, even
        # when the calling source class overrides/hides Name.
        if not skip_own and (name in inventory[current] or (current,name) in bindings.nested_names or
                (current,name) in bindings.scalar_members or (current,name) in bindings.method_returns or
                (current,name) in bindings.members):
            return None
        skip_own = False
        reference = bindings.bases.get(current)
        if (current not in bindings.base_types or not reference or
                any(c in reference[1] for c in ('<','!','~','?','[',chr(96)))):
            return None
        if reference[1].startswith('external::'):
            external = reference[1][10:]
            info = bindings.external_types.get(external)
            return external if external not in bindings.types and info and info[0]=='class' else None
        current = bindings.resolve(reference,base=True)
    return None
