"""Exact typed resource locals in ordinary using-statement bodies.

Only lexical declaration identity is needed; the initializer is opaque
and never used to infer or change the declared compile-time type.
"""
import re


def ordinary_foreach_collection(loop, node, name, raw, codec):
    """A foreach collection expression is outside the iteration variable."""
    from csharp_receiver_binding import scope_shadows
    collection=loop.child_by_field_name('right')
    variable=loop.child_by_field_name('left')
    kind=loop.child_by_field_name('type')
    if (loop.has_error or not collection or not collection.start_byte<=node.start_byte<collection.end_byte or
            not variable or variable.type!='identifier' or not kind or
            kind.type not in ('implicit_type','identifier','predefined_type','qualified_name','alias_qualified_name') or
            not re.fullmatch(r'@?[A-Za-z_]\w*',raw[variable.start_byte:variable.end_byte].decode(codec),re.ASCII) or
            raw[variable.start_byte:variable.end_byte].decode(codec).removeprefix('@')==name or
            any(c.type in ('await','ref','readonly') for c in loop.children) or
            scope_shadows(loop,name,raw,codec) is not False):
        return False
    return True


def exact_using_resource(node, method, owner, raw, codec, bindings, aliases):
    """Prove a single explicit by-value resource declared by using(...)."""
    from csharp_external_property_binding import (METHOD_KINDS, SCOPE_BLOCKERS, external_owner,
                                                  ordinary_outer_loop_receiver, spelling)
    if (not node or node.type!='identifier' or node.has_error or not method or
            method.type not in METHOD_KINDS or method.has_error or
            not re.fullmatch(r'@?[A-Za-z_]\w*',raw[node.start_byte:node.end_byte].decode(codec),re.ASCII)):
        return None
    name=spelling(node,raw,codec)
    current=node.parent
    selected=None
    while current and current!=method:
        if current.type=='using_statement':
            body=current.child_by_field_name('body')
            declarations=[c for c in current.named_children if c.type=='variable_declaration']
            if (current.has_error or not body or body.type!='block' or
                    not body.start_byte<=node.start_byte<body.end_byte or len(declarations)!=1 or
                    any(c.type not in ('using','(',')','variable_declaration','block','comment')
                        for c in current.children)):
                return None
            declaration=declarations[0]
            kind=declaration.child_by_field_name('type')
            variables=[c for c in declaration.named_children if c.type=='variable_declarator']
            if not kind or len(variables)!=1:
                return None
            variable=variables[0]
            n=variable.child_by_field_name('name')
            if (not n or n.type!='identifier' or
                    not re.fullmatch(r'@?[A-Za-z_]\w*',raw[n.start_byte:n.end_byte].decode(codec),re.ASCII) or
                    not any(c.type=='=' for c in variable.children)):
                return None
            if spelling(n,raw,codec)==name:
                if (selected is not None or kind.type not in ('identifier','qualified_name','alias_qualified_name','predefined_type')):
                    return None
                type_text=raw[kind.start_byte:kind.end_byte].decode(codec)
                if ('::' in type_text and not type_text.startswith('global::') or
                        not type_text.startswith('global::') and bindings.static_imports(method)):
                    return None
                selected=external_owner(bindings.value_type(kind,raw,codec,owner,method,aliases),bindings)
                if not selected:
                    return None
        elif current.type in SCOPE_BLOCKERS:
            if not (ordinary_outer_loop_receiver(current,node,raw,codec) or
                    current.type=='foreach_statement' and ordinary_foreach_collection(current,node,name,raw,codec)):
                return None
        elif current.type=='block' and bindings.local_declarations(current,raw,codec).get(name):
            return None
        current=current.parent
    return selected if current==method else None
