"""Opt-in ordinary direct CLI method selection; never changes V2 edges."""
import re

from csharp_scalar_binding import positional_literal_arguments
from csharp_receiver_binding import local_names, anonymous_shadows

# Intrinsic aliases only. Exclude native integers, dynamic, nullable, generic,
# array and nominal-conversion arguments from this first exact binding mode.
SCALARS = {
    'bool': 'System.Boolean', 'char': 'System.Char',
    'sbyte': 'System.SByte', 'byte': 'System.Byte',
    'short': 'System.Int16', 'ushort': 'System.UInt16',
    'int': 'System.Int32', 'uint': 'System.UInt32',
    'long': 'System.Int64', 'ulong': 'System.UInt64',
    'float': 'System.Single', 'double': 'System.Double',
    'string': 'System.String', 'object': 'System.Object',
}
CLR_TO_SCALAR = {value: key for key, value in SCALARS.items()}


def bind_external_scalar_method(catalog, reference, name, argument_types, static=False, proven_rows=None):
    """Select one exact all-identity, fixed-arity public ordinary signature.

    A complete direct declared group proves no inherited or extension
    candidate can win over an applicable ordinary direct method. No
    fallback to inherited groups or conversion-based overload selection.
    """
    if argument_types is None or any(value not in CLR_TO_SCALAR for value in argument_types):
        return None
    rows = catalog.members(reference, name) if proven_rows is None else proven_rows
    if (reference,name)==('System.Resources.ResourceManager','GetObject') and rows and any('ResourceObjectGroup' in r for r in rows):
        from csharp_external_resource_lookup import complete_resource_group
        matches=[r for r in rows if tuple(r['ParameterTypes'])==tuple(argument_types)]
        return matches[0] if not static and complete_resource_group(rows) and len(matches)==1 else None
    if (reference,name)==('System.String','Trim') or rows and any(
            'TrimGroup' in row or 'TrimGroupSize' in row for row in rows):
        from csharp_external_trim import bind_trim
        return bind_trim(rows,argument_types,static) if (reference,name)==('System.String','Trim') else None
    if not rows or any(row.get('Kind') != 'Method' or row.get('Attribution') != 'exact' or
                       row.get('RequiredParameters') is not True or
                       row.get('MetadataOwner') != reference or row.get('MetadataName') != name
                       for row in rows):
        return None
    # Same-owner CLI TypeDef signatures support exact static returns
    # and nominal formals in ordinary methods. Instance nominal
    # returns remain unsupported. Actual arguments stay intrinsic-only;
    # a nominal formal is a competitor, never a conversion.
    for row in rows:
        nominal = {value for value in [row.get('ReturnType'), *row['ParameterTypes']]
                   if value not in CLR_TO_SCALAR and value not in ('System.Void', 'System.IntPtr', 'System.UIntPtr')}
        if nominal:
            token = row.get('SelfTypeToken')
            if (nominal != {reference} or row.get('IsStatic') is not static or
                    not static and row.get('ReturnType') == reference or
                    type(token) is not int or not 0x02000001 <= token <= 0x02ffffff or
                    row.get('SelfTypeKind') not in ('class', 'struct')):
                return None
    self_identities = {(row.get('SelfTypeToken'), row.get('SelfTypeKind')) for row in rows
                       if 'SelfTypeToken' in row}
    if len(self_identities) > 1:
        return None
    # The catalog rejects unsupported signatures. Block even a same-shape
    # static competitor rather than trying to prove language-specific hiding.
    matches = [row for row in rows if tuple(row['ParameterTypes']) == tuple(argument_types)]
    return matches[0] if len(matches) == 1 and matches[0].get('IsStatic') is static else None


