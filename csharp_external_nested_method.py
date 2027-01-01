"""Bounded exact instance methods on a proved returned nested CLR class."""
from csharp_external_catalog import OWNER, NESTED_OWNER
from csharp_external_property_binding import (
    declared_external_receiver, selected_external_receiver, exact_receiver_reference,
)


def exact_class_conversion(actual, formal, bindings, catalog):
    """Identity or an exact assembly-scoped public class-base path only."""
    if (not isinstance(actual,str) or not OWNER.fullmatch(actual) or actual in bindings.types or
            bindings.external_types.get(actual,(None,))[0] != 'class' or
            not isinstance(formal,dict) or formal.get('TypeKind')!='class' or
            not OWNER.fullmatch(formal.get('MetadataOwner',''))):
        return False
    payload=catalog.catalog
    refs={(r['AssemblyIdentity'],r['ModuleMvid'],r['DefiningReference']['Sha256'])
          for r in payload.get('References',()) if not r['DefiningReference']['EmbedInteropTypes'] and
          'global' in r['DefiningReference']['Aliases']}
    target=(formal['AssemblyIdentity'],formal['ModuleMvid'],formal['DefiningReference']['Sha256'])
    if target not in refs:
        return False
    target_owner=formal['MetadataOwner']
    if actual==target_owner:
        return True
    graph=payload.get('Hierarchy')
    if not isinstance(graph,dict) or graph.get('Format')!='ExternalClassHierarchy/v1':
        return False
    blocked=set(graph['BlockedOwners']) | set(graph['ForwardedOwners'])
    seen=set(); current=actual; previous=None
    while current not in seen and len(seen)<64:
        if current in blocked or current in bindings.types or not OWNER.fullmatch(current):
            return False
        seen.add(current)
        row=graph['Owners'].get(current)
        if not isinstance(row,dict):
            return False
        identity=(row.get('AssemblyIdentity'),row.get('ModuleMvid'),row.get('ReferenceSha256'))
        if identity not in refs:
            return False
        if previous:
            base,prior=previous
            if (base.get('AssemblyIdentity')!=identity[0] or
                    base.get('SameModule') is True and prior!=identity):
                return False
        if current==target_owner:
            return identity==target
        base=row.get('Base')
        if (not isinstance(base,dict) or not isinstance(base.get('MetadataOwner'),str) or
                type(base.get('SameModule')) is not bool):
            return False
        previous=base,identity
        current=base['MetadataOwner']
    return False


def bind_external_nested_invocation(node,receiver,name,method,owner,raw,codec,bindings,aliases,catalog):
    """One exact void instance MethodDef with one proved nominal class argument."""
    payload=getattr(catalog,'catalog',{})
    if (payload.get('NestedMethods') is not True or payload.get('NominalProperties') is not True or
            receiver.type not in ('member_access_expression','element_access_expression')):
        return None
    identity=selected_external_receiver(receiver,method,owner,raw,codec,bindings,aliases,catalog,0)
    if not identity or not NESTED_OWNER.fullmatch(identity['MetadataOwner']):
        return None
    rows=catalog.members(identity['MetadataOwner'],name)
    if len(rows)!=1:
        return None
    row=rows[0]
    formal=row.get('NominalParameterIdentity')
    if (row.get('NestedMethod') is not True or row.get('Kind')!='Method' or
            row.get('Attribution')!='exact' or row.get('IsStatic') is not False or
            row.get('RequiredParameters') is not True or row.get('ReturnType')!='System.Void' or
            not isinstance(formal,dict) or row.get('ParameterTypes')!=[formal.get('MetadataOwner')] or
            row.get('MetadataName')!=name or not exact_receiver_reference(row,identity)):
        return None
    arguments=node.child_by_field_name('arguments')
    values=[arg for arg in arguments.named_children if arg.type!='comment'] if arguments else []
    if len(values)!=1 or values[0].type!='argument' or values[0].child_by_field_name('name'):
        return None
    parts=[child for child in values[0].children if child.type!='comment']
    if len(parts)!=1 or parts[0].type not in ('identifier','member_access_expression','this'):
        return None
    value=parts[0]
    if value.type=='member_access_expression':
        root=value.child_by_field_name('expression')
        if not root or root.type!='this':
            return None
    actual=declared_external_receiver(value,method,owner,raw,codec,bindings,aliases,allow_inferred=False)
    if not actual:
        from csharp_external_source_property import source_external_property_owner
        actual=source_external_property_owner(value,method,owner,raw,codec,bindings,aliases,name,
                                               allow_inferred=False,type_only=True)
    return row if exact_class_conversion(actual,formal,bindings,catalog) else None
