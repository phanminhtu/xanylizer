"""Exact CLI enum constants in fixed-arity ordinary constructor groups."""
import re
from csharp_external_method_binding import (CLR_TO_SCALAR,SCALARS,static_external_qualifier,
                                            explicit_integral_cast_literal)
from csharp_external_property_binding import declared_external_receiver
from csharp_scalar_binding import positional_literal_arguments,numeric_literal_type


def _plain_int(value,raw,codec):
    while value and value.type=='parenthesized_expression':
        children=[c for c in value.named_children if c.type!='comment']
        if len(children)!=1:
            return None
        value=children[0]
    if not value or value.type!='integer_literal':
        return None
    text=raw[value.start_byte:value.end_byte].decode(codec)
    if numeric_literal_type(value.type,text)!='int':
        return None
    text=text.replace('_','')
    radix=16 if text.lower().startswith('0x') else 2 if text.lower().startswith('0b') else 10
    number=int(text,radix)
    return number if 0<=number<=255 else None


def bind_enum_constructor_rows(rows,reference,actual,literal_bytes,domains):
    """All identities, except a representable literal int->byte only when
    every same-arity competitor has that same formal at the converted slot.
    No unconstrained ranking or inferred nominal conversions."""
    if (not actual or not rows or len(actual)!=len(literal_bytes) or
            any(row.get('Kind')!='Method' or row.get('Attribution')!='exact' or
                row.get('Constructor') is not True or row.get('RequiredParameters') is not True or
                row.get('ReturnType')!='System.Void' or row.get('IsStatic') is not False or
                row.get('MetadataOwner')!=reference or row.get('MetadataName')!='.ctor' or
                not isinstance(row.get('NominalParameters'),list) for row in rows)):
        return None
    if any('ConstructorArityBlockers' in row for row in rows):
        blockers=rows[0].get('ConstructorArityBlockers')
        if (not blockers or any(row.get('ConstructorArityBlockers')!=blockers for row in rows) or
                any(b.get('Arity')==len(actual) for b in blockers)):
            return None
    candidates=[row for row in rows if len(row['ParameterTypes'])==len(actual)]
    matches=[]
    for row in candidates:
        proofs=row.get('ConstructorEnumParameters',[])
        formal=row['ParameterTypes']
        if not proofs or row['NominalParameters']!=[p['Index'] for p in proofs]:
            continue
        by_slot={p['Index']:p for p in proofs}
        if any(by_slot[index]!=dict(domains.get(actual[index],{}),Index=index) for index in by_slot):
            continue
        if any(value not in CLR_TO_SCALAR and index not in by_slot for index,value in enumerate(actual)):
            continue
        changed=[i for i,(value,parameter) in enumerate(zip(actual,formal)) if value!=parameter]
        if any(actual[i]!='System.Int32' or formal[i]!='System.Byte' or literal_bytes[i] is None for i in changed):
            continue
        # Every remaining overload is physically accounted for. An exact
        # formal identity dominates any nonidentity conversion, provided
        # converted slots have the same byte target for *all* competitors.
        safe=True
        for competitor in candidates:
            if competitor is row:
                continue
            other=competitor['ParameterTypes']
            if (other==formal or any(other[i]!=formal[i] for i in changed)):
                safe=False
                break
            other_proofs={p['Index']:p for p in competitor.get('ConstructorEnumParameters',())}
            if any(other[i]==formal[i] and other_proofs.get(i)!=by_slot[i] for i in by_slot):
                safe=False
                break
        if safe:
            matches.append(row)
    return matches[0] if len(matches)==1 else None


def bind_external_enum_constructor(node,method,owner,raw,codec,bindings,aliases,catalog,reference):
    # The object type was resolved by the ordinary constructor path. A
    # textual nested source type collision remains opaque in this extension.
    if reference in bindings.qualified_types:
        return None
    rows=catalog.members(reference,'.ctor')
    domains={}
    for row in rows:
        for proof in row.get('ConstructorEnumParameters',()):
            domain=proof['TypeIdentity']['MetadataOwner']
            data={k:v for k,v in proof.items() if k!='Index'}
            if domains.setdefault(domain,data)!=data:
                return None
    if not domains:
        return None

    def scoped(value):
        if value.type=='identifier':
            actual=declared_external_receiver(value,method,owner,raw,codec,bindings,aliases)
            if actual is None:
                actual=declared_external_receiver(value,method,owner,raw,codec,bindings,aliases,
                                                  allow_inferred=False,allow_small_integral=True)
            return CLR_TO_SCALAR.get(actual)
        if value.type!='member_access_expression':
            return None
        qualifier=value.child_by_field_name('expression')
        name=value.child_by_field_name('name')
        if not qualifier or not name or name.type!='identifier':
            return None
        spelling=raw[name.start_byte:name.end_byte].decode(codec)
        if not re.fullmatch(r'[A-Za-z_]\w*',spelling,re.ASCII):
            return None
        target=static_external_qualifier(qualifier,method,owner,raw,codec,bindings,aliases,catalog)
        if (not target or target not in domains or target in bindings.qualified_types or
                not any(f['Name']==spelling for f in domains[target]['Members'])):
            return None
        if raw[qualifier.start_byte:qualifier.end_byte].decode(codec).startswith('global::'):
            namespaces=bindings.namespaces|getattr(bindings,'external_qualifier_namespaces',set())
            parts=target.split('.')
            for i in range(1,len(parts)):
                prefix='.'.join(parts[:i])
                if (prefix not in namespaces or prefix in bindings.types or
                        prefix in bindings.qualified_types or prefix in bindings.external_types):
                    return None
        return '@enum::'+target

    parsed=positional_literal_arguments(node,raw,codec,scoped_value=scoped,
                                        typed_value=lambda value:explicit_integral_cast_literal(value,raw,codec))
    if parsed is None:
        return None
    actual=[]
    for value in parsed:
        if value in SCALARS:
            actual.append(SCALARS[value])
        elif value.startswith('@enum::') and value[7:] in domains:
            actual.append(value[7:])
        else:
            return None
    arguments=node.child_by_field_name('arguments')
    values=[arg for arg in arguments.named_children if arg.type=='argument'] if arguments else []
    if len(values)!=len(actual):
        return None
    literal_bytes=[]
    for arg in values:
        children=[c for c in arg.named_children if c.type!='comment']
        literal_bytes.append(_plain_int(children[0],raw,codec) if len(children)==1 else None)
    return bind_enum_constructor_rows(rows,reference,actual,literal_bytes,domains)
