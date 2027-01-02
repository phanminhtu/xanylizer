"""Opt-in explicit CLI attribute constructor Read, never a second Unknown edge."""
import re

from csharp_external_constructor_binding import bind_external_scalar_constructor
from csharp_external_inherited import qualifier_ancestry_absent
from csharp_scalar_binding import numeric_literal_type

MEMBER_ATTRIBUTE_CONTEXTS = ('field_declaration','property_declaration','method_declaration','constructor_declaration',
                             'event_declaration','event_field_declaration')


def member_attribute_owner(node, types):
    parent=node.parent
    if (not parent or parent.type!='attribute_list' or
            any(c.type=='attribute_target_specifier' for c in parent.named_children)):
        return None
    declaration=parent.parent
    if not declaration or declaration.type not in MEMBER_ATTRIBUTE_CONTEXTS or declaration.has_error:
        return None
    enclosing=[(end-begin,key) for begin,end,key in types if begin<=node.start_byte<end]
    return (declaration,min(enclosing)[1]) if enclosing else None


def _identity(row):
    return row.get('AssemblyIdentity'),row.get('ModuleMvid'),row.get('ReferenceSha256')


def attribute_ancestry(target,row,bindings,catalog):
    """An independently verified assembly-scoped class path to core Attribute."""
    graph=getattr(catalog,'catalog',{}).get('QualifierHierarchy',{})
    owners=graph.get('Owners',{})
    initial=owners.get(target)
    if not initial or _identity(initial)!=(row['AssemblyIdentity'],row['ModuleMvid'],row['DefiningReference']['Sha256']):
        return False
    core=owners.get('System.Object')
    attr=owners.get('System.Attribute')
    if (not core or not attr or _identity(core)!=_identity(attr) or core.get('Base') is not None or
            attr.get('Base')!={'MetadataOwner':'System.Object','AssemblyIdentity':core['AssemblyIdentity'],'SameModule':True}):
        return False
    graph_reject=set(graph.get('BlockedOwners',()))|set(graph.get('ForwardedOwners',()))
    current,seen,previous=target,set(),None
    while current not in seen and len(seen)<64:
        if current in graph_reject or current in bindings.types or bindings.external_types.get(current,(None,))[0]!='class':
            return False
        item=owners.get(current)
        if not item:
            return False
        if previous:
            base,prior=previous
            expected=base.get('AssemblyIdentity')
            if (base.get('SameModule') is True and _identity(item)!=prior or
                    expected!=item['AssemblyIdentity'] and (base.get('SameModule') is True or
                        expected not in item.get('ForwardedVia',()))):
                return False
        if current=='System.Attribute':
            return 'System.Object' not in graph_reject and 'System.Object' not in bindings.types and target!=current
        base=item.get('Base')
        if not isinstance(base,dict):
            return False
        previous=base,_identity(item)
        seen.add(current)
        current=base.get('MetadataOwner')
    return False


def source_type_name_absent(owner,name,bindings,graph):
    """Check every enclosing and base source class for type-name shadow."""
    inventory=getattr(bindings,'external_source_class_names',None)
    if not inventory or name in bindings.simple_type_names:
        return False
    lexical=owner
    while lexical:
        current,seen=lexical,set()
        while current not in seen and len(seen)<64:
            if (current not in bindings.classes or current in bindings.external_types or
                    current not in inventory or inventory[current] is None or
                    current in bindings.incomplete_type_bases or bindings.type_parameters.get(current) or
                    current.startswith('file:') or any(c in current for c in ('<','!','~','?',chr(96))) or
                    (current,name) in bindings.nested_names):
                return False
            seen.add(current)
            if current not in bindings.base_types:
                if not qualifier_ancestry_absent(graph,'System.Object',name,bindings.types):
                    return False
                break
            base=bindings.bases.get(current)
            if not base or any(c in base[1] for c in ('<','!','~','?','[',chr(96))):
                return False
            if base[1].startswith('external::'):
                external=base[1][10:]
                if (bindings.external_types.get(external,(None,))[0]!='class' or
                        not qualifier_ancestry_absent(graph,external,name,bindings.types)):
                    return False
                break
            current=bindings.resolve(base,base=True)
            if not current:
                return False
        else:
            return False
        lexical=lexical.rpartition('+')[0]
    return True


def prefixes(namespace):
    while namespace:
        yield namespace
        namespace=namespace.rpartition('.')[0]
    yield ''


def qualify(prefix,name):
    return prefix+'.'+name if prefix else name


