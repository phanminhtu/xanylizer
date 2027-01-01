"""Opt-in exact ordinary foreach receiver from declared CLI List/IEnumerable."""
import re

from csharp_receiver_binding import generic_parts, local_names, local_scope_ranges

LIST = 'System.Collections.Generic.List' + chr(96) + '1'
ENUM = 'System.Collections.Generic.IEnumerable' + chr(96) + '1'
ITERATOR = 'System.Collections.Generic.IEnumerator' + chr(96) + '1'
MOVE = 'System.Collections.IEnumerator'


def unmodified(method, names, raw, codec):
    """Reject direct assignments/ref aliases, not ordinary member writes."""
    pending=[method]
    while pending:
        node=pending.pop()
        if node.type=='identifier':
            value=raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            if '\\' in value:
                return False
            if value in names:
                target,parent=node,node.parent
                while parent and parent.type=='parenthesized_expression':
                    target,parent=parent,parent.parent
                if parent and (
                        parent.type in ('ref_expression','deconstruction_assignment') or
                        parent.type=='assignment_expression' and parent.child_by_field_name('left')==target or
                        parent.type in ('postfix_unary_expression','prefix_unary_expression') and
                        any(c.type in ('++','--') for c in parent.children) or
                        parent.type=='argument' and any(c.type in ('ref','out','in') for c in parent.children) or
                        parent.type=='argument' and parent.parent and parent.parent.type=='tuple_expression'):
                    return False
        pending.extend(node.named_children)
    return True


def exact_explicit_foreach_value(node, method, owner, raw, codec, bindings, aliases):
    """The explicit iteration declaration determines the static receiver type.

    Unlike inferred var, this does not require a generic collection or a
    particular GetEnumerator/Current signature. Only the ordinary lexical
    body of a complete non-ref, non-async foreach can prove the variable.
    """
    from csharp_external_property_binding import METHOD_KINDS,SCOPE_BLOCKERS,spelling,external_owner
    if (not node or node.type!='identifier' or node.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS):
        return None
    name=spelling(node,raw,codec)
    if not name or not re.fullmatch(r'[^\W\d]\w*',name):
        return None
    current=node.parent; loop=None; body=None; element_type=None
    while current and current!=method:
        if current.type=='foreach_statement':
            variable=current.child_by_field_name('left')
            iteration_body=current.child_by_field_name('body')
            kind=current.child_by_field_name('type')
            collection=current.child_by_field_name('right')
            if (current.has_error or any(c.type in ('await','ref','readonly') for c in current.children) or
                    not variable or variable.type!='identifier' or not iteration_body or not collection or
                    not kind or kind.type not in ('implicit_type','identifier','qualified_name',
                                                  'alias_qualified_name','predefined_type')):
                return None
            candidate=spelling(variable,raw,codec)
            if not candidate or not re.fullmatch(r'[^\W\d]\w*',candidate):
                return None
            in_body=iteration_body.start_byte<=node.start_byte<iteration_body.end_byte
            in_collection=collection.start_byte<=node.start_byte<collection.end_byte
            if not in_body and (not in_collection or candidate==name):
                return None
            if candidate==name:
                if loop is not None or kind.type=='implicit_type':
                    return None
                loop,body,element_type=current,iteration_body,kind
        elif current.type in SCOPE_BLOCKERS:
            return None
        current=current.parent
    if current!=method or loop is None:
        return None
    cache=getattr(bindings,'external_explicit_foreach_cache',None)
    if cache is None:
        bindings.external_explicit_foreach_cache=cache={}
    key=loop,method,owner
    if key not in cache:
        shadows=local_names(body,raw,codec)
        value=bindings.value_type(element_type,raw,codec,owner,method,aliases)
        if (shadows is None or name in shadows or not value or
                any(c in value for c in ('<','!','~','?','[',chr(96))) or
                not unmodified(method,{name},raw,codec)):
            value=None
        elif not external_owner(value,bindings):
            target=bindings.resolve((owner,value[1:])) if value.startswith('@global::') else None
            if (not target or target not in bindings.classes or target in bindings.external_types or
                    target in bindings.incomplete_type_bases or bindings.type_parameters.get(target)):
                value=None
        cache[key]=value
    return cache[key]


