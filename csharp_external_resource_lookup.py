"""Exact bounded ResourceManager.GetObject group; no general nominal conversion."""
from csharp_receiver_binding import local_names, static_scope
from csharp_scalar_binding import positional_literal_arguments

OWNER='System.Resources.ResourceManager'
METHOD='GetObject'
CULTURE='System.Globalization.CultureInfo'
STRING='System.String'


def resource_row_shape(row):
    if (row.get('ResourceObjectGroup') is not True or row.get('MetadataOwner')!=OWNER or
            row.get('MetadataName')!=METHOD or row.get('Kind')!='Method' or
            row.get('Attribution')!='exact' or row.get('IsStatic') is not False or
            row.get('RequiredParameters') is not True or row.get('ReturnType')!='System.Object' or
            type(row.get('MetadataToken')) is not int or not 0x06000001<=row['MetadataToken']<=0x06ffffff or
            any(k in row for k in ('Constructor','Indexer','NestedMethod','LinqExtension','TrimGroup',
                                   'SelfTypeToken','GenericOwnerArity','OwnerParameterSlots','ReturnTypeIdentity',
                                   'NominalParameters','NominalParameterIdentity'))):
        return False
    args=row.get('ParameterTypes')
    if args not in ([STRING],[STRING,CULTURE]):
        return False
    if row.get('DocumentationId')!='M:'+OWNER+'.'+METHOD+'('+','.join(args)+')':
        return False
    if args==[STRING]:
        return 'CultureTypeIdentity' not in row
    proof=row.get('CultureTypeIdentity')
    return (isinstance(proof,dict) and proof.get('MetadataOwner')==CULTURE and
            proof.get('Attribution')=='exact' and proof.get('TypeKind')=='class' and
            type(proof.get('MetadataToken')) is int and 0x02000001<=proof['MetadataToken']<=0x02ffffff and
            'EnclosingTypeTokens' not in proof and
            all(proof.get(k)==row.get(k) for k in ('DefiningReference','AssemblyIdentity','ModuleMvid')))


def complete_resource_group(rows):
    if not isinstance(rows,(tuple,list)) or len(rows)!=2 or not all(resource_row_shape(r) for r in rows):
        return False
    first,second=rows
    return ({tuple(r['ParameterTypes']) for r in rows}=={(STRING,),(STRING,CULTURE)} and
            first['MetadataToken']!=second['MetadataToken'] and
            all(first.get(k)==second.get(k) for k in ('DefiningReference','AssemblyIdentity','ModuleMvid')))


def exact_own_static_value(node,method,owner,raw,codec,bindings,aliases):
    """An ordinary same-owner readable static field/property, never an inferred value."""
    from csharp_external_property_binding import METHOD_KINDS,SCOPE_BLOCKERS,spelling,external_owner
    if (not node or node.type!='identifier' or node.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS or not static_scope(method,raw,codec)):
        return None
    name=spelling(node,raw,codec)
    if not name or not name.isidentifier():
        return None
    current=node.parent
    while current and current!=method:
        if current.type in SCOPE_BLOCKERS:
            return None
        current=current.parent
    names=local_names(method,raw,codec)
    inventory=getattr(bindings,'external_source_class_names',{})
    if (current!=method or names is None or name in names or owner not in bindings.classes or
            owner in bindings.external_types or owner in bindings.incomplete_type_bases or
            bindings.type_parameters.get(owner) or '+' in owner or owner.startswith('file:') or
            any(name in scope for scope in aliases.values()) or inventory.get(owner) is None or
            name not in inventory[owner]):
        return None
    key=(owner,name)
    row=bindings.scalar_members.get(key)
    if (not row or not row[1] or not row[2] or key in bindings.nested_names or key in bindings.method_returns):
        return None
    value=bindings.scalar_member(owner,name,owner,True)
    return external_owner(value,bindings) if value==row[0] else None


def bind_resource_invocation(node,receiver,method,owner,raw,codec,bindings,aliases,catalog):
    from csharp_external_property_binding import declared_external_receiver
    from csharp_external_method_binding import CLR_TO_SCALAR
    payload=getattr(catalog,'catalog',{})
    if payload.get('NominalProperties') is not True or not catalog.members(OWNER,METHOD):
        return None
    reference=declared_external_receiver(receiver,method,owner,raw,codec,bindings,aliases)
    if not reference:
        reference=exact_own_static_value(receiver,method,owner,raw,codec,bindings,aliases)
    if not reference:
        return None
    rows=catalog.members(reference,METHOD)
    if not rows and METHOD in (payload.get('Hierarchy') or {}).get('Names',()):
        resolver=getattr(catalog,'inherited_method_group',None)
        rows=resolver(reference,METHOD,bindings.types) if resolver else None
    if not rows or not complete_resource_group(rows):
        return None

    def scoped(value):
        if value.type!='identifier':
            return None
        reference=declared_external_receiver(value,method,owner,raw,codec,bindings,aliases)
        if not reference:
            reference=exact_own_static_value(value,method,owner,raw,codec,bindings,aliases)
        return CULTURE if reference==CULTURE else CLR_TO_SCALAR.get(reference)

    args=positional_literal_arguments(node,raw,codec,scoped_value=scoped)
    if args not in (['string'],['string',CULTURE]):
        return None
    formals=[STRING] if len(args)==1 else [STRING,CULTURE]
    selected=[r for r in rows if r['ParameterTypes']==formals]
    # No null conversion, inferred subclasses, optional arguments or
    # same-spelled user types. Both complete exact signatures remain cataloged.
    return selected[0] if len(selected)==1 and (len(args)==1 or
        bindings.external_types.get(CULTURE,(None,))[0]=='class' and CULTURE not in bindings.types) else None
