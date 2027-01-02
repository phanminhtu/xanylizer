"""Bounded exact compile-time scalar values from already proved operations."""
from csharp_external_method_binding import CLR_TO_SCALAR
from csharp_external_property_binding import external_owner, declared_external_receiver, SCOPE_BLOCKERS, METHOD_KINDS
from csharp_scalar_binding import numeric_literal_type

MAX_DEPTH=12

CONVERT_FORMALS=frozenset(('#object','#bool','#char','#sbyte','#byte','#short','#ushort',
    '#int','#uint','#long','#ulong','#float','#double','#string','System.Decimal','System.DateTime'))
CONVERT_SIGNATURES=({(value,) for value in CONVERT_FORMALS} |
    {(value,'System.IFormatProvider') for value in CONVERT_FORMALS} |
    {(value,'#int') for value in ('#byte','#short','#int','#long')})


def exact_convert_string_group(group):
    """Both desktop and modern CLR ordinary Convert.ToString group, in full."""
    return (isinstance(group,(list,tuple)) and len(group)==len(CONVERT_SIGNATURES) and
        all(isinstance(row,(list,tuple)) and len(row)==3 and type(row[0]) is int and
            row[0]==0 and row[1]=='#string' and isinstance(row[2],(tuple,list)) and
            all(isinstance(formal,str) for formal in row[2]) for row in group) and
        {tuple(row[2]) for row in group}==CONVERT_SIGNATURES)


def convert_string_result(node,method,owner,raw,codec,bindings,aliases,catalog,recurse):
    """Receiver type only, no inner edge: exact one-argument static conversion.

    Every complete MethodDef group signature returns String. Require a fixed
    exact one-formal argument identity too, never infer conversion/params,
    unknown nominal or user-defined applicability.
    """
    from csharp_external_method_binding import static_external_qualifier
    from csharp_scalar_binding import positional_literal_arguments
    function=node.child_by_field_name('function')
    if not function or function.type!='member_access_expression':
        return None
    qualifier,name=function.child_by_field_name('expression'),function.child_by_field_name('name')
    if (not qualifier or not name or name.type!='identifier' or
            raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')!='ToString'):
        return None
    current=node.parent
    while current and current!=method:
        if current.type in SCOPE_BLOCKERS or current.type in ('conditional_access_expression','member_binding_expression'):
            return None
        current=current.parent
    if current!=method or bindings.qualified_types.get('System.Convert') or 'System' in bindings.types:
        return None
    if static_external_qualifier(qualifier,method,owner,raw,codec,bindings,aliases,catalog)!='System.Convert':
        return None
    info=bindings.external_types.get('System.Convert',())
    group=info[37].get('ToString') if len(info)>37 and isinstance(info[37],dict) else None
    if (not info or info[0]!='class' or info[1][:1]!=('System.Object',) or
            'System.Convert' in bindings.types or not exact_convert_string_group(group)):
        return None

    def value(operand):
        exact=declared_external_receiver(operand,method,owner,raw,codec,bindings,aliases,
                                        allow_inferred=False,allow_small_integral=True)
        if exact=='System.Decimal':
            return 'decimal'
        if exact=='System.DateTime':
            return '@external::System.DateTime'
        return CLR_TO_SCALAR.get(exact or recurse(operand))

    args=positional_literal_arguments(node,raw,codec,scoped_value=value,invocation_value=value,
                                     binary_value=value,allow_element=True)
    if args is None or len(args)!=1:
        return None
    argument=args[0]
    formal= 'System.Decimal' if argument=='decimal' else 'System.DateTime' if argument=='@external::System.DateTime' else '#'+argument
    if formal not in CONVERT_FORMALS:
        return None
    return external_owner('string',bindings)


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
        converted=convert_string_result(node,method,owner,raw,codec,bindings,aliases,catalog,recurse)
        if converted:
            return converted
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
