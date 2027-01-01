"""Exact opt-in Enumerable.Where and Select extension declarations and invocations."""
from csharp_external_generic_property_binding import declared_closed_generic_receiver
from csharp_receiver_binding import generic_parts
from csharp_extension_binding import array_lambda_member

OWNER='System.Linq.Enumerable'
SEQ='System.Collections.Generic.IEnumerable{'+chr(96)*2+'0}'
PREDICATES={1:'System.Func{'+chr(96)*2+'0,System.Boolean}',
            2:'System.Func{'+chr(96)*2+'0,System.Int32,System.Boolean}'}
RESULT_SEQ='System.Collections.Generic.IEnumerable{'+chr(96)*2+'1}'
PROJECTIONS={1:'System.Func{'+chr(96)*2+'0,'+chr(96)*2+'1}',
             2:'System.Func{'+chr(96)*2+'0,System.Int32,'+chr(96)*2+'1}'}


def exact_where_row(row):
    arity=row.get('PredicateArity')
    return (row.get('Kind')=='Method' and row.get('MetadataOwner')==OWNER and row.get('MetadataName')=='Where'
            and row.get('LinqExtension') is True and row.get('IsExtension') is True
            and type(row.get('GenericArity')) is int and row['GenericArity']==1
            and type(arity) is int and arity in PREDICATES and 'ProjectionArity' not in row and row.get('IsStatic') is True
            and row.get('RequiredParameters') is True and row.get('ReturnType')==SEQ
            and row.get('ParameterTypes')==[SEQ,PREDICATES[arity]]
            and row.get('DocumentationId')=='M:'+OWNER+'.Where'+chr(96)*2+'1('+SEQ+','+PREDICATES[arity]+')')


def exact_select_row(row):
    arity=row.get('ProjectionArity')
    return (row.get('Kind')=='Method' and row.get('MetadataOwner')==OWNER and row.get('MetadataName')=='Select'
            and row.get('LinqExtension') is True and row.get('IsExtension') is True
            and type(row.get('GenericArity')) is int and row['GenericArity']==2
            and type(arity) is int and arity in PROJECTIONS and 'PredicateArity' not in row and row.get('IsStatic') is True
            and row.get('RequiredParameters') is True and row.get('ReturnType')==RESULT_SEQ
            and row.get('ParameterTypes')==[SEQ,PROJECTIONS[arity]]
            and row.get('DocumentationId')=='M:'+OWNER+'.Select'+chr(96)*2+'2('+SEQ+','+PROJECTIONS[arity]+')')


