"""Opt-in proof of a single ordinary var receiver initializer.

Do not infer call results, target-typed new, conversions, anonymous values,
or arbitrary alias chains. The existing lexical declaration and exact type
resolvers remain responsible for nominal identity.
"""
import re

from csharp_receiver_binding import local_scope_ranges


def inferred_local_initializer(node, method, statement, declaration, variable, raw, codec, bindings, aliases):
    kind = declaration.child_by_field_name('type')
    name = variable.child_by_field_name('name')
    if (not kind or kind.type != 'implicit_type' or raw[kind.start_byte:kind.end_byte].decode(codec) != 'var' or
            not name or bindings.global_var_alias or 'var' in bindings.simple_type_names or
            any('var' in scope for scope in aliases.values()) or
            any(n.rsplit('.', 1)[-1].rsplit('+', 1)[-1] == 'var' for n in bindings.external_types)):
        return None
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    if not re.fullmatch(r'[^\W\d]\w*', spelling):
        return None
    scopes = local_scope_ranges(method, raw, codec)
    block = statement.parent
    if not block or (scopes or {}).get(spelling) != ((block.start_byte, block.end_byte),):
        return None
    values = [c for c in variable.named_children if c != name and c.type != 'comment']
    if len(values) != 1 or values[0].has_error:
        return None
    # A variable's compile-time type is fixed; nonetheless retain the
    # conservative initial implementation's single-assignment guarantee.
    # Reject direct writes and ref/out/in aliases anywhere in the method,
    # including deferred callbacks. Member writes do not reassign a receiver.
    pending = [method]
    while pending:
        current = pending.pop()
        if current.type == 'identifier':
            value = raw[current.start_byte:current.end_byte].decode(codec).removeprefix('@')
            if '\\' in value:
                return None  # escaped identifiers can alias the spelling
            if value == spelling and current != name:
                target, parent = current, current.parent
                while parent and parent.type == 'parenthesized_expression':
                    target, parent = parent, parent.parent
                if parent and (
                        parent.type in ('ref_expression', 'deconstruction_assignment') or
                        parent.type == 'assignment_expression' and parent.child_by_field_name('left') == target or
                        parent.type in ('postfix_unary_expression', 'prefix_unary_expression') and
                        any(c.type in ('++', '--') for c in parent.children) or
                        parent.type == 'argument' and any(c.type in ('ref','out','in') for c in parent.children)):
                    return None
                # Tuple/deconstruction left sides can modify a local too.
                if parent and parent.type == 'argument' and parent.parent and parent.parent.type == 'tuple_expression':
                    return None
        pending.extend(current.named_children)
    return values[0]


def explicit_creation_type(initializer):
    if not initializer or initializer.type != 'object_creation_expression':
        return None
    kind = initializer.child_by_field_name('type')
    return kind if kind and kind.type in ('identifier', 'qualified_name', 'alias_qualified_name', 'predefined_type') else None


def selected_initializer_receiver(node, method, owner, raw, codec, bindings, aliases, catalog, depth):
    """Retain the exact TypeDef of an independently selected getter/indexer initializer."""
    from csharp_external_property_binding import (METHOD_KINDS, SCOPE_BLOCKERS, spelling,
        ordinary_outer_loop_receiver, selected_external_receiver)
    if (depth >= 16 or not node or node.type != 'identifier' or node.has_error or
            not method or method.has_error or method.type not in METHOD_KINDS):
        return None
    name = spelling(node,raw,codec)
    if not name or not name.isidentifier():
        return None
    current = node.parent
    while current and current != method:
        if current.type in SCOPE_BLOCKERS and not ordinary_outer_loop_receiver(current,node,raw,codec):
            return None
        if current.type == 'block':
            entry = bindings.local_declarations(current,raw,codec).get(name)
            if entry:
                statement,declaration,variables,variable = entry
                if (statement.has_error or statement.end_byte > node.start_byte or len(variables)!=1 or
                        any(c.type not in ('variable_declaration',';','comment') for c in statement.children)):
                    return None
                value = inferred_local_initializer(node,method,statement,declaration,variable,raw,codec,bindings,aliases)
                if not value or value.type not in ('member_access_expression','element_access_expression'):
                    return None
                return selected_external_receiver(value,method,owner,raw,codec,bindings,aliases,catalog,depth+1)
        current=current.parent
    return None
