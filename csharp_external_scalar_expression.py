"""Bounded exact compile-time scalar values from already proved operations."""
from csharp_external_method_binding import CLR_TO_SCALAR
from csharp_external_property_binding import external_owner, declared_external_receiver, SCOPE_BLOCKERS, METHOD_KINDS
from csharp_scalar_binding import numeric_literal_type

MAX_DEPTH=12


def scalar_expression_owner(node,method,owner,raw,codec,bindings,aliases,catalog,depth=0):
    if (depth>=MAX_DEPTH or not node or node.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS):
        return None
    cache=getattr(bindings,'external_scalar_expression_cache',None)
    if cache is None:
        bindings.external_scalar_expression_cache=cache={}
    key=(node,method,owner,depth,id(catalog))
    if key not in cache:
        cache[key]=_prove(node,method,owner,raw,codec,bindings,aliases,catalog,depth)
    return cache[key]


def _prove(node,method,owner,raw,codec,bindings,aliases,catalog,depth):
    from csharp_external_method_binding import bind_external_invocation
    from csharp_external_property_binding import bind_external_property
    from csharp_external_indexer_binding import bind_external_indexer
    from csharp_external_source_call import source_call_result

    def recurse(value):
        return scalar_expression_owner(value,method,owner,raw,codec,bindings,aliases,catalog,depth+1)

    def argument(value):
        exact=recurse(value)
        return CLR_TO_SCALAR.get(exact)

    # Existing exact lexical proof, never infer a runtime type.
    if node.type in ('identifier','member_access_expression','invocation_expression'):
        previous=declared_external_receiver(node,method,owner,raw,codec,bindings,aliases,allow_inferred=False)
        if previous in CLR_TO_SCALAR:
            return previous
    if node.type=='invocation_expression':
        value=source_call_result(node,method,owner,raw,codec,bindings,aliases,scalar_value=argument)
        exact=external_owner(value,bindings)
        if exact in CLR_TO_SCALAR:
            return exact
        row=bind_external_invocation(node,method,owner,raw,codec,bindings,aliases,catalog,_depth=depth+1)
        if not row or row.get('Kind')!='Method' or row.get('RequiredParameters') is not True:
            return None
    elif node.type in ('member_access_expression','element_access_expression'):
        selected=(bind_external_property(node,method,owner,raw,codec,bindings,aliases,catalog,_depth=depth+1)
                  if node.type=='member_access_expression' else
                  bind_external_indexer(node,method,owner,raw,codec,bindings,aliases,catalog,_depth=depth+1))
        if not selected or selected[1]!='Read':
            return None
        row=selected[0]
    elif node.type=='parenthesized_expression':
        children=[c for c in node.named_children if c.type!='comment']
        return recurse(children[0]) if len(children)==1 else None
    elif node.type=='binary_expression':
        # Only exact Int32 + / -, not user-defined operators, widening,
        # nullable lifting, dynamic, mixed numeric or arbitrary arithmetic.
        left,right=node.child_by_field_name('left'),node.child_by_field_name('right')
        operator=node.child_by_field_name('operator')
        if (not left or not right or not operator or operator.type not in ('+','-') or
                recurse(left)!='System.Int32' or recurse(right)!='System.Int32'):
            return None
        return external_owner('int',bindings)
    elif node.type in ('string_literal','verbatim_string_literal','raw_string_literal','integer_literal'):
        current=node.parent
        while current and current!=method:
            if current.type in SCOPE_BLOCKERS:
                return None
            current=current.parent
        if current!=method:
            return None
        text=raw[node.start_byte:node.end_byte].decode(codec)
        if node.type=='integer_literal':
            value=numeric_literal_type(node.type,text)
            return external_owner(value,bindings) if value=='int' else None
        return None if text.lower().endswith('u8') else external_owner('string',bindings)
    else:
        return None
    # Selected exact ordinary MethodDef / PropertyDef only. Nominal,
    # delegate/generic results and vector competitor rows cannot enter.
    if (row.get('Attribution')!='exact' or 'ReturnTypeIdentity' in row or
            row.get('GenericOwnerArity') or row.get('LinqExtension') is True):
        return None
    kind=CLR_TO_SCALAR.get(row.get('ReturnType'))
    return external_owner(kind,bindings) if kind else None
