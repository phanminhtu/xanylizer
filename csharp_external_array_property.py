"""Exact ordinary CLR array member receiver proof from declaration syntax."""
from csharp_receiver_binding import local_scope_ranges, local_names, static_scope, scope_shadows
from csharp_external_property_binding import (METHOD_KINDS,SCOPE_BLOCKERS,spelling,
    ordinary_extension_parameter,ordinary_outer_loop_receiver,external_owner)

ARRAY_PROPERTIES=frozenset(('Length','LongLength','Rank'))
ARRAY_METHODS=frozenset(('GetLength','GetLongLength','GetLowerBound','GetUpperBound'))
PRIMITIVES=frozenset(('bool','char','byte','sbyte','short','ushort','int','uint','long','ulong',
                      'float','double','decimal','string','object','nint','nuint'))


def exact_array_type(kind, context, owner, raw, codec, bindings, aliases, creation=False, depth=0):
    """An actual array_type AST, never a receiver's legacy T[] encoding."""
    if not kind or kind.type!='array_type' or kind.has_error or depth>=8:
        return False
    rank=kind.child_by_field_name('rank')
    element=kind.child_by_field_name('type')
    if not rank or not element or rank.type!='array_rank_specifier' or rank.has_error:
        return False
    parts=[c for c in rank.children if c.type!='comment']
    if (len(parts)<2 or parts[0].type!='[' or parts[-1].type!=']' or
            sum(c.type==',' for c in parts)>=32 or
            any(c.type not in ('[',']',',') and (not creation or not c.is_named) for c in parts)):
        return False
    if element.type=='array_type':
        return exact_array_type(element,context,owner,raw,codec,bindings,aliases,creation,depth+1)
    if element.type=='predefined_type':
        return spelling(element,raw,codec) in PRIMITIVES
    if element.type not in ('identifier','qualified_name','alias_qualified_name','generic_name','nullable_type'):
        return False
    text=raw[element.start_byte:element.end_byte].decode(codec)
    if text in ('var','dynamic') or '\\' in text or ('::' in text and not text.startswith('global::')):
        return False
    # An explicitly declared type parameter is still an exact CLR array
    # element, regardless of its later constructed argument.
    if element.type=='identifier':
        current=context
        while current:
            parameters=next((c for c in current.named_children if c.type=='type_parameter_list'),None)
            if parameters and any(spelling(p.child_by_field_name('name'),raw,codec)==text
                                  for p in parameters.named_children if p.type=='type_parameter'):
                return True
            current=current.parent
    value=bindings.value_type(element,raw,codec,owner,context,aliases)
    if isinstance(value,str):
        if value in PRIMITIVES or value.rstrip('?') in PRIMITIVES:
            return True
        if value.startswith('@global::') and bindings.resolve((owner,value[1:])) in bindings.types:
            return True
        if value.startswith('@external::'):
            definition=value[11:].split('<',1)[0]
            return definition in bindings.external_types and definition not in bindings.types
    # An open type slot recorded by the source declaration prepass.
    reference=bindings.reference(element,owner,context,raw,codec,aliases)
    return bool(reference and reference[1].startswith('!') and reference[1][1:] in bindings.type_parameters.get(owner,()))


def _creation(node,method,owner,raw,codec,bindings,aliases):
    if not node or node.has_error:
        return False
    if node.type=='array_creation_expression':
        return exact_array_type(node.child_by_field_name('type'),method,owner,raw,codec,bindings,aliases,creation=True)
    if node.type=='implicit_array_creation_expression':
        # The built-in new[] form always constructs an array, never a target
        # typed collection expression, stackalloc, span or user-defined type.
        values=[c for c in node.named_children if c.type!='comment']
        return len(values)==1 and values[0].type=='initializer_expression' and bool(values[0].named_children)
    return False


def record_array_member(bindings,key,kind,node,raw,codec,aliases,static,readable,public,assembly,protected):
    rows=getattr(bindings,'external_array_members',None)
    if rows is None:
        return
    if key in bindings.scalar_members:
        rows.pop(key,None)
    elif readable and exact_array_type(kind,node,key[0],raw,codec,bindings,aliases):
        rows[key]=(static,public,assembly,protected)


def _ordinary_scope(current,node,name,raw,codec):
    if current.type=='for_statement':
        # Header (condition/update) also shares the ordinary lexical type
        # of a nonshadowed outer declaration. Do not infer loop locals.
        if current.has_error or not name or scope_shadows(current,name,raw,codec) is not False:
            return False
        body=current.child_by_field_name('body')
        pending=[c for c in current.named_children if c!=body]
        while pending:
            part=pending.pop()
            if part.type=='identifier' and not spelling(part,raw,codec).isidentifier():
                return False
            pending.extend(part.named_children)
        return True
    if current.type=='foreach_statement':
        if ordinary_outer_loop_receiver(current,node,raw,codec):
            return True
        if node.type=='identifier':
            from csharp_external_using_receiver import ordinary_foreach_collection
            return ordinary_foreach_collection(current,node,name,raw,codec)
    return False


