"""Opt-in exact closed generic receiver scalar property; never changes V2 edges."""
import re

from csharp_external_method_binding import SCALARS
from csharp_external_property_binding import (METHOD_KINDS, SCOPE_BLOCKERS, spelling,
                                              external_property_operation, CATALOG_SCALAR)
from csharp_receiver_binding import generic_parts, local_names, local_scope_ranges


SOURCE_SLOT = re.compile(r'global::[^\W\d]\w*(?:\.[^\W\d]\w*)*(?:\+[^\W\d]\w*)*')


def source_slot_spelling(value):
    return isinstance(value,str) and SOURCE_SLOT.fullmatch(value) is not None


def exact_source_generic_slot(value, bindings, caller=''):
    """Canonical non-generic source TypeDef, including proved nested types."""
    if not source_slot_spelling(value):
        return None
    target=bindings.resolve((caller,value.replace('+','.')))
    if (not target or target not in bindings.types or target in bindings.external_types or
            '+' in value and 'global::'+target!=value):
        return None
    current=target
    while current:
        if (current not in bindings.types or current in bindings.external_types or
                bindings.type_parameters.get(current) or current.startswith('file:') or
                any(c in current for c in '<>!~?['+chr(96))):
            return None
        current=current.rpartition('+')[0]
    return 'global::'+target


def closed_generic_owner(value, bindings, include_arguments=False, include_reference=False, caller=''):
    """Prove a closed external generic definition and simple exact type arguments.

    No open slot, dynamic/unknown argument, nested generic substitution,
    inferred collection element, array or nullable argument is admitted.
    """
    parts = generic_parts(value) if isinstance(value, str) else None
    if not parts or not parts[0].startswith('@external::'):
        return None
    definition = parts[0][11:]
    stem, sep, arity = definition.rpartition(chr(96))
    if not sep or not stem or not arity.isdigit() or int(arity) != len(parts[1]) or not 1 <= len(parts[1]) <= 8:
        return None
    if definition in bindings.types or not bindings.external_types.get(definition) or bindings.external_types[definition][0] not in ('class','struct','interface'):
        return None
    for argument in parts[1]:
        if argument.startswith('#') and argument[1:] in SCALARS:
            continue
        if exact_source_generic_slot(argument,bindings,caller):
            continue
        if argument.startswith('external::'):
            nominal = argument[10:]
            if (nominal not in bindings.types and nominal in bindings.external_types and
                    bindings.external_types[nominal][0] in ('class','struct','interface','enum') and
                    not any(c in nominal for c in '<>!~?[+' + chr(96))):
                continue
        return None
    if include_reference:
        return definition,len(parts[1]),value
    return (definition, tuple(parts[1])) if include_arguments else (definition, len(parts[1]))


def declared_closed_generic_receiver(node, method, owner, raw, codec, bindings, aliases, include_arguments=False, include_reference=False):
    def prove(value):
        return closed_generic_owner(value, bindings, include_arguments=include_arguments, include_reference=include_reference,caller=owner)

    def prove_call(invocation):
        from csharp_external_source_call import source_call_result
        value = source_call_result(invocation,method,owner,raw,codec,bindings,aliases)
        if value and value.startswith('@external::System.Collections.Generic.List'+chr(96)+'1<'):
            return prove(value)
        return None

    if node and node.type=='invocation_expression':
        return prove_call(node)
    if node and node.type=='member_access_expression':
        expression,name=node.child_by_field_name('expression'),node.child_by_field_name('name')
        if expression and expression.type != 'this':
            if expression.type not in ('identifier','member_access_expression') or not name or name.type!='identifier':
                return None
            declared_names=getattr(bindings,'external_source_value_names',None)
            member=spelling(name,raw,codec)
            if declared_names is not None and member not in declared_names:
                return None
            from csharp_external_source_property import source_external_property_owner
            return source_external_property_owner(expression,method,owner,raw,codec,bindings,aliases,member,
                   allow_inferred=False,return_declared_value=prove,allow_outer_loop=True)
    return declared_value_shape(node, method, owner, raw, codec, bindings, aliases, prove,
        ('generic_name','qualified_name','alias_qualified_name'), prove_call=prove_call,allow_ordinary_loops=True)

