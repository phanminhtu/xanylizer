"""Exact ordinary own source call results for opt-in external usage.

Reuse the source declaration prepass and unique method-return inventory;
never require the default source-index collection or infer a runtime type.
"""
import re

from csharp_receiver_binding import local_names, static_scope
from csharp_scalar_binding import scalar_signature, positional_literal_arguments


def record_source_call_result(bindings, declaring, name, node, raw, codec, aliases, reference, supported):
    if not supported or node.has_error:
        return
    returns = node.child_by_field_name('returns')
    if not returns or returns.type not in ('identifier','qualified_name','alias_qualified_name','predefined_type','generic_name'):
        return
    params = node.child_by_field_name('parameters')
    if not params or any(c.type not in ('parameter','comment') for c in params.named_children):
        return
    if any(c.type == 'modifier' for p in params.named_children if p.type == 'parameter' for c in p.named_children):
        return
    signature = scalar_signature(node, raw, codec, allow_static=True, bindings=bindings,
                                 owner=declaring, aliases=aliases)
    if (signature is None or signature.params or signature.generic_arity or signature.constraints or
            any(signature.optional) or any(signature.modes)):
        return
    value = bindings.value_type(returns,raw,codec,declaring,node,aliases)
    if not value:
        return
    if any(c in value for c in ('<','!','~','?','[',chr(96))):
        from csharp_external_generic_property_binding import closed_generic_owner
        exact = closed_generic_owner(value, bindings, caller=declaring)
        if exact != ('System.Collections.Generic.List'+chr(96)+'1',1):
            return
    flags = {raw[c.start_byte:c.end_byte].decode(codec) for c in node.named_children if c.type=='modifier'}
    if 'extern' in flags or 'partial' in flags or 'abstract' in flags:
        return
    rows = getattr(bindings,'external_source_call_results',None)
    if rows is None:
        bindings.external_source_call_results = rows = {}
    key=declaring,name
    rows[key]=(reference,signature,value,'static' in flags) if key not in rows else None


def source_call_result(node, method, owner, raw, codec, bindings, aliases, scalar_value=None):
    """Return exact declared nominal value after one ordinary own call."""
    from csharp_external_property_binding import METHOD_KINDS, SCOPE_BLOCKERS, spelling
    inventory=getattr(bindings,'external_source_class_names',None)
    rows=getattr(bindings,'external_source_call_results',None)
    if (not rows or not inventory or not node or node.type!='invocation_expression' or
            node.has_error or not method or method.has_error or method.type not in METHOD_KINDS):
        return None
    current=node.parent
    while current and current!=method:
        if current.type in SCOPE_BLOCKERS:
            return None
        current=current.parent
    if current!=method:
        return None
    function=node.child_by_field_name('function')
    if not function:
        return None
    if function.type=='identifier':
        name=spelling(function,raw,codec)
        shadows=local_names(method,raw,codec)
        if shadows is None or name in shadows or bindings.static_imports(method):
            return None
    elif function.type=='member_access_expression':
        qualifier=function.child_by_field_name('expression')
        member=function.child_by_field_name('name')
        if not qualifier or qualifier.type!='this' or not member or member.type!='identifier':
            return None
        name=spelling(member,raw,codec)
    else:
        return None
    if not name or not re.fullmatch(r'[^\W\d]\w*',name):
        return None
    key=owner,name
    row=rows.get(key)
    entry=bindings.method_returns.get(key)
    if (not row or not entry or row[0]!=entry[0] or row[3]!=entry[1] or
            (not row[3] and static_scope(method,raw,codec)) or
            (function.type=='member_access_expression' and (row[3] or static_scope(method,raw,codec)))):
        return None
    # Complete visible name inventory: a closer source field/type/method,
    # additional overload or a same-name CLI base may alter applicability.
    # Own declarations only; no extension or unknown generic ancestry.
    current,seen=owner,set()
    while current:
        if (current in seen or current not in bindings.classes or current not in inventory or inventory[current] is None or
                current in bindings.incomplete_type_bases or current in bindings.external_types or
                bindings.type_parameters.get(current) or any(c in current for c in ('<','!','~','?',chr(96)))):
            return None
        seen.add(current)
        ck=current,name
        if current==owner:
            if (name not in inventory[current] or bindings.scalar_members.get(ck) is not None or
                    ck in bindings.members or ck in bindings.nested_names):
                return None
        elif (name in inventory[current] or ck in bindings.method_returns or ck in bindings.scalar_members or
              ck in bindings.members or ck in bindings.nested_names):
            return None
        if current not in bindings.base_types:
            break
        base=bindings.bases.get(current)
        if not base or any(c in base[1] for c in ('<','!','~','?','[',chr(96))):
            return None
        current=bindings.resolve(base,base=True)
        if not current:
            if not base[1].startswith('external::') or not bindings.external_extension_safe(base,name):
                return None
            break
    if bindings.inherited_call_return(owner,name)!=entry:
        return None
    values=positional_literal_arguments(node,raw,codec,scoped_value=scalar_value,invocation_value=scalar_value,binary_value=scalar_value,allow_element=scalar_value is not None)
    if (values is None or any(getattr(values,'names',())) or any(getattr(values,'modes',())) or
            getattr(values,'type_arguments',()) or any(type(v) is not str or v=='null' for v in values) or
            tuple(values)!=tuple(row[1]) or entry[2]!=(len(values),len(values))):
        return None
    return row[2]
