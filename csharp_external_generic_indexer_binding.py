"""Opt-in exact direct closed generic indexers with owner VAR slots only."""
from csharp_external_method_binding import CLR_TO_SCALAR
from csharp_external_generic_property_binding import declared_closed_generic_receiver, declared_value_shape, source_slot_spelling
from csharp_external_generic_method_binding import exact_argument
from csharp_external_property_binding import external_property_operation
from csharp_scalar_binding import positional_literal_arguments


def bind_external_generic_scalar_indexer(catalog, definition, owner_arguments, arguments, operation):
    """Exact substituted scalar key, exact closed result slot, no conversions."""
    payload=getattr(catalog,'catalog',None)
    if (not isinstance(payload,dict) or payload.get('Indexers') is not True or
            payload.get('GenericIndexers') is not True or not owner_arguments or
            any(not isinstance(v,str) or not (v.startswith('#') and v[1:] in CLR_TO_SCALAR.values() or
                source_slot_spelling(v) or
                v.startswith('external::') and not any(c in v for c in '<>!~?[+'+chr(96))) for v in owner_arguments) or
            arguments is None or not arguments or any(not isinstance(v,str) or not v.startswith('#') or
                                                       v[1:] not in CLR_TO_SCALAR.values() for v in arguments) or
            operation not in ('Read','Write','ReadWrite')):
        return None
    rows=catalog.members(definition,'Item')
    if not rows:
        return None
    seen=set();matches=[]
    for row in rows:
        if (row.get('Kind')!='Property' or row.get('Attribution')!='exact' or row.get('IsStatic') is not False or
                row.get('MetadataOwner')!=definition or row.get('MetadataName')!='Item' or
                row.get('Indexer') is not True or row.get('GenericIndexer') is not True or
                row.get('RequiredParameters') is not True or row.get('NominalParameters')!=[] or
                row.get('GenericOwnerArity')!=len(owner_arguments) or 'ReturnTypeIdentity' in row or
                type(row.get('DeclaringTypeToken')) is not int or row['DeclaringTypeToken']>>24!=2 or not row['DeclaringTypeToken']&0xffffff):
            return None
        params,slots=row.get('ParameterTypes'),row.get('OwnerParameterSlots')
        if not isinstance(params,list) or not params or not isinstance(slots,list) or len(params)!=len(slots):
            return None
        resolved=[]
        for parameter,slot in zip(params,slots):
            if slot is None and parameter in CLR_TO_SCALAR:
                resolved.append('#'+CLR_TO_SCALAR[parameter])
            elif type(slot) is int and 0<=slot<len(owner_arguments) and parameter=='!'+str(slot):
                resolved.append(owner_arguments[slot])
            else:
                return None
        result,return_slot=row.get('ReturnType'),row.get('OwnerReturnSlot')
        if return_slot is None and result in CLR_TO_SCALAR:
            pass
        elif (type(return_slot) is int and 0<=return_slot<len(owner_arguments) and
                result=='!'+str(return_slot) and owner_arguments[return_slot] is not None):
            pass
        else:
            return None
        signature=tuple(resolved)
        if signature in seen:
            return None
        seen.add(signature)
        if signature==tuple(arguments):
            matches.append(row)
    if len(matches)!=1 or operation!='Read' and matches[0].get('SetterIsPublic') is not True:
        return None
    return matches[0]


def bind_external_generic_indexer(node,method,owner,raw,codec,bindings,aliases,catalog):
    """Return (exact PropertyDef row, operation, element-access anchor)."""
    if not node or node.type!='element_access_expression' or node.has_error:
        return None
    receiver=node.child_by_field_name('expression')
    subscript=node.child_by_field_name('subscript')
    if not receiver or not subscript or receiver.type not in ('identifier','invocation_expression','member_access_expression'):
        return None
    proved=declared_closed_generic_receiver(receiver,method,owner,raw,codec,bindings,aliases,include_arguments=True)
    if not proved:
        return None
    definition,type_arguments=proved
    owner_arguments=tuple(exact_argument(value,bindings,owner) for value in type_arguments)
    if any(v is None for v in owner_arguments):
        return None

    def scoped(value):
        from csharp_external_scalar_index_key import scalar_index_key
        exact=scalar_index_key(value,method,owner,raw,codec,bindings,aliases)
        if exact:
            return exact
        if value.type!='identifier':
            return None
        return declared_value_shape(value,method,owner,raw,codec,bindings,aliases,
                     lambda v:exact_argument(v,bindings,owner),('identifier','qualified_name','alias_qualified_name','predefined_type'),
                     allow_ordinary_loops=True)

    args=positional_literal_arguments(node,raw,codec,scoped_value=scoped,allow_element=True)
    if args is None:
        return None
    arguments=tuple(exact_argument(value,bindings,owner) for value in args)
    operation=external_property_operation(node,method,raw,codec)
    if operation is None:
        return None
    if operation!='Read' and bindings.external_types[definition][0] not in ('class','interface'):
        return None
    row=bind_external_generic_scalar_indexer(catalog,definition,owner_arguments,arguments,operation)
    if row is None:
        return None
    # A proved reference-class result is read even when a member reached
    # through it is written. Value-type and unknown slots still abstain.
    if operation=='Read':
        current=node.parent
        while current and current!=method:
            if current.type=='assignment_expression':
                left=current.child_by_field_name('left')
                if left and left!=node and left.start_byte<=node.start_byte<left.end_byte:
                    slot=row.get('OwnerReturnSlot')
                    if type(slot) is not int:
                        return None
                    result=owner_arguments[slot]
                    if not (result.startswith('global::') and result[8:] in bindings.classes or
                            result.startswith('external::') and bindings.external_types.get(result[10:],(None,))[0]=='class'):
                        return None
            current=current.parent
    return row,operation,node