def select_candidates(bindings,node,method,namespaces,reference,ancestry):
    tick=chr(96)
    enumerable='System.Collections.Generic.IEnumerable'+tick+'1'
    row_collection='System.Data.EnumerableRowCollection'+tick+'1'
    typed='System.Data.TypedTableBase'+tick+'1'
    parallel='System.Linq.ParallelQuery'+tick+'1'
    queryable='System.Linq.IQueryable'+tick+'1'
    immutable='System.Collections.Immutable.ImmutableArray'+tick+'1'
    fn2='System.Func'+tick+'2<$0,$1>'
    fn3='System.Func'+tick+'3<$0,#int,$1>'
    expr='System.Linq.Expressions.Expression'+tick+'1'
    def sig(source,result,fn):
        return 2,result+'<$1>',(source+'<$0>',fn)
    expected={
        'System.Data.EnumerableRowCollectionExtensions':(sig(row_collection,row_collection,fn2),),
        'System.Data.TypedTableBaseExtensions':(sig(typed,row_collection,fn2),),
        OWNER:(sig(enumerable,enumerable,fn2),sig(enumerable,enumerable,fn3)),
        'System.Linq.ParallelEnumerable':(sig(parallel,parallel,fn2),sig(parallel,parallel,fn3)),
        'System.Linq.Queryable':(sig(queryable,queryable,expr+'<'+fn2+'>'),sig(queryable,queryable,expr+'<'+fn3+'>')),
        'System.Linq.ImmutableArrayExtensions':(sig(immutable,enumerable,fn2),),
    }
    candidates=bindings.framework_extension_candidates('Select',node,method,namespaces,expected)
    if not candidates or OWNER not in candidates:
        return None
    parts=generic_parts(reference[1])
    definition=parts[0][10:]
    kind=bindings.external_types.get(definition,(None,))[0]
    rivals={'System.Data.EnumerableRowCollectionExtensions':row_collection,
            'System.Data.TypedTableBaseExtensions':typed,
            'System.Linq.ParallelEnumerable':parallel,
            'System.Linq.Queryable':queryable,
            'System.Linq.ImmutableArrayExtensions':immutable}
    if enumerable not in ancestry or ancestry.intersection(rivals.values()):
        return None
    def operator_free(names):
        return all(bindings.external_types[n][0]=='interface' or
                   bindings.external_types[n][0] in ('class','struct') and
                   len(bindings.external_types[n])>14 and bindings.external_types[n][14] is False
                   for n in names)
    # An exact closed interface receiver cannot have a user conversion to
    # unrelated class/struct; a concrete List receiver requires both full
    # ancestry and operator absence on every visible nominal rival.
    if kind not in ('class','interface') or kind=='class' and not operator_free(ancestry):
        return None
    for candidate,target in rivals.items():
        if candidate not in candidates:
            continue
        if kind=='interface':
            expected_kind='interface' if target==queryable else 'struct' if target==immutable else 'class'
            if target in bindings.types or bindings.external_types.get(target,(None,))[0]!=expected_kind:
                return None
        else:
            other=bindings.grouped_linq_ancestry(target)
            if not other or definition in other or not operator_free(other):
                return None
    return candidates


def select_projection_type(body,names,element,owner,raw,codec,bindings):
    """Only exact expression-bodied scalar TResult, without opaque conversions."""
    from csharp_method_candidates import SCALAR_TYPES
    from csharp_scalar_binding import numeric_literal_type, numeric_expression_type
    primitives=SCALAR_TYPES|{'object'}
    def label(n):
        return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n and n.type=='identifier' else None
    def infer(n):
        if not n or n.has_error:
            return None
        if n.type=='parenthesized_expression':
            children=[c for c in n.named_children if c.type!='comment']
            return infer(children[0]) if len(children)==1 else None
        name=label(n)
        if name==names[0] and element.startswith('#') and element[1:] in primitives:
            return element[1:]
        if len(names)==2 and name==names[1]:
            return 'int'
        if n.type in ('integer_literal','real_literal'):
            return numeric_literal_type(n.type,raw[n.start_byte:n.end_byte].decode(codec))
        if n.type in ('string_literal','verbatim_string_literal','raw_string_literal'):
            return None if raw[n.start_byte:n.end_byte].decode(codec).lower().endswith('u8') else 'string'
        if n.type=='boolean_literal':
            return 'bool'
        if n.type=='character_literal':
            return 'char'
        if n.type=='member_access_expression':
            result=array_lambda_member(n,names[0],'@'+element,owner,raw,codec,bindings)
            return result if result in primitives else None
        if n.type=='binary_expression':
            op=n.child_by_field_name('operator')
            left,right=n.child_by_field_name('left'),n.child_by_field_name('right')
            if op and op.type in ('==','!=','>','>=','<','<=') and infer(left)==infer(right)=='int':
                return 'bool'
        if n.type in ('binary_expression','prefix_unary_expression'):
            # Intrinsic arithmetic only, no opaque method calls, casts,
            # indexers, overloaded getters/conversions or string concat.
            return numeric_expression_type(n,infer)
        return None
    return infer(body)