def bind_unique_static_int_widening(catalog, reference, name, argument_types, rows):
    """A complete fixed-arity static group, with one candidate and only exact
    primitive small-integral to Int32 widening. No conversion tie-breaking."""
    if not argument_types or not rows:
        return None
    if any(row.get('Kind') != 'Method' or row.get('Attribution') != 'exact' or
           row.get('RequiredParameters') is not True or row.get('MetadataOwner') != reference or
           row.get('MetadataName') != name for row in rows):
        return None
    candidates = [row for row in rows if len(row['ParameterTypes']) == len(argument_types)]
    if len(candidates) != 1 or candidates[0].get('IsStatic') is not True:
        return None
    formals = tuple(candidates[0]['ParameterTypes'])
    if tuple(argument_types) == formals or any(
            actual != formal and (formal != 'System.Int32' or actual not in
                ('System.Byte','System.SByte','System.Int16','System.UInt16'))
            for actual, formal in zip(argument_types, formals)):
        return None
    # Reuse full ordinary signature/nominal competitor validation.
    return bind_external_scalar_method(catalog, reference, name, formals, static=True, proven_rows=rows)


def complete_static_qualifier_ancestry(bindings, owner, name, catalog):
    """Prove source class and exact CLR ancestor member/type-name absence."""
    from csharp_external_inherited import qualifier_ancestry_absent
    inventory=getattr(bindings,'external_source_class_names',None)
    graph=getattr(catalog,'catalog',{}).get('QualifierHierarchy') if catalog else None
    if not inventory or not graph:
        return False
    current,seen=owner,set()
    while current not in seen and len(seen)<64:
        if (current not in bindings.classes or current not in inventory or inventory[current] is None or
                current in bindings.external_types or current in bindings.incomplete_type_bases or
                bindings.type_parameters.get(current) or current.startswith('file:') or
                any(c in current for c in ('+','<','!','~','?',chr(96))) or
                name in inventory[current] or (current,name) in bindings.nested_names or
                (current,name) in bindings.scalar_members or (current,name) in bindings.method_returns or
                (current,name) in bindings.members):
            return False
        seen.add(current)
        if current not in bindings.base_types:
            return qualifier_ancestry_absent(graph,'System.Object',name,bindings.types)
        reference=bindings.bases.get(current)
        if not reference or any(c in reference[1] for c in ('<','!','~','?','[',chr(96))):
            return False
        if reference[1].startswith('external::'):
            external=reference[1][10:]
            return (external not in bindings.types and bindings.external_types.get(external,(None,))[0]=='class' and
                    qualifier_ancestry_absent(graph,external,name,bindings.types))
        current=bindings.resolve(reference,base=True)
    return False


def record_qualifier_namespaces(bindings, node, raw, codec):
    """Record even empty source namespace declarations for exact root lookup."""
    names=getattr(bindings,'external_qualifier_namespaces',None)
    if names is None:
        bindings.external_qualifier_namespaces=names=set()
    if getattr(bindings,'external_qualifier_namespaces_invalid',False):
        return
    parts=[]; current=node
    while current:
        if current.type in ('namespace_declaration','file_scoped_namespace_declaration'):
            name=current.child_by_field_name('name')
            value=raw[name.start_byte:name.end_byte].decode(codec) if name else ''
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',value,flags=re.ASCII):
                bindings.external_qualifier_namespaces_invalid=True
                return
            parts.append(value)
        current=current.parent
    value='.'.join(reversed(parts))
    while value:
        names.add(value)
        value=value.rpartition('.')[0]


