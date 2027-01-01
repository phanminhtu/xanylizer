"""Opt-in ordinary direct CLI method selection; never changes V2 edges."""
from csharp_scalar_binding import positional_literal_arguments

# Intrinsic aliases only. Exclude native integers, dynamic, nullable, generic,
# array and nominal-conversion arguments from this first exact binding mode.
SCALARS = {
    'bool': 'System.Boolean', 'char': 'System.Char',
    'sbyte': 'System.SByte', 'byte': 'System.Byte',
    'short': 'System.Int16', 'ushort': 'System.UInt16',
    'int': 'System.Int32', 'uint': 'System.UInt32',
    'long': 'System.Int64', 'ulong': 'System.UInt64',
    'float': 'System.Single', 'double': 'System.Double',
    'string': 'System.String', 'object': 'System.Object',
}
CLR_TO_SCALAR = {value: key for key, value in SCALARS.items()}


def bind_external_scalar_method(catalog, reference, name, argument_types):
    """Select one exact all-identity, fixed-arity public instance signature.

    A complete direct declared group proves no inherited or extension
    candidate can win over an applicable ordinary instance method. No
    fallback to inherited groups or conversion-based overload selection.
    """
    if argument_types is None or any(value not in CLR_TO_SCALAR for value in argument_types):
        return None
    rows = catalog.members(reference, name)
    if not rows or any(row.get('Kind') != 'Method' or row.get('Attribution') != 'exact' or
                       row.get('RequiredParameters') is not True or
                       row.get('MetadataOwner') != reference or row.get('MetadataName') != name
                       for row in rows):
        return None
    # The catalog rejects unsupported signatures. Block even a same-shape
    # static competitor rather than trying to prove language-specific hiding.
    matches = [row for row in rows if tuple(row['ParameterTypes']) == tuple(argument_types)]
    return matches[0] if len(matches) == 1 and matches[0].get('IsStatic') is False else None


def bind_external_invocation(node, method, owner, raw, codec, bindings, aliases, catalog):
    """Return an exact catalog row for an ordinary explicitly typed call."""
    from csharp_external_property_binding import declared_external_receiver

    if not node or node.type != 'invocation_expression' or node.has_error:
        return None
    function = node.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    receiver = function.child_by_field_name('expression')
    name = function.child_by_field_name('name')
    if not receiver or not name or name.type != 'identifier':
        return None
    # Keep the first supported scope strictly ordinary direct lexical values.
    # No method group, type-name/static access, implicit receiver, conditional
    # access, inferred var, casts, or generic type-slot substitution.
    if receiver.type != 'identifier':
        return None
    reference = declared_external_receiver(receiver, method, owner, raw, codec, bindings, aliases)
    if not reference:
        return None
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    if not catalog.members(reference, spelling):
        return None

    def scoped_value(value):
        if value.type != 'identifier':
            return None
        exact = declared_external_receiver(value, method, owner, raw, codec, bindings, aliases)
        return CLR_TO_SCALAR.get(exact)

    arguments = positional_literal_arguments(node, raw, codec, scoped_value=scoped_value)
    if arguments is None or any(value not in SCALARS for value in arguments):
        return None
    return bind_external_scalar_method(catalog, reference, spelling,
                                       tuple(SCALARS[value] for value in arguments))
