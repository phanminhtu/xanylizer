"""Exact opt-in Enumerable.Where<T> extension declaration and invocation."""
from csharp_external_generic_property_binding import declared_closed_generic_receiver
from csharp_receiver_binding import generic_parts
from csharp_extension_binding import array_lambda_member

OWNER='System.Linq.Enumerable'
SEQ='System.Collections.Generic.IEnumerable{'+chr(96)*2+'0}'
PREDICATES={1:'System.Func{'+chr(96)*2+'0,System.Boolean}',
            2:'System.Func{'+chr(96)*2+'0,System.Int32,System.Boolean}'}


def exact_where_row(row):
    arity=row.get('PredicateArity')
    return (row.get('Kind')=='Method' and row.get('MetadataOwner')==OWNER and row.get('MetadataName')=='Where'
            and row.get('LinqExtension') is True and row.get('IsExtension') is True
            and type(row.get('GenericArity')) is int and row['GenericArity']==1
            and type(arity) is int and arity in PREDICATES and row.get('IsStatic') is True
            and row.get('RequiredParameters') is True and row.get('ReturnType')==SEQ
            and row.get('ParameterTypes')==[SEQ,PREDICATES[arity]]
            and row.get('DocumentationId')=='M:'+OWNER+'.Where'+chr(96)*2+'1('+SEQ+','+PREDICATES[arity]+')')


def bind_external_linq_invocation(node,method,owner,raw,codec,bindings,aliases,catalog):
    payload=getattr(catalog,'catalog',None)
    if not isinstance(payload,dict) or payload.get('LinqExtensions') is not True:
        return None
    call=bindings.grouped_linq_call(node,'Where',1,raw,codec)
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
        element=bindings.nominal_sequence_element('@'+reference[1],'Where')
    else:
        element=bindings.external_interface_sequence_element(reference,'Where')
    ancestry=bindings.framework_receiver_definitions(reference,'Where')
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
    candidates=bindings.framework_where_candidates(node,method,namespaces)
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