def exact_foreach_value(node, method, owner, raw, codec, bindings, aliases):
    from csharp_external_property_binding import METHOD_KINDS,SCOPE_BLOCKERS,spelling
    if (not node or node.type!='identifier' or node.has_error or not method or method.has_error or
            method.type not in METHOD_KINDS):
        return None
    name=spelling(node,raw,codec)
    if not name or not re.fullmatch(r'[^\W\d]\w*',name):
        return None
    current,loop=node.parent,None
    while current and current!=method:
        if current.type=='foreach_statement':
            if loop is not None:
                return None
            loop=current
            variable=loop.child_by_field_name('left')
            body=loop.child_by_field_name('body')
            if (loop.has_error or any(c.type=='await' for c in loop.children) or
                    not variable or variable.type!='identifier' or spelling(variable,raw,codec)!=name or
                    not body or not body.start_byte<=node.start_byte<body.end_byte):
                return None
        elif current.type in SCOPE_BLOCKERS:
            return None
        current=current.parent
    if current!=method or loop is None:
        return None
    # The element declaration dominates its ordinary body. A same-named
    # local/pattern/callback in that body makes the proof conservatively opaque.
    shadows=local_names(body,raw,codec)
    if shadows is None or name in shadows:
        return None
    cache=getattr(bindings,'external_foreach_cache',None)
    if cache is None:
        bindings.external_foreach_cache=cache={}
    key=loop,method,owner
    if key not in cache:
        cache[key]=_loop_value(loop,method,owner,raw,codec,bindings,aliases,name)
    return cache[key]


def _loop_value(loop,method,owner,raw,codec,bindings,aliases,name):
    from csharp_external_property_binding import SCOPE_BLOCKERS,spelling
    collection=loop.child_by_field_name('right')
    element_type=loop.child_by_field_name('type')
    if (not collection or collection.type!='identifier' or not element_type or
            element_type.type not in ('implicit_type','identifier','qualified_name','alias_qualified_name','predefined_type')):
        return None
    collection_name=spelling(collection,raw,codec)
    if (not collection_name or collection_name==name or not re.fullmatch(r'[^\W\d]\w*',collection_name)):
        return None
    # Exact explicitly typed ordinary local or parameter preceding the loop.
    # No inferred collection, calls, fields, conversions or captured scopes.
    kind=None
    current=loop.parent
    while current and current!=method:
        if current.type in SCOPE_BLOCKERS:
            return None
        if current.type=='block':
            entry=bindings.local_declarations(current,raw,codec).get(collection_name)
            if entry:
                statement,declaration,variables,_=entry
                ranges=local_scope_ranges(method,raw,codec)
                if (statement.has_error or statement.end_byte>loop.start_byte or len(variables)!=1 or
                        any(c.type not in ('variable_declaration',';','comment') for c in statement.children) or
                        (ranges or {}).get(collection_name)!=((current.start_byte,current.end_byte),)):
                    return None
                kind=declaration.child_by_field_name('type')
                if not kind:
                    return None
                break
        current=current.parent
    if kind is None:
        parameters=method.child_by_field_name('parameters')
        matches=[p for p in parameters.named_children if p.type=='parameter' and
                 spelling(p.child_by_field_name('name'),raw,codec)==collection_name] if parameters else []
        if len(matches)!=1 or any(c.type=='modifier' for c in matches[0].children):
            return None
        body=method.child_by_field_name('body')
        names=local_names(body,raw,codec) if body else set()
        if names is None or collection_name in names:
            return None
        kind=matches[0].child_by_field_name('type')
    if (not kind or kind.type not in ('generic_name','qualified_name') or
            not unmodified(method,{name,collection_name},raw,codec)):
        return None
    value=bindings.value_type(kind,raw,codec,owner,method,aliases)
    parts=generic_parts(value) if value else None
    if not parts or len(parts[1])!=1 or parts[0] not in ('@external::'+LIST,'@external::'+ENUM):
        return None
    definition=parts[0][11:]
    slot=parts[1][0]
    if (any(c in slot for c in ('<','!','~','?','[',chr(96))) or
            not bindings.exact_closed_nominal_slot(owner,slot)):
        return None
    info=bindings.external_types.get(definition)
    if definition in bindings.types or not info:
        return None
    if definition==LIST:
        if (info[0]!='class' or len(info)<=51 or info[51].get('ListForeachCurrent')!=0 or
                bindings.nominal_sequence_element(value)!=slot):
            return None
    else:
        iterator=bindings.external_types.get(ITERATOR)
        move=bindings.external_types.get(MOVE)
        if (info[0]!='interface' or len(info)<=13 or not info[13] or
                info[13][0]!=ITERATOR or tuple(info[13][1])!=(0,) or
                not iterator or iterator[0]!='interface' or len(iterator)<=8 or iterator[8].get('Current')!=0 or
                MOVE not in iterator[1] or not move or move[0]!='interface' or len(move)<=51 or
                move[51].get('IteratorMoveNext') is not True or ITERATOR in bindings.types or MOVE in bindings.types):
            return None
    element=slot[1:] if slot.startswith('#') else '@'+slot
    if element_type.type=='implicit_type':
        if (raw[element_type.start_byte:element_type.end_byte].decode(codec)!='var' or
                bindings.global_var_alias or 'var' in bindings.simple_type_names or
                any('var' in scope for scope in aliases.values()) or
                any(n.rsplit('.',1)[-1].rsplit('+',1)[-1]=='var' for n in bindings.external_types)):
            return None
    else:
        declared=bindings.value_type(element_type,raw,codec,owner,method,aliases)
        if declared!=element:
            return None
    return element