def qualified_static_type(node,method,owner,raw,codec,bindings,aliases,catalog,*,type_position=False):
    """An ordinary all-namespace CLR qualifier with complete root absence."""
    text=raw[node.start_byte:node.end_byte].decode(codec)
    if (not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+',text,flags=re.ASCII) or
            not catalog or not getattr(catalog,'catalog',{}).get('QualifierHierarchy') or
            method.type not in ('method_declaration','constructor_declaration') or
            owner not in bindings.classes or '+' in owner or '`' in owner or
            bindings.static_imports(method) or bindings.global_static_import or
            getattr(bindings,'external_qualifier_namespaces_invalid',False) or
            not hasattr(bindings,'external_qualifier_namespaces')):
        return None
    # Every proper segment must be a namespace, not a nested/opaque type.
    segments=text.split('.')
    root_name=segments[0]
    if type_position and any(c.type=='type_parameter_list' for c in method.named_children):
        return None
    namespaces=bindings.namespaces|bindings.external_qualifier_namespaces
    if root_name in bindings.simple_type_names or root_name in bindings.global_aliases:
        return None
    for i in range(1,len(segments)):
        prefix='.'.join(segments[:i])
        if prefix not in namespaces or prefix in bindings.types or prefix in bindings.external_types:
            return None
    if text not in bindings.external_types or text in bindings.types or text in namespaces:
        return None
    # A nearer namespace or imported type may capture the first segment.
    lexical=owner.rpartition('.')[0]
    while lexical:
        prefix=lexical+'.'+root_name
        if prefix in namespaces or prefix in bindings.types or prefix in bindings.external_types:
            return None
        lexical=lexical.rpartition('.')[0]
    current=node.parent
    imports=set(bindings.global_namespaces)
    while current:
        if root_name in aliases.get(current.id,{}):
            return None
        for namespace,imported in bindings.namespace_imports.get(current.id,()):
            scopes=[imported]
            while namespace:
                scopes.append(namespace+'.'+imported)
                namespace=namespace.rpartition('.')[0]
            imports.update(scopes)
        current=current.parent
    if any(imported+'.'+root_name in namespaces or imported+'.'+root_name in bindings.types or
           imported+'.'+root_name in bindings.external_types for imported in imports):
        return None
    root=node
    while root.type==('qualified_name' if type_position else 'member_access_expression'):
        root=root.child_by_field_name('qualifier' if type_position else 'expression')
        if not root:
            return None
    if root.type!='identifier' or raw[root.start_byte:root.end_byte].decode(codec)!=root_name:
        return None
    local,anonymous=local_names(method,raw,codec),anonymous_shadows(root,method,raw,codec)
    if (local is None or anonymous is None or root_name in local or root_name in anonymous or
            bindings.receiver(root,method,owner,raw,codec,aliases) or
            not complete_static_qualifier_ancestry(bindings,owner,root_name,catalog)):
        return None
    found=bindings.reference(node,owner,method,raw,codec,aliases)
    return text if found and found[1]=='external::'+text else None


def explicit_integral_cast_literal(node, raw, codec):
    """Exact chain of intrinsic constant casts with no overflow at any step."""
    ranges={'byte':(0,255),'sbyte':(-128,127),'short':(-32768,32767),'ushort':(0,65535),
            'int':(-2147483648,2147483647),'uint':(0,4294967295),
            'long':(-9223372036854775808,9223372036854775807),'ulong':(0,18446744073709551615)}
    def infer(n,depth=0):
        if not n or n.has_error or depth>24:
            return None
        if n.type=='parenthesized_expression':
            children=[c for c in n.named_children if c.type!='comment']
            return infer(children[0],depth+1) if len(children)==1 else None
        if n.type=='integer_literal':
            from csharp_scalar_binding import numeric_literal_type
            text=raw[n.start_byte:n.end_byte].decode(codec)
            kind=numeric_literal_type(n.type,text)
            if kind not in ('int','long'):
                return None
            digits=text.replace('_','').rstrip('lL')
            radix=16 if digits.lower().startswith('0x') else 2 if digits.lower().startswith('0b') else 10
            return kind,int(digits,radix)
        if n.type!='cast_expression':
            return None
        kind=n.child_by_field_name('type')
        value=n.child_by_field_name('value')
        spelling=raw[kind.start_byte:kind.end_byte].decode(codec) if kind and kind.type=='predefined_type' else ''
        if spelling not in ranges:
            return None
        actual=infer(value,depth+1)
        if not actual or not ranges[spelling][0]<=actual[1]<=ranges[spelling][1]:
            return None
        return spelling,actual[1]
    result=infer(node)
    return result[0] if result and node.type=='cast_expression' else None