def declared_value_shape(node, method, owner, raw, codec, bindings, aliases, prove, type_kinds, allow_for_body=False, prove_call=None, allow_ordinary_loops=False):
    """Exact direct lexical declaration or existing source value type evidence."""
    if not node or node.has_error or not method or method.has_error or method.type not in METHOD_KINDS:
        return None
    current, blocks = node.parent, []
    while current and current != method:
        if current.type in SCOPE_BLOCKERS:
            if allow_ordinary_loops:
                from csharp_external_property_binding import ordinary_outer_loop_receiver
                if not ordinary_outer_loop_receiver(current,node,raw,codec):
                    return None
                current=current.parent
                continue
            from csharp_receiver_binding import scope_shadows
            body = current.child_by_field_name('body')
            if (not allow_for_body or current.type != 'for_statement' or node.type != 'identifier' or
                    not body or body.type != 'block' or not body.start_byte <= node.start_byte < body.end_byte or
                    scope_shadows(current, spelling(node,raw,codec),raw,codec) is not False):
                return None
        if current.type == 'block':
            blocks.append(current)
        current = current.parent
    if current != method:
        return None
    if node.type == 'member_access_expression':
        expression, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
        if not expression or expression.type != 'this' or not name or name.type != 'identifier':
            return None
        return prove(bindings.linq_source_member_value(node,method,owner,raw,codec,aliases))
    if node.type != 'identifier':
        return None
    name = spelling(node,raw,codec)
    if method.type in ('property_declaration','indexer_declaration') and name == 'value':
        return None

    def explicit_type(kind):
        if not kind or kind.type not in type_kinds:
            return None
        text=raw[kind.start_byte:kind.end_byte].decode(codec)
        if ("::" in text and not text.startswith("global::") or
                not text.startswith("global::") and bindings.static_imports(method)):
            return None
        return prove(bindings.value_type(kind,raw,codec,owner,method,aliases))

    for block in blocks:
        entry=bindings.local_declarations(block,raw,codec).get(name)
        if not entry:
            continue
        statement,declaration,variables,variable=entry
        ranges=local_scope_ranges(method,raw,codec)
        visible=[r for r in (ranges or {}).get(name) or () if r[0]<=node.start_byte<r[1]]
        if (statement.has_error or statement.end_byte>node.start_byte or len(variables)!=1 or
                any(c.type not in ('variable_declaration',';','comment') for c in statement.children) or
                visible!=[(block.start_byte,block.end_byte)]):
            return None
        kind=declaration.child_by_field_name('type')
        if kind and kind.type=='implicit_type':
            # Only explicit closed new T<...>(...) initializer; never guess
            # the return type of a call or the element of an arbitrary var.
            from csharp_external_var_receiver import inferred_local_initializer
            initializer=inferred_local_initializer(node,method,statement,declaration,variable,raw,codec,bindings,aliases)
            if initializer and initializer.type == "object_creation_expression":
                return explicit_type(initializer.child_by_field_name("type"))
            if prove_call and initializer and initializer.type == "invocation_expression":
                return prove_call(initializer)
            return None
        return explicit_type(kind)
    parameters=method.child_by_field_name('parameters')
    matches=[p for p in parameters.named_children if p.type=='parameter' and
             spelling(p.child_by_field_name('name'),raw,codec)==name] if parameters else []
    if matches:
        if len(matches)!=1:
            return None
        parameter=matches[0]
        body=method.child_by_field_name('body')
        body_names=local_names(body,raw,codec) if body else set()
        if (body_names is None or name in body_names or
                any(c.type=='modifier' or c.type in ('ref','out','in','params','this','scoped') for c in parameter.children)):
            return None
        return explicit_type(parameter.child_by_field_name('type'))
    names=local_names(method,raw,codec)
    if names is None or name in names:
        return None
    return prove(bindings.linq_source_member_value(node,method,owner,raw,codec,aliases))


def bind_external_generic_property(access_node,method,owner,raw,codec,bindings,aliases,catalog):
    """Return (exact generic definition PropertyDef row, operation), or abstain."""
    if not access_node or access_node.type!='member_access_expression' or access_node.has_error:
        return None
    payload=getattr(catalog,'catalog',None)
    if not isinstance(payload,dict) or payload.get('GenericProperties') is not True:
        return None
    receiver,name=access_node.child_by_field_name('expression'),access_node.child_by_field_name('name')
    if not receiver or not name or name.type!='identifier':
        return None
    member=spelling(name,raw,codec)
    if member not in ('Count','Capacity'):
        return None
    proved=declared_closed_generic_receiver(receiver,method,owner,raw,codec,bindings,aliases)
    if not proved:
        return None
    definition,arity=proved
    rows=catalog.members(definition,member)
    if len(rows)!=1:
        return None
    row=rows[0]
    if (row.get('Kind')!='Property' or row.get('Attribution')!='exact' or row.get('IsStatic') is not False or
            row.get('MetadataOwner')!=definition or row.get('MetadataName')!=member or
            row.get('GenericOwnerArity')!=arity or row.get('ParameterTypes')!=[] or
            row.get('ReturnType') not in CATALOG_SCALAR or 'ReturnTypeIdentity' in row or
            type(row.get('DeclaringTypeToken')) is not int or row['DeclaringTypeToken']>>24!=2 or not row['DeclaringTypeToken'] & 0xffffff):
        return None
    operation=external_property_operation(access_node,method,raw,codec)
    if operation is None or operation!='Read' and row.get('SetterIsPublic') is not True:
        return None
    return row,operation
