"""Opt-in exact explicit CLI constructor usage; no source index mutation."""
from csharp_external_method_binding import SCALARS, CLR_TO_SCALAR
from csharp_external_property_binding import declared_external_receiver, external_owner, METHOD_KINDS, SCOPE_BLOCKERS
from csharp_scalar_binding import positional_literal_arguments


def bind_external_scalar_constructor(catalog, reference, argument_types):
    """Select unique exact all-intrinsic identity constructor, not conversions.

    Nominal competitor signatures may be cataloged as exact declaration
    identities, but this binder never consumes a nominal operand.
    """
    if argument_types is None or any(value not in CLR_TO_SCALAR for value in argument_types):
        return None
    rows = catalog.members(reference, ".ctor")
    if not rows or any(row.get("Kind") != "Method" or row.get("Attribution") != "exact" or
                       row.get("Constructor") is not True or row.get("RequiredParameters") is not True or
                       row.get("ReturnType") != "System.Void" or row.get("IsStatic") is not False or
                       row.get("MetadataOwner") != reference or row.get("MetadataName") != ".ctor" or
                       not isinstance(row.get("NominalParameters"), list)
                       for row in rows):
        return None
    if any('ConstructorArityBlockers' in row for row in rows):
        blockers=rows[0].get('ConstructorArityBlockers')
        if (not blockers or any(row.get('ConstructorArityBlockers')!=blockers for row in rows) or
                any(not isinstance(b,dict) or type(b.get('Arity')) is not int or
                    b['Arity']==len(argument_types) for b in blockers)):
            return None
    matches = [row for row in rows if tuple(row["ParameterTypes"]) == tuple(argument_types)]
    return matches[0] if len(matches) == 1 and matches[0]["NominalParameters"] == [] else None


def bind_external_constructor(node, method, owner, raw, codec, bindings, aliases, catalog):
    """Return (exact MethodDef row, new-keyword anchor) or abstain."""
    if (not node or node.type != "object_creation_expression" or node.has_error or
            not method or method.type not in METHOD_KINDS or method.has_error):
        return None
    current = node.parent
    while current and current != method:
        if current.type in SCOPE_BLOCKERS:
            return None
        current = current.parent
    if current != method:
        return None
    kind = node.child_by_field_name("type")
    if not kind or kind.type not in ("identifier", "qualified_name", "alias_qualified_name", "predefined_type", "generic_name"):
        return None
    type_text = raw[kind.start_byte:kind.end_byte].decode(codec)
    if ("::" in type_text and not type_text.startswith("global::") or
            not type_text.startswith("global::") and bindings.static_imports(method)):
        return None
    value_type = bindings.value_type(kind, raw, codec, owner, method, aliases)
    from csharp_external_generic_property_binding import closed_generic_owner
    generic = closed_generic_owner(value_type, bindings, caller=owner)
    if generic:
        if generic != ('System.Collections.Generic.List`1',1):
            return None
        reference = generic[0]
    else:
        reference = external_owner(value_type, bindings)
    if not reference or not catalog.members(reference, ".ctor"):
        return None
    if bindings.external_types[reference][0] not in ("class", "struct"):
        return None
    # Roslyn V2 constructor Read is anchored at the new keyword, not
    # the type identifier (including qualified and global-qualified types).
    anchors = [child for child in node.children if child.type == "new"]
    if len(anchors) != 1:
        return None
    anchor = anchors[0]

    def scoped(value):
        if value.type != "identifier":
            return None
        return CLR_TO_SCALAR.get(declared_external_receiver(value, method, owner, raw, codec, bindings, aliases))

    # No target-typed new, named/ref/out arguments, omitted parentheses, or
    # nominal / nullable / dynamic conversion guesses.
    arguments = positional_literal_arguments(node, raw, codec, scoped_value=scoped)
    if generic:
        # A valid explicit collection initializer with no parentheses has
        # the same zero-argument constructor call. Never infer target type.
        if (arguments is None and not node.child_by_field_name('arguments') and
                node.child_by_field_name('initializer')):
            arguments = []
        if arguments != []:
            return None
    row = (bind_external_scalar_constructor(catalog, reference, tuple(SCALARS[value] for value in arguments))
           if arguments is not None and all(value in SCALARS for value in arguments) else None)
    if row is None and getattr(catalog,'catalog',{}).get('ConstructorEnumTypes'):
        from csharp_external_constructor_enum import bind_external_enum_constructor
        row=bind_external_enum_constructor(node,method,owner,raw,codec,bindings,aliases,catalog,reference)
    return (row, anchor) if row is not None else None