def direct_auto_property_initializer(receiver, prop):
    """A simple qualified getter used as an auto-property's whole initializer.

    Accessor bodies, expression-bodied properties and any intermediate runtime
    scope are outside this proof. The syntax alone proves only the context,
    never the actual qualifier's declaration identity.
    """
    if (not receiver or not prop or prop.type != 'property_declaration' or prop.has_error or
            not receiver.parent or receiver.parent.type != 'member_access_expression' or
            receiver.parent != prop.child_by_field_name('value') or
            receiver.parent.child_by_field_name('expression') != receiver):
        return False
    accessors = prop.child_by_field_name('accessors')
    if not accessors or not any(c.type == '=' for c in prop.children):
        return False
    declared = []
    for accessor in accessors.named_children:
        if accessor.type == 'comment':
            continue
        if accessor.type != 'accessor_declaration' or any(c.type not in (
                'get','set','init',';','modifier','attribute_list','comment') for c in accessor.children):
            return False
        kinds = [c.type for c in accessor.children if c.type in ('get','set','init')]
        if len(kinds) != 1 or sum(c.type == ';' for c in accessor.children) != 1:
            return False
        declared.append(kinds[0])
    return set(declared) in ({'get'}, {'get','set'}, {'get','init'}) and len(declared) == len(set(declared))


def static_external_qualifier(node, method, owner, raw, codec, bindings, aliases, catalog=None):
    """Exact keyword/global:: qualifier, or an unshadowed simple CLI type."""
    if not node or node.has_error or not method or method.has_error:
        return None
    text = raw[node.start_byte:node.end_byte].decode(codec)
    if node.type == 'predefined_type':
        reference = SCALARS.get(text)
    elif node.type in ('member_access_expression', 'alias_qualified_name') and re.fullmatch(
            r'global::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', text, flags=re.ASCII):
        reference = text[8:]
    elif node.type == 'member_access_expression':
        reference = qualified_static_type(node,method,owner,raw,codec,bindings,aliases,catalog)
    elif node.type == 'identifier':
        # Only ordinary top-level source classes, no partial/unknown external
        # base search or nested source type lookup. The declaration prepass
        # inventories all ordinary fields/properties/events/method groups.
        auto_initializer = direct_auto_property_initializer(node, method)
        if (not re.fullmatch(r'[A-Za-z_]\w*', text, flags=re.ASCII) or
                method.type not in ('method_declaration', 'constructor_declaration') and not auto_initializer or
                owner not in bindings.classes or
                owner in bindings.incomplete_type_bases or '+' in owner or '`' in owner or
                text in bindings.simple_type_names or text in bindings.global_aliases or
                bindings.static_imports(method) or bindings.global_static_import):
            return None
        local, anonymous = local_names(method, raw, codec), anonymous_shadows(node, method, raw, codec)
        if local is None or anonymous is None or text in local or text in anonymous:
            return None
        current = node.parent
        while current:
            if text in aliases.get(current.id, {}):
                return None
            current = current.parent
        if bindings.receiver(node, method, owner, raw, codec, aliases):
            return None
        if auto_initializer:
            if (getattr(bindings, 'external_qualifier_namespaces_invalid', False) or
                    not hasattr(bindings, 'external_qualifier_namespaces') or
                    any(namespace.rsplit('.', 1)[-1] == text for namespace in
                        bindings.namespaces | bindings.external_qualifier_namespaces)):
                return None
        if auto_initializer or owner in bindings.base_types:
            if not complete_static_qualifier_ancestry(bindings,owner,text,catalog):
                return None
        elif (not bindings.unshadowed_qualifier(owner,text,require_type_name=False) or
              not bindings.external_extension_safe((owner,'external::System.Object'),text) or
              not bindings.external_nested_type_absent((owner,'external::System.Object'),text)):
            return None
        found = bindings.reference(node, owner, method, raw, codec, aliases)
        if not found or not found[1].startswith('external::'):
            return None
        reference = found[1][10:]
    else:
        return None
    if (reference and reference not in bindings.types and
            bindings.external_types.get(reference, (None,))[0] in ('class', 'struct')):
        return reference
    return None


