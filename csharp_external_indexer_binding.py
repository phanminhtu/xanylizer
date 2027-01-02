"""Opt-in exact direct non-generic CLI indexer usage; no default edge edits."""
from csharp_external_method_binding import SCALARS, CLR_TO_SCALAR
from csharp_external_property_binding import (declared_external_receiver, external_property_operation,
    exact_catalog_return_type, selected_external_receiver, exact_receiver_reference, ordinary_index_key_path)
from csharp_scalar_binding import positional_literal_arguments
from csharp_external_scalar_index_key import direct_for_receiver, scalar_index_key


def bind_external_scalar_indexer(catalog, reference, argument_types, operation):
    if argument_types is None or not argument_types or any(value not in CLR_TO_SCALAR for value in argument_types):
        return None
    if operation not in ('Read', 'Write', 'ReadWrite'):
        return None
    payload = getattr(catalog, 'catalog', None)
    if not isinstance(payload, dict) or payload.get('Indexers') is not True:
        return None
    # The first usage proof is explicitly the complete directly declared
    # default-member Item overload group. Other renamed indexers remain
    # catalog-only until their lexical anchor and binding are verified.
    name = 'Item'
    members = catalog.members(reference, name)
    if not members or any(r.get('Indexer') is not True or r.get('Kind') != 'Property' or
                          r.get('Attribution') != 'exact' or r.get('IsStatic') is not False or
                          r.get('MetadataOwner') != reference or r.get('MetadataName') != name or
                          r.get('RequiredParameters') is not True or not isinstance(r.get('NominalParameters'), list)
                          for r in members):
        return None
    # Non-public getter remains in complete group. Without accessibility
    # proof, any same-arity non-public competitor blocks selection.
    # Different required arities cannot be applicable.
    if any('GetterIsPublic' in r and (r['GetterIsPublic'] is not False or
            len(r['ParameterTypes']) == len(argument_types)) for r in members):
        return None
    matches = [r for r in members if tuple(r['ParameterTypes']) == tuple(argument_types)]
    if len(matches) != 1 or matches[0]['NominalParameters']:
        return None
    row = matches[0]
    if operation != 'Read' and row.get('SetterIsPublic') is not True:
        return None
    return row


def bind_external_indexer(node, method, owner, raw, codec, bindings, aliases, catalog, _depth=0):
    """Return (exact PropertyDef, Roslyn-equivalent operation, anchor) or abstain."""
    if _depth >= 16 or not node or node.type != 'element_access_expression' or node.has_error:
        return None
    receiver = node.child_by_field_name('expression')
    subscript = node.child_by_field_name('subscript')
    if not receiver or not subscript:
        return None
    receiver_identity = None
    reference = declared_external_receiver(receiver, method, owner, raw, codec, bindings, aliases) if receiver.type == 'identifier' else None
    if not reference and receiver.type == 'identifier':
        reference = direct_for_receiver(receiver,method,owner,raw,codec,bindings,aliases)
    if not reference and receiver.type == 'element_access_expression':
        from csharp_external_array_receiver import declared_external_array_element_receiver
        reference = declared_external_array_element_receiver(receiver, method, owner, raw, codec, bindings, aliases)
    if not reference:
        receiver_identity = selected_external_receiver(receiver, method, owner, raw, codec,
                                                       bindings, aliases, catalog, _depth+1)
        if receiver_identity:
            reference = receiver_identity['MetadataOwner']
    if not reference:
        return None

    def scoped(value):
        if value.type == 'identifier':
            kind = CLR_TO_SCALAR.get(declared_external_receiver(value, method, owner, raw, codec, bindings, aliases))
            if kind:
                return kind
        return scalar_index_key(value,method,owner,raw,codec,bindings,aliases,catalog=catalog,proof_depth=_depth+1)

    args = positional_literal_arguments(node, raw, codec, scoped_value=scoped, allow_element=True,
                                        invocation_value=scoped,binary_value=scoped)
    if args is None or any(value not in SCALARS for value in args):
        return None
    operation = external_property_operation(node, method, raw, codec)
    row = bind_external_scalar_indexer(catalog, reference, tuple(SCALARS[v] for v in args), operation)
    if row is None or not exact_catalog_return_type(row, bindings, catalog):
        return None
    if receiver_identity is not None and (
            not exact_receiver_reference(row, receiver_identity) or
            operation != 'Read' and receiver_identity['TypeKind'] not in ('class', 'interface')):
        return None
    # A getter on the left through a member chain is a Read only
    # when its own returned reference type is independently proved.
    # Do not accept scalar/temporary struct lvalues after the chain
    # operation classifier was broadened for named properties.
    if operation == 'Read':
        current = node.parent
        while current and current != method:
            if current.type == 'assignment_expression':
                left = current.child_by_field_name('left')
                if (left and left != node and left.start_byte <= node.start_byte < left.end_byte and
                        ordinary_index_key_path(node,left)!='key'):
                    result = row.get('ReturnTypeIdentity')
                    if not isinstance(result, dict) or result.get('TypeKind') not in ('class', 'interface'):
                        return None
            current = current.parent
    # Roslyn's observed element-access anchor will be verified against
    # genuine compiler output, not guessed from the metadata property name.
    return row, operation, node