def _own_member(node,name,method,owner,raw,codec,bindings,qualified=False):
    rows=getattr(bindings,'external_array_members',None)
    inventory=getattr(bindings,'external_source_class_names',None)
    if not rows or not inventory:
        return False
    if not qualified:
        shadows=local_names(method,raw,codec)
        if shadows is None or name in shadows:
            return False
        if not static_scope(method,raw,codec) and not bindings.implicit_member(node,method,owner,raw,codec,shadows):
            return False
    current,seen=owner,set()
    while current and current not in seen and len(seen)<64:
        if (current not in bindings.classes or current in bindings.external_types or
                current in bindings.incomplete_type_bases or current.startswith('file:') or
                current not in inventory or inventory[current] is None):
            return False
        seen.add(current)
        key=current,name
        if name in inventory[current]:
            proof=rows.get(key)
            if not proof or key in bindings.method_returns or key in bindings.nested_names:
                return False
            static,public,assembly,protected=proof
            if static:
                return not qualified and current==owner
            if static_scope(method,raw,codec):
                return False
            return bindings.instance_visibility(current,owner,owner,public,assembly,protected)
        if key in bindings.scalar_members or key in bindings.members or key in bindings.method_returns or key in bindings.nested_names:
            return False
        current=bindings.resolve(bindings.bases.get(current),base=True)
    return False


def declared_array_receiver(node,method,owner,raw,codec,bindings,aliases):
    """Exact ordinary declared/new CLR array, no List alias or dynamic value."""
    if (not node or node.has_error or not method or method.has_error or method.type not in METHOD_KINDS or
            external_owner('@external::System.Array',bindings)!='System.Array'):
        return None
    if node.type=='parenthesized_expression':
        children=[c for c in node.named_children if c.type!='comment']
        return declared_array_receiver(children[0],method,owner,raw,codec,bindings,aliases) if len(children)==1 else None
    name=None
    if node.type=='identifier':
        name=spelling(node,raw,codec)
    elif node.type=='member_access_expression':
        root,member=node.child_by_field_name('expression'),node.child_by_field_name('name')
        if not root or root.type!='this' or not member or member.type!='identifier':
            return None
        name=spelling(member,raw,codec)
    elif node.type not in ('array_creation_expression','implicit_array_creation_expression'):
        return None
    if name is not None and (not name.isidentifier() or name=='value' and node.type=='identifier' and
                             method.type in ('property_declaration','indexer_declaration')):
        return None
    current,blocks=node.parent,[]
    while current and current!=method:
        if current.type in SCOPE_BLOCKERS and not _ordinary_scope(current,node,name,raw,codec):
            return None
        if current.type=='block':
            blocks.append(current)
        current=current.parent
    if current!=method:
        return None
    if node.type in ('array_creation_expression','implicit_array_creation_expression'):
        return 'System.Array' if _creation(node,method,owner,raw,codec,bindings,aliases) else None
    if node.type=='member_access_expression':
        return 'System.Array' if _own_member(node,name,method,owner,raw,codec,bindings,qualified=True) else None
    for block in blocks:
        entry=bindings.local_declarations(block,raw,codec).get(name)
        if not entry:
            continue
        statement,declaration,variables,variable=entry
        ranges=local_scope_ranges(method,raw,codec)
        visible=[r for r in (ranges or {}).get(name) or () if r[0]<=node.start_byte<r[1]]
        if (statement.has_error or statement.end_byte>node.start_byte or
                any(c.type not in ('variable_declaration',';','comment') for c in statement.children) or
                visible!=[(block.start_byte,block.end_byte)]):
            return None
        kind=declaration.child_by_field_name('type')
        if kind and kind.type=='implicit_type':
            from csharp_external_var_receiver import inferred_local_initializer
            initializer=inferred_local_initializer(node,method,statement,declaration,variable,raw,codec,bindings,aliases)
            return 'System.Array' if _creation(initializer,method,owner,raw,codec,bindings,aliases) else None
        return 'System.Array' if exact_array_type(kind,method,owner,raw,codec,bindings,aliases) else None

    parameters=method.child_by_field_name('parameters')
    matches=[p for p in parameters.named_children if p.type=='parameter' and
             spelling(p.child_by_field_name('name'),raw,codec)==name] if parameters else []
    # tree-sitter represents the trailing C# params parameter directly in
    # parameter_list rather than a parameter node.
    params_kind=None
    if parameters and any(c.type=='params' for c in parameters.children):
        if spelling(parameters.child_by_field_name('name'),raw,codec)==name:
            params_kind=parameters.child_by_field_name('type')
    if matches or params_kind:
        body=method.child_by_field_name('body')
        shadows=local_names(body,raw,codec) if body else set()
        if shadows is None or name in shadows or len(matches)+(params_kind is not None)!=1:
            return None
        if params_kind:
            return 'System.Array' if exact_array_type(params_kind,method,owner,raw,codec,bindings,aliases) else None
        parameter=matches[0]
        modifiers=[spelling(c,raw,codec) for c in parameter.children if c.type=='modifier']
        if modifiers not in ([],['ref'],['in'],['params']) and not ordinary_extension_parameter(
                parameter,method,owner,raw,codec,parameters,bindings):
            return None
        return 'System.Array' if exact_array_type(parameter.child_by_field_name('type'),method,owner,raw,codec,bindings,aliases) else None
    return 'System.Array' if _own_member(node,name,method,owner,raw,codec,bindings) else None


def array_index_key_read(node,method,raw,codec):
    """Readonly Array property in ordinary index arithmetic is a getter Read."""
    from csharp_external_property_binding import external_property_operation
    current=node
    while current and current!=method:
        outer=current.parent
        if not outer:
            return False
        if outer.type=='element_access_expression':
            subscript=outer.child_by_field_name('subscript')
            return subscript==current and external_property_operation(outer,method,raw,codec) in ('Read','Write','ReadWrite')
        if outer.type=='binary_expression':
            operator=outer.child_by_field_name('operator')
            if not operator or operator.type not in ('+','-'):
                return False
        elif outer.type=='argument':
            if any(c.type in ('ref','out','in') for c in outer.children) or outer.child_by_field_name('name'):
                return False
        elif outer.type not in ('parenthesized_expression','bracketed_argument_list'):
            return False
        current=outer
    return False