def static_field_invocation(node, field, owner, raw, codec, bindings, aliases, catalog):
    """Direct ordinary static field initializer; only exact intrinsic arguments."""
    if field.type != 'variable_declarator' or node.parent != field or field.has_error:
        return None
    declaration = field.parent
    parent = declaration.parent if declaration and declaration.type == 'variable_declaration' else None
    if not parent or parent.type != 'field_declaration' or parent.has_error:
        return None
    modifiers = {raw[c.start_byte:c.end_byte].decode(codec) for c in parent.named_children if c.type == 'modifier'}
    if 'static' not in modifiers or modifiers - {'static', 'readonly', 'public', 'private', 'protected', 'internal', 'new'}:
        return None
    equals = next((c for c in field.children if c.type == '='), None)
    if not equals or equals.end_byte > node.start_byte:
        return None
    function = node.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    receiver = function.child_by_field_name('expression')
    name = function.child_by_field_name('name')
    if not receiver or receiver.type != 'identifier' or not name or name.type != 'identifier':
        return None
    text = raw[receiver.start_byte:receiver.end_byte].decode(codec)
    spelling = raw[name.start_byte:name.end_byte].decode(codec)
    if (not re.fullmatch(r'[A-Za-z_]\w*', text, flags=re.ASCII) or
            not re.fullmatch(r'[A-Za-z_]\w*', spelling, flags=re.ASCII) or
            text in bindings.simple_type_names or text in bindings.global_aliases or
            bindings.static_imports(field) or bindings.global_static_import or
            getattr(bindings, 'external_qualifier_namespaces_invalid', False) or
            not hasattr(bindings, 'external_qualifier_namespaces')):
        return None
    namespaces = bindings.namespaces | bindings.external_qualifier_namespaces
    if any(n.rsplit('.', 1)[-1] == text for n in namespaces):
        return None
    inventory = getattr(bindings, 'external_source_class_names', {})
    current, seen = owner, set()
    while current:
        if (current in seen or len(seen) >= 64 or current not in bindings.classes or
                current not in inventory or inventory[current] is None or
                current in bindings.external_types or current in bindings.base_types or
                current in bindings.incomplete_type_bases or bindings.type_parameters.get(current) or
                current.startswith('file:') or any(c in current for c in ('<', '!', '~', '?', chr(96))) or
                text in inventory[current] or (current,text) in bindings.nested_names or
                (current,text) in bindings.scalar_members or (current,text) in bindings.method_returns or
                (current,text) in bindings.members):
            return None
        seen.add(current)
        current = current.rpartition('+')[0]
    from csharp_external_inherited import qualifier_ancestry_absent
    graph = getattr(catalog, 'catalog', {}).get('QualifierHierarchy')
    if not qualifier_ancestry_absent(graph, 'System.Object', text, bindings.types):
        return None
    current = field
    while current:
        if text in aliases.get(current.id, {}):
            return None
        current = current.parent
    found = bindings.reference(receiver, owner, field, raw, codec, aliases)
    if not found or not found[1].startswith('external::'):
        return None
    reference = found[1][10:]
    if reference in bindings.types or bindings.external_types.get(reference, (None,))[0] not in ('class', 'struct'):
        return None
    arguments = positional_literal_arguments(node, raw, codec,
                                            typed_value=lambda value: explicit_integral_cast_literal(value,raw,codec))
    if arguments is None or any(value not in SCALARS for value in arguments):
        return None
    return bind_external_scalar_method(catalog, reference, spelling, tuple(SCALARS[value] for value in arguments),
                                       static=True)


