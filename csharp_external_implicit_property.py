"""Exact unqualified inherited CLR property used as an ordinary receiver.

Only a value acting as the receiver in a member/indexer chain is in scope.
The caller has evaluated source declarations and independently verified CLR
catalog/ancestry. No default source-edge edits, runtime type inference or
standalone-name guessing.
"""
from csharp_receiver_binding import local_names, static_scope
from csharp_external_property_binding import (METHOD_KINDS, SCOPE_BLOCKERS, spelling,
    ordinary_outer_loop_receiver, external_property_operation, exact_catalog_return_type)


def implicit_property_receiver_shape(node):
    parent=node.parent if node and node.type=='identifier' else None
    return bool(parent and parent.type in ('member_access_expression','element_access_expression') and
                parent.child_by_field_name('expression')==node)


def implicit_property_public_anchor(node):
    """Publish only a distinct property anchor; coanchored indexers stay internal."""
    if not implicit_property_receiver_shape(node):
        return False
    if node.parent.type == 'element_access_expression':
        return False  # The current sidecar admits only indexer/indexer coanchors.
    current=node.parent
    while current and current.start_byte==node.start_byte:
        if current.type=='element_access_expression':
            return False  # An intervening member has no direct getter/indexer span proof.
        current=current.parent
    return True


def implicit_property_owner(node,method,owner,raw,codec,bindings,aliases,name):
    inventory=getattr(bindings,'external_source_class_names',None)
    if (not inventory or not implicit_property_receiver_shape(node) or not method or method.has_error or
            method.type not in METHOD_KINDS or not name or not name.isidentifier() or
            static_scope(method,raw,codec) or name in bindings.simple_type_names or
            name in bindings.global_aliases or bindings.static_imports(method) or bindings.global_static_import):
        return None
    # A same-spelled accessible type can receive a static member even when
    # a value with the same spelling exists; do not reinterpret its access.
    reference=bindings.reference(node,owner,method,raw,codec,aliases)
    if reference and (bindings.resolve(reference) or reference[1].startswith('external::')):
        return None
    current=node.parent
    while current and current!=method:
        if name in aliases.get(current.id,{}):
            return None
        if current.type in SCOPE_BLOCKERS:
            if not ordinary_outer_loop_receiver(current,node,raw,codec):
                if current.type!='foreach_statement':
                    return None
                from csharp_external_using_receiver import ordinary_foreach_collection
                if not ordinary_foreach_collection(current,node,name,raw,codec):
                    return None
        if current.type in ('initializer_expression','with_expression','anonymous_object_creation_expression','attribute'):
            return None
        current=current.parent
    if current!=method:
        return None
    while current:
        if name in aliases.get(current.id,{}):
            return None
        current=current.parent
    shadows=local_names(method,raw,codec)
    if shadows is None or name in shadows or not bindings.implicit_member(node,method,owner,raw,codec,shadows):
        return None
    current,seen=owner,set()
    while current not in seen and len(seen)<64:
        if (current not in bindings.classes or current not in inventory or inventory[current] is None or
                current in bindings.external_types or current in bindings.incomplete_type_bases or
                bindings.type_parameters.get(current) or current.startswith('file:') or
                any(c in current for c in ('<','!','~','?',chr(96)))):
            return None
        key=current,name
        if (name in inventory[current] or key in bindings.nested_names or key in bindings.scalar_members or
                key in bindings.method_returns or key in bindings.members):
            return None
        seen.add(current)
        base=bindings.bases.get(current)
        if (current not in bindings.base_types or not base or
                any(c in base[1] for c in ('<','!','~','?','[',chr(96)))):
            return None
        if base[1].startswith('external::'):
            actual=base[1][10:]
            return actual if actual not in bindings.types and bindings.external_types.get(actual,(None,))[0]=='class' else None
        current=bindings.resolve(base,base=True)
    return None


def bind_implicit_external_property(node,method,owner,raw,codec,bindings,aliases,catalog):
    if not implicit_property_receiver_shape(node):
        return None
    name=spelling(node,raw,codec)
    if name not in (getattr(catalog,'catalog',{}).get('Hierarchy') or {}).get('Names',()):
        return None
    actual=implicit_property_owner(node,method,owner,raw,codec,bindings,aliases,name)
    if not actual:
        return None
    candidates=catalog.members(actual,name)
    if candidates:
        row=candidates[0] if len(candidates)==1 and candidates[0].get('MetadataOwner')==actual else None
    else:
        resolver=getattr(catalog,'inherited_property',None)
        row=resolver(actual,name,bindings.types) if resolver else None
    if (not row or row.get('Kind')!='Property' or row.get('Attribution')!='exact' or
            row.get('MetadataName')!=name or row.get('IsStatic') is not False or
            row.get('ParameterTypes')!=[] or not exact_catalog_return_type(row,bindings,catalog) or
            type(row.get('MetadataToken')) is not int or row['MetadataToken']>>24!=0x17 or
            type(row.get('GetterMetadataToken')) is not int or row['GetterMetadataToken']>>24!=6 or
            external_property_operation(node,method,raw,codec)!='Read'):
        return None
    return row,'Read'