def bind_external_linq_invocation(node,method,owner,raw,codec,bindings,aliases,catalog):
    payload=getattr(catalog,'catalog',None)
    if not isinstance(payload,dict) or payload.get('LinqExtensions') is not True:
        return None
    function=node.child_by_field_name('function') if node else None
    member=function.child_by_field_name('name') if function and function.type=='member_access_expression' else None
    operation=raw[member.start_byte:member.end_byte].decode(codec) if member and member.type=='identifier' else ''
    if operation not in ('Where','Select'):
        return None
    call=bindings.grouped_linq_call(node,operation,1,raw,codec)
    if not call:
        return None
    source,(selector,)=call
    proved=declared_closed_generic_receiver(source,method,owner,raw,codec,bindings,aliases,include_reference=True)
    if not proved or proved[1]!=1:
        return None
    defname=proved[0]
    reference=(owner,proved[2][1:])
    parts=generic_parts(reference[1]) if reference else None
    if not parts or parts[0]!='external::'+defname or len(parts[1])!=1:
        return None
    if defname=='System.Collections.Generic.List'+chr(96)+'1':
        element=bindings.nominal_sequence_element('@'+reference[1],operation)
    else:
        element=bindings.external_interface_sequence_element(reference,operation)
    ancestry=bindings.framework_receiver_definitions(reference,operation)
    if not element or not ancestry:
        return None
    tick=chr(96)
    alternatives={'System.Data.EnumerableRowCollection'+tick+'1','System.Data.TypedTableBase'+tick+'1',
                  'System.Linq.ParallelQuery'+tick+'1','System.Linq.IQueryable'+tick+'1',
                  'System.Collections.Immutable.ImmutableArray'+tick+'1'}
    if ancestry.intersection(alternatives):
        return None
    namespaces=bindings.grouped_linq_namespaces(node,owner,raw,codec)
    if not namespaces or 'System.Linq' not in namespaces:
        return None
    candidates=(bindings.framework_where_candidates(node,method,namespaces) if operation=='Where' else
                select_candidates(bindings,node,method,namespaces,reference,ancestry))
    if not candidates or OWNER not in candidates:
        return None
    if selector.type!='lambda_expression' or selector.has_error or any(c.type in ('async','static') for c in selector.children):
        return None
    params,body=selector.child_by_field_name('parameters'),selector.child_by_field_name('body')
    if not params or not body:
        return None
    if params.type=='implicit_parameter':
        names=[raw[params.start_byte:params.end_byte].decode(codec).removeprefix('@')]
    elif params.type=='parameter_list':
        children=[c for c in params.named_children if c.type!='comment']
        if len(children) not in (1,2) or any(c.type!='parameter' or len(c.children)!=1 or
                not c.child_by_field_name('name') or c.children[0].type!='identifier' for c in children):
            return None
        names=[raw[c.start_byte:c.end_byte].decode(codec).removeprefix('@') for c in children]
    else:
        return None
    if len(set(names))!=len(names):
        return None
    if operation=='Select':
        if not select_projection_type(body,names,element,owner,raw,codec,bindings):
            return None
        rows=catalog.members(OWNER,'Select','Method')
        if len(rows)!=2 or not all(exact_select_row(r) for r in rows) or {r['ProjectionArity'] for r in rows}!={1,2}:
            return None
        return next(r for r in rows if r['ProjectionArity']==len(names))
    def label(n):
        return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n and n.type=='identifier' else None
    # Prove simple expression-bodied boolean predicates without any opaque
    # contextual inference; exact scalar comparison or exact bool getter.
    applicable=(body.type=='boolean_literal' or element=='#bool' and label(body)==names[0] or
                array_lambda_member(body,names[0],'@'+element,owner,raw,codec,bindings)=='bool')
    if not applicable and body.type=='binary_expression':
        from csharp_scalar_binding import numeric_literal_type
        op=body.child_by_field_name('operator')
        left,right=body.child_by_field_name('left'),body.child_by_field_name('right')
        integer_names=set(names[1:])
        if element=='#int':
            integer_names.add(names[0])
        if op and op.type in ('==','!=','>','>=','<','<=') and left and right:
            applicable=any(label(a) in integer_names and b.type=='integer_literal' and
                           numeric_literal_type(b.type,raw[b.start_byte:b.end_byte].decode(codec))=='int'
                           for a,b in ((left,right),(right,left)))
    if not applicable:
        return None
    rows=catalog.members(OWNER,'Where','Method')
    if len(rows)!=2 or not all(exact_where_row(r) for r in rows) or {r['PredicateArity'] for r in rows}!={1,2}:
        return None
    return next(r for r in rows if r['PredicateArity']==len(names))