def bind_explicit_interface_cast(node, receiver, spelling, method, owner, raw, codec, bindings, aliases, catalog):
    """Bind a zero-argument direct instance method on a non-inherited CLI
    interface explicitly named by a cast. Never infer the concrete receiver."""
    if not method or method.type not in ('method_declaration','constructor_declaration') or method.has_error:
        return None
    def unparenthesized(value):
        depth=0
        while value and value.type=='parenthesized_expression' and depth<16:
            children=[c for c in value.named_children if c.type!='comment']
            if len(children)!=1:
                return None
            value=children[0]
            depth+=1
        return value
    cast=unparenthesized(receiver)
    if not cast or cast.type!='cast_expression' or cast.has_error:
        return None
    kind=cast.child_by_field_name('type')
    operand=unparenthesized(cast.child_by_field_name('value'))
    if not kind or kind.type!='qualified_name' or not operand or operand.has_error:
        return None
    if operand.type=='member_access_expression':
        instance=operand.child_by_field_name('expression')
        member=operand.child_by_field_name('name')
        if not instance or instance.type!='this' or not member or member.type!='identifier':
            return None
        from csharp_receiver_binding import static_scope
        if static_scope(method,raw,codec):
            return None
    elif operand.type!='identifier':
        return None
    # An explicitly typed cast is independent of runtime conversion.
    # Still demand an ordinary declared reference operand, not dynamic,
    # arbitrary expressions, or an unknown/invalid receiver shape.
    proof=bindings.receiver(operand,method,owner,raw,codec,aliases)
    reference=bindings.receiver_reference(proof,owner) if proof and proof[0] in ('type','member') else None
    if reference is None and operand.type=='member_access_expression':
        value=bindings.linq_source_member_value(operand,method,owner,raw,codec,aliases)
        if value=='object':
            reference=owner,'#object'
        elif value and value.startswith(('@global::','@external::')):
            reference=owner,value[1:]
    if not reference or not (reference[1]=='#object' or bindings.reference_type('@'+reference[1]) or
            bindings.kinds.get(bindings.resolve(reference)) in ('class','interface','record')):
        return None
    text=raw[kind.start_byte:kind.end_byte].decode(codec)
    if re.fullmatch(r'global::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+',text,flags=re.ASCII):
        target=text[8:]
        namespaces=bindings.namespaces|getattr(bindings,'external_qualifier_namespaces',set())
        parts=target.split('.')
        for i in range(1,len(parts)):
            prefix='.'.join(parts[:i])
            if (prefix not in namespaces or prefix in bindings.types or prefix in bindings.external_types or
                    prefix in bindings.qualified_types):
                return None
        if target in namespaces or target in bindings.qualified_types:
            return None
    else:
        target=qualified_static_type(kind,method,owner,raw,codec,bindings,aliases,catalog,type_position=True)
    if not target or target in bindings.types:
        return None
    info=bindings.external_types.get(target)
    if not info or info[0]!='interface' or info[1]!=():
        return None
    args=positional_literal_arguments(node,raw,codec)
    if args is None or args:
        return None
    rows=catalog.members(target,spelling)
    if len(rows)!=1 or rows[0].get('ReturnType')!='System.Void':
        return None
    return bind_external_scalar_method(catalog,target,spelling,(),static=False,proven_rows=rows)


