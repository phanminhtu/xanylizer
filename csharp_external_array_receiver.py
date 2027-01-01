"""Bounded opt-in external array-element receiver proof for member usage."""
from csharp_external_generic_property_binding import declared_value_shape
from csharp_external_property_binding import declared_external_receiver, external_owner
from csharp_scalar_binding import positional_literal_arguments


def declared_external_array_element_receiver(node, method, owner, raw, codec, bindings, aliases):
    """Exact ordinary single-rank array local/parameter/source member + int key.

    The array indexing operation is intrinsic and never emitted as a CLR
    Item edge. Only its exact external element type supplies the compile-time
    receiver for a separately catalog-proved member.
    """
    if not node or node.type != 'element_access_expression' or node.has_error:
        return None
    array = node.child_by_field_name('expression')
    subscript = node.child_by_field_name('subscript')
    if not array or array.type not in ('identifier','member_access_expression') or not subscript:
        return None

    def array_element(value):
        if not isinstance(value,str) or not value.startswith('@external::') or not value.endswith('[]'):
            return None
        # external_owner rejects generic/open, jagged, nested-unknown,
        # nullable and duplicate/source-shadowed element identities.
        return external_owner(value[:-2],bindings)

    reference = declared_value_shape(array,method,owner,raw,codec,bindings,aliases,array_element,('array_type',))
    if not reference:
        return None

    def scoped(value):
        if value.type != 'identifier':
            return None
        return 'int' if declared_external_receiver(value,method,owner,raw,codec,bindings,aliases)=='System.Int32' else None

    # Complete rank-one direct scalar subscript only. No conversion, range,
    # multidimensional key, inferred arbitrary result or indexer guessing.
    keys = positional_literal_arguments(node,raw,codec,scoped_value=scoped)
    return reference if keys == ['int'] or keys == ('int',) else None
