"""Exact scalar ordinary for locals and explicit rank-one scalar array keys."""
from csharp_external_generic_property_binding import declared_value_shape
from csharp_external_property_binding import external_owner, spelling, SCOPE_BLOCKERS
from csharp_external_method_binding import CLR_TO_SCALAR
from csharp_scalar_binding import positional_literal_arguments
from csharp_receiver_binding import scope_shadows, local_names


def explicit_for_identifier(node, method, owner, raw, codec, bindings, aliases):
    """Ordinary direct declaration in the for initializer, used in its block."""
    if node.type != 'identifier' or method.has_error:
        return None
    name = spelling(node, raw, codec)
    current, declared = node.parent, None
    while current and current != method:
        if current.type in SCOPE_BLOCKERS:
            body = current.child_by_field_name('body')
            if (current.type != 'for_statement' or not body or body.type != 'block' or
                    not body.start_byte <= node.start_byte < body.end_byte):
                return None
            shadow = scope_shadows(current, name, raw, codec)
            if shadow is None:
                return None
            if shadow:
                declaration = current.child_by_field_name('initializer')
                if declared or not declaration or declaration.type != 'variable_declaration':
                    return None
                variables = [c for c in declaration.named_children if c.type == 'variable_declarator']
                if len(variables) != 1 or spelling(variables[0].child_by_field_name('name'),raw,codec) != name:
                    return None
                kind = declaration.child_by_field_name('type')
                if not kind or kind.type != 'predefined_type' or spelling(kind,raw,codec) != 'int':
                    return None
                declared = 'System.Int32'
        if current.type == 'block' and bindings.local_declarations(current,raw,codec).get(name):
            return None
        current = current.parent
    return declared if current == method and external_owner('int',bindings) == declared else None


def direct_for_receiver(node,method,owner,raw,codec,bindings,aliases):
    if node.type != 'identifier':
        return None
    current = node.parent
    while current and current != method and current.type != 'for_statement':
        current = current.parent
    if not current or current == method:
        return None
    return declared_value_shape(node,method,owner,raw,codec,bindings,aliases,
        lambda value: external_owner(value,bindings),
        ('identifier','predefined_type','qualified_name','alias_qualified_name'),allow_for_body=True)


def exact_source_scalar_key(node,method,owner,raw,codec,bindings,aliases):
    """Direct exact source field/property scalar, including unshadowed static keys."""
    from csharp_external_property_binding import declared_external_receiver, ordinary_outer_loop_receiver
    receiver = node.child_by_field_name('expression')
    member = node.child_by_field_name('name')
    if (not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or
            node.has_error or not method or method.has_error):
        return None
    current=node.parent
    while current and current != method:
        if current.type in SCOPE_BLOCKERS and not ordinary_outer_loop_receiver(current,receiver,raw,codec):
            return None
        current=current.parent
    if current != method:
        return None
    # Existing exact instance source-value proof is independent.
    ref=declared_external_receiver(node,method,owner,raw,codec,bindings,aliases)
    if ref:
        return CLR_TO_SCALAR.get(ref)
    reference=bindings.source_type_qualifier_reference(receiver,method,owner,raw,codec,aliases)
    target=bindings.resolve(reference) if reference else None
    name=spelling(member,raw,codec)
    if (not target or target not in bindings.classes or target in bindings.external_types or
            '+' in target or bindings.type_parameters.get(target) or
            (target,name) not in bindings.scalar_members or (target,name) in bindings.nested_names):
        return None
    value=bindings.scalar_member(target,name,owner,True,reference)
    return CLR_TO_SCALAR.get(external_owner(value,bindings))


def scalar_index_key(node,method,owner,raw,codec,bindings,aliases,depth=0):
    if depth >= 4:
        return None
    if node.type == 'identifier':
        ref = explicit_for_identifier(node,method,owner,raw,codec,bindings,aliases)
        if not ref:
            from csharp_external_property_binding import declared_external_receiver
            ref = declared_external_receiver(node,method,owner,raw,codec,bindings,aliases)
        if not ref:
            ref = direct_for_receiver(node,method,owner,raw,codec,bindings,aliases)
        return CLR_TO_SCALAR.get(ref)
    if node.type == 'member_access_expression':
        return exact_source_scalar_key(node,method,owner,raw,codec,bindings,aliases)
    if node.type != 'element_access_expression' or node.has_error:
        return None
    array = node.child_by_field_name('expression')
    if not array or array.type != 'identifier':
        return None
    # Restrict arrays to lexical local/parameter inventory; a source member
    # may encode legacy List<T> as T[] and requires a separate proof.
    names = local_names(method,raw,codec)
    if names is None or spelling(array,raw,codec) not in names:
        return None
    def proof(value):
        if not isinstance(value,str) or not value.endswith('[]'):
            return None
        element = external_owner(value[:-2],bindings)
        return CLR_TO_SCALAR.get(element) if element in ('System.Int32','System.String') else None
    element = declared_value_shape(array,method,owner,raw,codec,bindings,aliases,
        proof,('array_type',),allow_for_body=True)
    if not element:
        return None
    keys = positional_literal_arguments(node,raw,codec,allow_element=True,
        scoped_value=lambda value: scalar_index_key(value,method,owner,raw,codec,bindings,aliases,depth+1))
    return element if keys == ['int'] else None