def bind_external_invocation(node, method, owner, raw, codec, bindings, aliases, catalog, _depth=0):
    """Return an exact catalog row for an ordinary explicitly typed call."""
    from csharp_external_property_binding import declared_external_receiver

    if _depth>=12 or not node or node.type != 'invocation_expression' or node.has_error:
        return None
    if method is not None and method.type == 'variable_declarator':
        selected = static_field_invocation(node, method, owner, raw, codec, bindings, aliases, catalog)
        if selected:
            return selected
    function = node.child_by_field_name('function')
    if not function or function.type not in ('identifier', 'member_access_expression'):
        return None
    implicit_this = function.type == 'identifier'
    receiver = function if implicit_this else function.child_by_field_name('expression')
    name = function if implicit_this else function.child_by_field_name('name')
    if not receiver or not name or name.type != 'identifier':
        return None
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    if spelling=='GetObject' and not implicit_this:
        from csharp_external_resource_lookup import bind_resource_invocation
        selected=bind_resource_invocation(node,receiver,method,owner,raw,codec,bindings,aliases,catalog)
        if selected:
            return selected
    if receiver.type=='parenthesized_expression':
        selected=bind_explicit_interface_cast(node,receiver,spelling,method,owner,raw,codec,bindings,aliases,catalog)
        if selected:
            return selected
    if _depth==0 and not implicit_this and getattr(catalog,'catalog',{}).get('NestedMethods') is True:
        from csharp_external_nested_method import bind_external_nested_invocation
        nested=bind_external_nested_invocation(node,receiver,spelling,method,owner,raw,codec,bindings,aliases,catalog)
        if nested:
            return nested
    hierarchy = getattr(catalog, 'catalog', {}).get('Hierarchy') or {}
    inherited_enabled = spelling in hierarchy.get('Names', ())
    if implicit_this and not inherited_enabled:
        return None
    # Ordinary lexical receivers or exact explicit static types. Source
    # class and unqualified this bridges require the complete opt-in
    # source/CLI declaration inventories.
    reference = (declared_external_receiver(receiver, method, owner, raw, codec, bindings, aliases)
                 if not implicit_this and receiver.type in ('identifier', 'member_access_expression','invocation_expression') else None)
    static = False
    if (not reference and not implicit_this and spelling in ('GetLength','GetLongLength','GetLowerBound','GetUpperBound') and
            catalog.members('System.Array',spelling)):
        from csharp_external_array_property import declared_array_receiver
        reference=declared_array_receiver(receiver,method,owner,raw,codec,bindings,aliases)
    if not reference and inherited_enabled:
        from csharp_external_source_property import source_external_property_owner
        reference = source_external_property_owner(receiver, method, owner, raw, codec, bindings, aliases,
                                                    spelling, implicit_this=implicit_this)
    scalar_names=getattr(catalog,'scalar_receiver_names',None)
    if (not reference and not implicit_this and (scalar_names is None or spelling in scalar_names['Method']) and
            receiver.type in ('invocation_expression','member_access_expression','element_access_expression',
                              'parenthesized_expression','string_literal','verbatim_string_literal','raw_string_literal')):
        from csharp_external_scalar_expression import scalar_expression_owner
        reference = scalar_expression_owner(receiver,method,owner,raw,codec,bindings,aliases,catalog,_depth+1)
    if not reference and not implicit_this:
        reference = static_external_qualifier(receiver, method, owner, raw, codec, bindings, aliases, catalog)
        static = True
    if not reference:
        return None
    rows = catalog.members(reference, spelling)
    if not rows and inherited_enabled and not static:
        resolver = getattr(catalog, 'inherited_method_group', None)
        rows = resolver(reference, spelling, bindings.types) if resolver else None
        if rows:
            reference = rows[0]['MetadataOwner']
    if not rows:
        return None

    def expression_value(value):
        from csharp_external_scalar_expression import scalar_expression_owner
        exact=scalar_expression_owner(value,method,owner,raw,codec,bindings,aliases,catalog,_depth+1)
        return CLR_TO_SCALAR.get(exact)

    def scoped_value(value):
        if value.type not in ('identifier','member_access_expression','element_access_expression'):
            return None
        exact = declared_external_receiver(value, method, owner, raw, codec, bindings, aliases)
        if exact is None and static:
            exact = declared_external_receiver(value, method, owner, raw, codec, bindings, aliases,
                                               allow_inferred=False, allow_small_integral=True)
        if exact is None and reference=='System.Array':
            from csharp_external_scalar_index_key import scalar_index_key
            key=scalar_index_key(value,method,owner,raw,codec,bindings,aliases)
            if key=='int':
                return key
        return CLR_TO_SCALAR.get(exact) or expression_value(value)

    arguments = positional_literal_arguments(node, raw, codec, scoped_value=scoped_value,
                                            typed_value=lambda value: explicit_integral_cast_literal(value,raw,codec),
                                            invocation_value=expression_value,binary_value=expression_value,allow_element=True)
    if arguments is None or any(value not in SCALARS for value in arguments):
        return None
    argument_types = tuple(SCALARS[value] for value in arguments)
    selected = bind_external_scalar_method(catalog, reference, spelling,
                                           argument_types, static=static, proven_rows=rows)
    if selected is None and static:
        selected = bind_unique_static_int_widening(catalog, reference, spelling, argument_types, rows)
    return selected
