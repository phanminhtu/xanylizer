"""Opt-in exact closed generic instance method selection (owner VAR slots only)."""
from csharp_external_method_binding import SCALARS, CLR_TO_SCALAR
from csharp_external_generic_property_binding import declared_closed_generic_receiver, declared_value_shape
from csharp_external_property_binding import spelling
from csharp_scalar_binding import positional_literal_arguments


def exact_argument(value, bindings):
    """Canonical identity of one scalar or simple non-generic nominal value."""
    if not isinstance(value,str):
        return None
    if value in SCALARS:
        return '#'+value
    if value.startswith('#') and value[1:] in SCALARS:
        return value
    if value.startswith('@'):
        value=value[1:]
    if any(c in value for c in '<>!~?[+'+chr(96)):
        return None
    if value.startswith('global::'):
        target=bindings.resolve(('',value))
        if target and target in bindings.types and not bindings.type_parameters.get(target):
            return 'global::'+target
        return None
    if value.startswith('external::'):
        target=value[10:]
        if target in bindings.types or not bindings.external_types.get(target) or bindings.external_types[target][0] not in ('class','struct','interface','enum'):
            return None
        if target in CLR_TO_SCALAR:
            return '#'+CLR_TO_SCALAR[target]
        return value
    return None


def bind_external_generic_scalar_method(catalog,definition,owner_arguments,name,arguments):
    """Select the unique exact substituted signature; no implicit conversion.

    A complete directly declared ordinary method group is required. Duplicate
    signatures after owner-slot substitution are ambiguous and abstain.
    """
    payload=getattr(catalog,'catalog',None)
    if (not isinstance(payload,dict) or payload.get('GenericMethods') is not True or
            name not in ('Add','Remove','Contains') or not owner_arguments or
            arguments is None or any(value is None for value in arguments)):
        return None
    rows=catalog.members(definition,name)
    if not rows:
        return None
    seen=set();matches=[]
    for row in rows:
        if (row.get('Kind')!='Method' or row.get('Attribution')!='exact' or row.get('IsStatic') is not False or
                row.get('MetadataOwner')!=definition or row.get('MetadataName')!=name or
                row.get('GenericOwnerArity')!=len(owner_arguments) or row.get('RequiredParameters') is not True or
                type(row.get('DeclaringTypeToken')) is not int or row['DeclaringTypeToken']>>24!=2 or not row['DeclaringTypeToken']&0xffffff or
                row.get('ReturnType') not in {*CLR_TO_SCALAR,'System.Void'}):
            return None
        params,slots=row.get('ParameterTypes'),row.get('OwnerParameterSlots')
        if not isinstance(params,list) or not isinstance(slots,list) or len(params)!=len(slots):
            return None
        resolved=[]
        for parameter,slot in zip(params,slots):
            if slot is None and parameter in CLR_TO_SCALAR:
                resolved.append('#'+CLR_TO_SCALAR[parameter])
            elif type(slot) is int and 0<=slot<len(owner_arguments) and parameter=='!'+str(slot):
                resolved.append(owner_arguments[slot])
            else:
                return None
        signature=tuple(resolved)
        if signature in seen:
            return None
        seen.add(signature)
        if signature==tuple(arguments):
            matches.append(row)
    return matches[0] if len(matches)==1 else None


def bind_external_generic_invocation(node,method,owner,raw,codec,bindings,aliases,catalog):
    """Exact direct ordinary invocation on an explicitly closed generic receiver."""
    if not node or node.type!='invocation_expression' or node.has_error:
        return None
    function=node.child_by_field_name('function')
    if not function or function.type!='member_access_expression':
        return None
    receiver,name=function.child_by_field_name('expression'),function.child_by_field_name('name')
    if not receiver or not name or name.type!='identifier':
        return None
    spelling_name=spelling(name,raw,codec)
    proved=declared_closed_generic_receiver(receiver,method,owner,raw,codec,bindings,aliases,include_arguments=True)
    if not proved:
        return None
    definition,type_arguments=proved
    owner_arguments=tuple(exact_argument(value,bindings) for value in type_arguments)
    if any(value is None for value in owner_arguments) or not catalog.members(definition,spelling_name):
        return None

    def scoped(value):
        if value.type!='identifier':
            return None
        from csharp_external_foreach_receiver import exact_explicit_foreach_value
        element=exact_explicit_foreach_value(value,method,owner,raw,codec,bindings,aliases)
        if element:
            return exact_argument(element,bindings)
        return declared_value_shape(value,method,owner,raw,codec,bindings,aliases,
                    lambda v:exact_argument(v,bindings),('identifier','qualified_name','alias_qualified_name','predefined_type'),
                    allow_ordinary_loops=True)

    def typed(value):
        if value.type!='object_creation_expression' or value.has_error:
            return None
        kind=value.child_by_field_name('type')
        if not kind or kind.type not in ('identifier','qualified_name','alias_qualified_name','predefined_type'):
            return None
        text=raw[kind.start_byte:kind.end_byte].decode(codec)
        if ("::" in text and not text.startswith("global::") or
                not text.startswith("global::") and bindings.static_imports(method)):
            return None
        return exact_argument(bindings.value_type(kind,raw,codec,owner,method,aliases),bindings)

    args=positional_literal_arguments(node,raw,codec,scoped_value=scoped,typed_value=typed)
    if args is None:
        # The complete ordinary List<string>.Add group has one closed
        # string formal; a plain interpolated string is target-converted
        # to that string, never to an inferred handler/other overload.
        if (definition!='System.Collections.Generic.List'+chr(96)+'1' or
                spelling_name!='Add' or owner_arguments!=('#string',) or
                len(catalog.members(definition,spelling_name))!=1):
            return None
        arguments_node=node.child_by_field_name('arguments')
        rows=[c for c in arguments_node.named_children if c.type!='comment'] if arguments_node else []
        operands=[c for c in rows[0].children if c.type!='comment'] if len(rows)==1 and rows[0].type=='argument' else []
        if (len(operands)!=1 or operands[0].type!='interpolated_string_expression' or
                operands[0].has_error or rows[0].child_by_field_name('name')):
            return None
        args=['string']
    arguments=tuple(exact_argument(value,bindings) for value in args)
    return bind_external_generic_scalar_method(catalog,definition,owner_arguments,spelling_name,arguments)