def attribute_type(node,context,owner,raw,codec,bindings,aliases,catalog):
    name=node.child_by_field_name('name')
    if not name or name.type not in ('identifier','qualified_name','alias_qualified_name'):
        return None
    text=raw[name.start_byte:name.end_byte].decode(codec)
    if not re.fullmatch(r'(?:global::)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',text,re.ASCII):
        return None
    global_name=text.startswith('global::')
    parts=text.removeprefix('global::').split('.')
    suffixes=(parts[-1],parts[-1]+'Attribute')
    graph=getattr(catalog,'catalog',{}).get('QualifierHierarchy')
    if (not graph or getattr(bindings,'external_qualifier_namespaces_invalid',False) or
            not hasattr(bindings,'external_qualifier_namespaces')):
        return None
    # The declaration and CLI inventories are immutable during targeted
    # collection. Avoid copying every reference type for each attribute.
    occupied=getattr(bindings,'external_attribute_occupied',None)
    if occupied is None:
        namespaces=bindings.namespaces|bindings.external_qualifier_namespaces
        ambiguous=set(graph.get('BlockedOwners',()))|set(graph.get('ForwardedOwners',()))
        occupied=(namespaces,ambiguous,set(bindings.external_types)|bindings.types|set(bindings.qualified_types)|ambiguous)
        bindings.external_attribute_occupied=occupied
    namespaces,ambiguous,all_types=occupied
    def exists(candidate):
        return candidate in namespaces or candidate in all_types
    # A generic member's type parameters can capture a type position.
    if not global_name and any(c.type=='type_parameter_list' for c in context.named_children):
        return None
    if not global_name and (bindings.static_imports(context) or bindings.global_static_import):
        return None
    name_roots=suffixes if len(parts)==1 else (parts[0],)
    if not global_name:
        ancestry_cache=getattr(bindings,'external_attribute_name_ancestry',None)
        if ancestry_cache is None:
            ancestry_cache=bindings.external_attribute_name_ancestry={}
        for n in name_roots:
            key=owner,n
            if key not in ancestry_cache:
                ancestry_cache[key]=source_type_name_absent(owner,n,bindings,graph)
            if not ancestry_cache[key]:
                return None
    visible=set(prefixes(owner.split('+',1)[0].rpartition('.')[0]))
    if global_name:
        visible={''}
    else:
        current=context
        imports=[('',v) for v in bindings.global_namespaces]
        alias_names=set(bindings.global_aliases)
        while current:
            alias_names.update(aliases.get(current.id,{}))
            imports.extend(bindings.namespace_imports.get(current.id,()))
            current=current.parent
        if any(n in alias_names for n in name_roots):
            return None
        for namespace,imported in imports:
            # Imported namespace spellings may themselves be relative.
            # Require one unshadowed namespace root and all proper segments;
            # we do not guess which similarly named namespace wins.
            segments=imported.split('.')
            root_name=segments[0]
            if root_name in alias_names:
                return None
            roots={qualify(p,root_name) for p in prefixes(namespace) if exists(qualify(p,root_name))}
            if len(roots)!=1:
                return None
            root=roots.pop()
            if root in all_types or root not in namespaces:
                return None
            for segment in segments[1:]:
                root=qualify(root,segment)
                if root not in namespaces or root in all_types:
                    return None
            visible.add(root)
    # Deliberately require a single candidate across all plausible lexical
    # and imported namespaces, not an incomplete approximation of priority.
    if len(parts)>1:
        roots={qualify(p,parts[0]) for p in visible if exists(qualify(p,parts[0]))}
        if roots!={parts[0]}:
            return None
        for i in range(1,len(parts)):
            segment='.'.join(parts[:i])
            if segment not in namespaces or segment in all_types:
                return None
        visible={'.'.join(parts[:-1])}
    candidates={qualify(p,n) for p in visible for n in suffixes if exists(qualify(p,n))}
    if len(candidates)!=1:
        return None
    target=candidates.pop()
    if (target in ambiguous or target in bindings.types or target in bindings.qualified_types or
            target in namespaces or bindings.external_types.get(target,(None,))[0]!='class' or not target.endswith('Attribute')):
        return None
    if not global_name:
        resolved_name='.'.join(parts[:-1]+[target.rsplit('.',1)[-1]])
        if bindings.scoped_type(resolved_name,owner,context,external=True)!=target:
            return None
    return target


def attribute_arguments(node,raw,codec):
    lists=[c for c in node.named_children if c.type=='attribute_argument_list']
    if not lists:
        return ()  # [Attribute] is an explicit zero-argument attribute use.
    if len(lists)!=1:
        return None
    arguments=[]
    for arg in lists[0].named_children:
        if arg.type=='comment':
            continue
        if arg.type!='attribute_argument' or arg.child_by_field_name('name'):
            return None
        values=[c for c in arg.children if c.type!='comment']
        if len(values)!=1:
            return None
        value=values[0]
        spelling=raw[value.start_byte:value.end_byte].decode(codec)
        if value.type in ('string_literal','verbatim_string_literal','raw_string_literal') and not spelling.lower().endswith('u8'):
            arguments.append('System.String')
        elif value.type=='boolean_literal':
            arguments.append('System.Boolean')
        elif value.type=='integer_literal' and numeric_literal_type(value.type,spelling)=='int':
            arguments.append('System.Int32')
        else:
            return None
    return tuple(arguments)


def bind_external_attribute_constructor(node,context,owner,raw,codec,bindings,aliases,catalog):
    if (not node or node.type!='attribute' or node.has_error or
            getattr(catalog,'catalog',{}).get('AttributeConstructors') is not True):
        return None
    name=node.child_by_field_name('name')
    if not name:
        return None
    short=raw[name.start_byte:name.end_byte].decode(codec).rsplit('.',1)[-1].removeprefix('global::')
    names=getattr(catalog,'attribute_type_names',None)
    if names is not None and short not in names and short+'Attribute' not in names:
        return None
    target=attribute_type(node,context,owner,raw,codec,bindings,aliases,catalog)
    if not target:
        return None
    args=attribute_arguments(node,raw,codec)
    row=bind_external_scalar_constructor(catalog,target,args)
    if not row:
        return None
    cache=getattr(bindings,'external_attribute_class_ancestry',None)
    if cache is None:
        cache=bindings.external_attribute_class_ancestry={}
    key=target,row['AssemblyIdentity'],row['ModuleMvid'],row['DefiningReference']['Sha256']
    if key not in cache:
        cache[key]=attribute_ancestry(target,row,bindings,catalog)
    if not cache[key]:
        return None
    # AttributeSyntax, unlike its SimpleNameSyntax child, emits a Read
    # anchored at the complete attribute name start (not the final segment).
    return row,name
