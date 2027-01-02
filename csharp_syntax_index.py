"""Build a declaration-only V2 C# index from an evaluated Compile list."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from csharp_assembly_types import reference_types
from csharp_anonymous_binding import anonymous_properties_syntax, anonymous_shape, framework_anonymous_array_pipeline
from csharp_extension_binding import multi_callback_requires_element, PRIMITIVES, ExtensionBindings, array_lambda_receiver, contextual_scalar_arguments, declared_array_call, dictionary_element_reference, nullable_receiver, scoped_string_vector_arguments, scoped_datetime_extension_argument, scoped_external_indexed_object_arguments, primitive_receiver, primitive_type, visible_namespaces
from csharp_scalar_binding import (ScalarArguments, source_control_point_vector_arguments, interface_callback_nominal_arguments, guarded_out_callback_arguments, captured_loop_scalar_argument, exact_external_identity_winner, single_nominal_source_arguments, indexer_extension_scalar_arguments, extension_indexer_concat_arguments, switch_ref_field_arguments, own_fixed_capture_arguments, own_params_capture_argument, indexer_scalar_arguments, incompatible_leading_argument, method_has_return_only_type_parameter, scalar_arguments, scalar_cannot_infer, scalar_inference_blockers,
                                   scalar_signature, scoped_using_object_arguments, select_overload, typed_nearest_object_arguments_match, type_shadow_array_arguments)
from csharp_receiver_binding import (LINQ_OPERATIONS, LINQ_PREDICATES, LINQ_ORDERING, ReceiverBindings, anonymous_shadows, clear_scope_caches, enclosing_shadows,
                                     disjoint_local_shadow, local_names, possible_shadows, source_indexer_match, static_scope, static_ref_type_position_shadow, static_type_position_only_shadow, type_position_only_shadow)
from csharp_syntax import TYPE_KINDS, FileSyntaxCache, analyze, parse_source, source_position
from csharp_type_catalog import type_catalog
from project_evidence import msbuild_evidence

MEMBER_KINDS = {
    'method': 'Method', 'constructor': 'Method', 'destructor': 'Method',
    'operator': 'Method', 'conversion_operator': 'Method', 'property': 'Property',
    'indexer': 'Property', 'field': 'Field', 'event': 'Event', 'enum_member': 'Field',
    'local_function': 'Method',
}


def position(raw, codec, span):
    start = span['start_byte']
    prefix = raw[start - span['start_byte_column']:start].decode(codec)
    if span['start_line'] == 1:
        prefix = prefix.removeprefix('\ufeff')
    return span['start_line'], len(prefix.encode('utf-16-le')) // 2 + 1


def assembly_accessible(modifiers):
    return bool(modifiers & {'public', 'internal'}) and 'private' not in modifiers


def exact_internal_cli_class_argument(arguments, signature, receiver, declaring, info, bindings):
    """One positional CLI class operand and a complete internal source group."""
    if (not arguments or len(arguments) != 1 or not signature or not receiver or
            declaring not in bindings.classes or declaring in bindings.incomplete_type_bases or
            bindings.type_parameters.get(declaring) or declaring.startswith('file:') or
            any(c in receiver[1] for c in ('<', '!', '~', '?', chr(96))) or
            not info.get('assembly_accessible') or info.get('static') or info.get('override') or
            not info.get('supported') or signature.generic_arity or signature.params or signature.constraints or
            any(signature.modes) or not all(signature.optional[1:]) or
            any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
            getattr(arguments, 'type_arguments', ()) or getattr(arguments, 'exact_nominal_fallback', False)):
        return False
    actual, formal = arguments[0], signature[0]
    def exact_class(value):
        return (type(value) is str and value.startswith('@external::') and
                not any(c in value for c in ('<', '!', '~', '?', '[', chr(96))) and
                value[11:] not in bindings.types and
                bindings.external_types.get(value[11:], (None,))[0] == 'class')
    if not exact_class(actual) or not exact_class(formal):
        return False
    # A direct nominal class-base path proves the predefined reference
    # conversion; an unrelated type or interface/unknown generic link does
    # not. No implicit conversion operator or runtime type is inferred.
    current, target, seen = actual[11:], formal[11:], set()
    while current != target:
        if current in seen or not exact_class('@external::' + current):
            return False
        seen.add(current)
        info_row = bindings.external_types[current]
        if not info_row[1] or not info_row[1][0]:
            return False
        current = info_row[1][0]
    # The caller and declaring class are in the evaluated compilation.
    # Verify the receiver's exact source ancestry independently of the
    # argument conversion and the supplied/omitted parameter count.
    current, seen = bindings.resolve(receiver), set()
    while current != declaring:
        if (current not in bindings.classes or current in seen or
                current in bindings.incomplete_type_bases or bindings.type_parameters.get(current) or
                current.startswith('file:')):
            return False
        seen.add(current)
        current = bindings.resolve(bindings.bases.get(current), base=True)
    return True


def exact_closed_nonpublic_instance_access(arguments, signature, receiver, caller, declaring, info, bindings):
    """An exact source signature permits ordinary C# lexical/assembly access."""
    if (arguments is None or signature is None or not receiver or
            declaring not in bindings.classes or declaring in bindings.incomplete_type_bases or
            bindings.type_parameters.get(declaring) or declaring.startswith('file:') or
            any(c in receiver[1] for c in ('<', '!', '~', '?', chr(96))) or
            info.get('static') or info.get('override') or not info.get('supported') or
            signature.generic_arity or signature.params or signature.constraints or
            any(getattr(arguments, 'names', ())) or getattr(arguments, 'type_arguments', ()) or
            getattr(arguments, 'own_params_capture', False) or list(signature) != list(arguments) or
            tuple(signature.modes) != tuple(getattr(arguments, 'modes', [''] * len(arguments)))):
        return None

    receiver_owner = bindings.resolve(receiver)
    if receiver_owner != declaring:
        # An internal zero-argument member selected by the ordinary
        # method-group lookup is accessible on a known derived receiver.
        # Private/protected/override/generic paths stay excluded.
        if (not info.get('assembly_accessible') or arguments or signature or
                getattr(arguments, 'own_fixed_capture', False)):
            return None
        current, seen = receiver_owner, set()
        while current != declaring:
            if (current not in bindings.classes or current in seen or
                    current in bindings.incomplete_type_bases or bindings.type_parameters.get(current) or
                    current.startswith('file:')):
                return None
            seen.add(current)
            current = bindings.resolve(bindings.bases.get(current), base=True)
        return 'assembly'

    def closed(value):
        if type(value) is not str:
            return False
        if value.endswith('[]'):
            value = value[:-2]
        if value in PRIMITIVES:
            return True
        if any(c in value for c in ('<', '!', '~', '?', '[', chr(96))):
            return False
        if value.startswith('@global::'):
            target = bindings.resolve(('', value[1:]))
            return (target in bindings.types and target not in bindings.incomplete_type_bases and
                    not bindings.type_parameters.get(target))
        return (value.startswith('@external::') and value[11:] in bindings.external_types and
                value[11:] not in bindings.types)

    if not all(closed(value) for value in arguments):
        return None
    if (info.get('lexical_protected_virtual') and caller == declaring):
        return 'protected'
    if getattr(arguments, 'own_fixed_capture', False):
        return None
    if info.get('assembly_accessible'):
        return 'assembly'
    if (info.get('lexical_private') and
            (caller == declaring or caller.startswith(declaring + '+'))):
        return 'private'
    return None


def accessor_protected(accessor, inherited, raw, codec):
    if accessor is None:
        return False
    modifiers = {raw[c.start_byte:c.end_byte].decode(codec)
                 for c in accessor.named_children if c.type == 'modifier'}
    return 'protected' in modifiers if modifiers else inherited


def accessor_assembly_accessible(accessor, inherited, raw, codec):
    if accessor is None:
        return False
    modifiers = {raw[c.start_byte:c.end_byte].decode(codec)
                 for c in accessor.named_children if c.type == 'modifier'}
    return assembly_accessible(modifiers) if modifiers else inherited


def access_kind(node):
    parent = node.parent
    if parent.type == 'assignment_expression' and parent.child_by_field_name('left') == node:
        operator = next((c.type for c in parent.children if not c.is_named and c.type.endswith('=')), None)
        # Keep the Roslyn index's existing ICoalesceAssignment target
        # classification: it records the conditional assignment as Read.
        return 2 if operator == '=' else 1 if operator == '??=' else 3 if operator else None
    if parent.type in ('postfix_unary_expression', 'prefix_unary_expression') and any(
            c.type in ('++', '--') for c in parent.children):
        return 3
    if parent.type == 'argument':
        mode = next((c.type for c in parent.children if c.type in ('ref', 'out', 'in')), None)
        if mode:
            return {'ref': 3, 'out': 2, 'in': 1}[mode]
    return 1


def direct_constructor_assignment(node, constructor):
    """Prove a direct assignment in the constructor, not a nested function."""
    if (constructor.type != 'constructor_declaration' or node.parent.type != 'assignment_expression' or
            node.parent.child_by_field_name('left') != node or access_kind(node) != 2):
        return False
    parent = node.parent
    while parent and parent != constructor:
        if parent.type in ('lambda_expression', 'anonymous_method_expression', 'local_function_statement',
                           'query_expression'):
            return False
        parent = parent.parent
    return parent == constructor


def parameter_range(method, allow_params=False):
    parameters = method.child_by_field_name('parameters')
    if not parameters:
        return None
    params = any(c.type == 'params' for c in parameters.children)
    if params and not allow_params:
        return None
    items = [c for c in parameters.named_children if c.type == 'parameter']
    return sum(not any(c.type == '=' for c in item.children) for item in items), float('inf') if params else len(items)


def argument_count(invocation):
    arguments = invocation.child_by_field_name('arguments')
    return sum(c.type == 'argument' for c in arguments.named_children) if arguments else None


def static_result_candidate(node, method, owner, raw, codec, bindings, aliases):
    """A qualified source call whose return can be checked after collecting declarations."""
    function = node.child_by_field_name('function')
    if not function or function.type != 'member_access_expression':
        return None
    qualifier = function.child_by_field_name('expression')
    called = function.child_by_field_name('name')
    if not qualifier or qualifier.type != 'identifier' or not called or called.type != 'identifier':
        return None
    spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
    names = local_names(method, raw, codec)
    scoped = anonymous_shadows(qualifier, method, raw, codec)
    outer = enclosing_shadows(method, raw, codec) if method.type == 'local_function_statement' else set()
    if (names is None or scoped is None or outer is None or spelling in names | scoped | outer or
            method.type in ('property_declaration', 'indexer_declaration') and spelling == 'value'):
        return None
    reference = bindings.reference(qualifier, owner, method, raw, codec, aliases)
    if reference:
        name = raw[called.start_byte:called.end_byte].decode(codec).removeprefix('@')
        return 'static_call_result', (reference, spelling, name, argument_count(node))
    return None


def deferred_result_arguments(node, method, owner, raw, codec, bindings, aliases):
    """Ordinary exact arguments, or a captured class-constrained method slot.

    The latter is an object-conversion witness only for a sole source method
    whose formal is object. It is never passed to ordinary overload ranking.
    """
    values = scalar_arguments(node, method, raw, codec, bindings, owner, aliases)
    if values is not None:
        return values if not any(getattr(values,'names',())) and not any(
            getattr(values,'modes',())) and not getattr(values,'type_arguments',()) else None
    if method.type != 'method_declaration' or node.has_error:
        return None
    from csharp_receiver_binding import scope_shadows, SCOPED_EXPRESSIONS
    arguments = node.child_by_field_name('arguments')
    parameters = next((c for c in method.named_children if c.type == 'type_parameter_list'),None)
    if not arguments or not parameters:
        return None
    rows = [c for c in arguments.named_children if c.type != 'comment']
    if len(rows) != 2:
        return None
    operands = []
    for row in rows:
        children = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or len(children) != 1 or children[0].type != 'identifier':
            return None
        operands.append(children[0])
    first, second = operands
    reference = bindings.receiver(first,method,owner,raw,codec,aliases)
    actual = reference[1][1] if reference and reference[0]=='type' else None
    if (not actual or not actual.startswith('external::') or actual[10:] in bindings.types or
            bindings.external_types.get(actual[10:],(None,))[0] != 'class' or
            any(c in actual for c in ('<','!','~','?',chr(96)))):
        return None
    def spelling(n):
        return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n else ''
    name = spelling(second)
    scoped = anonymous_shadows(second,method,raw,codec)
    if (scoped is None or bindings.positive_pattern_kind(second,method,raw,codec) or
            bindings.visible_out_declaration(second,method,raw,codec)):
        return None
    kind = None
    current = second.parent
    while current and current != method:
        if current.type == 'block':
            entry = bindings.local_declarations(current,raw,codec).get(name)
            if entry:
                statement, declaration, _, _ = entry
                if (statement.end_byte > second.start_byte or
                        any(c.type not in ('variable_declaration',';') for c in statement.children)):
                    return None
                kind = declaration.child_by_field_name('type')
                break
        elif current.type in ('lambda_expression','anonymous_method_expression'):
            local = local_names(current,raw,codec)
            if local is None or name in local:
                return None
        elif current.type == 'foreach_statement':
            variable = current.child_by_field_name('left')
            if not variable or variable.type!='identifier' or spelling(variable)==name:
                return None
        elif current.type in ('for_statement','using_statement','catch_clause'):
            if scope_shadows(current,name,raw,codec) is not False:
                return None
        elif current.type in SCOPED_EXPRESSIONS or current.type in (
                'switch_section','labeled_statement','local_function_statement','query_expression'):
            return None
        current = current.parent
    if kind is None and current == method:
        ordinary = method.child_by_field_name('parameters')
        declared = [p for p in ordinary.named_children if p.type=='parameter' and
                    spelling(p.child_by_field_name('name'))==name] if ordinary else []
        if len(declared)==1 and not any(c.type=='modifier' for c in declared[0].named_children):
            kind = declared[0].child_by_field_name('type')
    if not kind or kind.type != 'identifier':
        return None
    slot = spelling(kind)
    slots = {spelling(p.child_by_field_name('name')) for p in parameters.named_children
             if p.type=='type_parameter'}
    if slot not in slots or not any(
            c.type=='type_parameter_constraints_clause' and re.fullmatch(
                r'where\s+@?'+re.escape(slot)+r'\s*:\s*class',spelling(c))
            for c in method.named_children):
        return None
    return ['@'+actual, '!class-object']


def bound_source_call_return(bindings, rows_by_owner, selected, exact_declaration=False):
    """Return a unique already-bound source call's exact closed nominal result."""
    if len(selected) != 1:
        return None
    declaring, target_id = next(iter(selected))
    row = rows_by_owner[declaring][target_id]
    if row[1] != 'Method':
        return None
    location = declaring, *row[2:5]
    reference = bindings.bound_method_returns.get(location) if exact_declaration else None
    if reference is None and not exact_declaration:
        entry = bindings.method_returns.get((declaring, row[0].removeprefix('.')))
        reference = entry[0] if entry else None
    if not reference or '!' in reference[1] or '~' in reference[1] or not bindings.resolve(reference):
        return None
    return reference


def source_indexer_receiver(node, method, owner, raw, codec, bindings, aliases):
    """Recognize an exact instance or a static member of a source type."""
    reference = bindings.closed_source_indexer_receiver(node, method, owner, raw, codec, aliases)
    if reference:
        return 'closed_source', reference
    target = bindings.source_indexer_instance_type(node, method, owner, raw, codec, aliases)
    if target:
        return 'instance', target
    if node.type != 'member_access_expression':
        return None
    qualifier, member = node.child_by_field_name('expression'), node.child_by_field_name('name')
    if not qualifier or qualifier.type != 'identifier' or not member or member.type != 'identifier':
        return None
    if bindings.receiver(qualifier, method, owner, raw, codec, aliases):
        return None
    spelling = raw[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
    locals_ = local_names(method, raw, codec)
    scoped = anonymous_shadows(qualifier, method, raw, codec)
    outer = enclosing_shadows(method, raw, codec) if method.type == 'local_function_statement' else set()
    if (locals_ is None or scoped is None or outer is None or spelling in locals_ | scoped | outer or
            method.type in ('property_declaration', 'indexer_declaration') and spelling == 'value'):
        return None
    reference = bindings.reference(qualifier, owner, method, raw, codec, aliases)
    name = raw[member.start_byte:member.end_byte].decode(codec).removeprefix('@')
    return ('static', (reference, spelling, name)) if reference else None


def source_indexer_declaration(node, owner, file, raw, projected, codec, bindings, aliases):
    name = next((c for c in node.children if c.type == 'this'), None)
    if not name:
        return None
    at = source_position(raw, name, codec, file)
    location = owner, file, at['line'], at['column']
    signature = scalar_signature(node, projected, codec, bindings=bindings, owner=owner, aliases=aliases)
    kind = node.child_by_field_name('type')
    if (not signature or signature.params or any(signature.optional) or
            any(signature.modes) or not kind or kind.type == 'ref_type'):
        signature = None
    modifiers = {projected[c.start_byte:c.end_byte].decode(codec) for c in node.named_children if c.type == 'modifier'}
    accessors = node.child_by_field_name('accessors')
    if accessors:
        getter = next((c for c in accessors.named_children if any(a.type == 'get' for a in c.children)), None)
        setter = next((c for c in accessors.named_children if any(a.type == 'set' for a in c.children)), None)
        own_read, own_write = getter is not None, setter is not None
        read = accessor_assembly_accessible(getter, assembly_accessible(modifiers), projected, codec)
        write = accessor_assembly_accessible(setter, assembly_accessible(modifiers), projected, codec)
    else:
        own_read = any(c.type == 'arrow_expression_clause' for c in node.named_children)
        own_write = write = False
        read = own_read and assembly_accessible(modifiers)
    result = bindings.reference(kind, owner, node, projected, codec, aliases) if signature else None
    # Preserve independently known arity even when a parameter type cannot
    # be represented (e.g. a tuple indexer). A different exact argument count
    # cannot compete; an unknown or params shape remains a blocker.
    parameters = node.child_by_field_name('parameters')
    items = [c for c in parameters.named_children if c.type != 'comment'] if parameters else []
    bounds = (parameter_range(node) if parameters and not parameters.has_error and items and
              all(c.type == 'parameter' for c in items) and
              not any(c.type == 'params' or c.type == 'modifier' and
                      projected[c.start_byte:c.end_byte].decode(codec) == 'params'
                      for p in items for c in p.children) else None)
    return location, signature, (own_read, own_write), (read, write), result, bounds


def source_indexer_choice(rows, arguments, access, same_type):
    match = source_indexer_match(rows, arguments, access, same_type)
    return match[0] if match else None


def member_name_node(node):
    if node is None:
        return None
    if node.type == 'indexer_declaration':
        return next((child for child in node.children if child.type == 'this'), None)
    if node.type == 'operator_declaration':
        return node.child_by_field_name('operator')
    if node.type == 'conversion_operator_declaration':
        return next((child for child in node.children if child.type in ('implicit', 'explicit')), None)
    return node.child_by_field_name('name')


def operator_parameter_call_arguments(invocation, operator, owner, raw, codec, bindings, aliases):
    """Exact instance call through a binary operator's declared own-type parameter."""
    from csharp_receiver_binding import generic_parts
    from csharp_scalar_binding import value_type
    if (operator.type != 'operator_declaration' or operator.has_error or invocation.has_error or
            owner not in bindings.classes or owner in bindings.incomplete_type_bases or owner.startswith('file:') or
            not any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static' for c in operator.named_children)):
        return None
    function, args = invocation.child_by_field_name('function'), invocation.child_by_field_name('arguments')
    receiver, member = (function.child_by_field_name('expression'), function.child_by_field_name('name')) if function and function.type == 'member_access_expression' else (None, None)
    if not receiver or receiver.type != 'identifier' or not member or member.type != 'identifier' or not args:
        return None
    body = operator.child_by_field_name('body')
    current = invocation.parent
    while current is not None and current != operator:
        if current.type not in ('block','expression_statement','assignment_expression','return_statement',
                                'arrow_expression_clause','argument','argument_list','invocation_expression',
                                'binary_expression','parenthesized_expression','member_access_expression'):
            return None
        current = current.parent
    if current != operator or not body or not body.start_byte <= invocation.start_byte < body.end_byte:
        return None
    parameters = operator.child_by_field_name('parameters')
    rows = [c for c in parameters.named_children if c.type != 'comment'] if parameters else []
    if len(rows) != 2 or any(p.type != 'parameter' or any(c.type == 'modifier' for c in p.named_children) for p in rows):
        return None
    declared = {}
    for parameter in rows:
        kind, name = parameter.child_by_field_name('type'), parameter.child_by_field_name('name')
        if not kind or not name or name.type != 'identifier':
            return None
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        if spelling in declared:
            return None
        declared[spelling] = kind
    shadows = local_names(body, raw, codec)
    if shadows is None or set(declared) & shadows:
        return None
    receiver_kind = declared.get(raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@'))
    reference = bindings.reference(receiver_kind, owner, operator, raw, codec, aliases)
    if not reference or bindings.resolve(reference) != owner:
        return None
    slots = bindings.type_parameters.get(owner, ())
    if slots:
        parts = generic_parts(reference[1])
        if not parts or parts[0] != 'global::' + owner or tuple(parts[1]) != tuple('!' + slot for slot in slots):
            return None
    elif any(c in reference[1] for c in ('<','!', '~','?',chr(96))):
        return None
    values = []
    for row in args.named_children:
        if row.type == 'comment':
            continue
        parts = [c for c in row.children if c.type != 'comment']
        if row.type != 'argument' or len(parts) != 1 or parts[0].type != 'identifier':
            return None
        kind = declared.get(raw[parts[0].start_byte:parts[0].end_byte].decode(codec).removeprefix('@'))
        value = value_type(kind, raw, codec, bindings, owner, operator, aliases)
        if value is None and kind and kind.type == 'identifier':
            slot = bindings.reference(kind, owner, operator, raw, codec, aliases)
            if slot and slot[0] == owner and slot[1] in {'!' + name for name in slots}:
                value = slot[1]
        if value not in PRIMITIVES and value not in {'!' + slot for slot in slots}:
            return None
        values.append(value)
    return values


def exact_method_role_only_shadow(method, invocation, spelling, owner, raw, codec, bindings, aliases):
    """A method-group use or conditional member name is not a lexical local."""
    if (method.type != 'method_declaration' or method.has_error or invocation.has_error or
            owner not in bindings.classes or bindings.static_imports(method) or static_scope(method, raw, codec) or
            (owner, spelling) not in bindings.method_returns or (owner, spelling) in bindings.members or
            (owner, spelling) in bindings.nested_names):
        return False
    names = local_names(method, raw, codec)
    scoped = anonymous_shadows(invocation, method, raw, codec)
    if names is None or scoped is None or spelling in names or spelling in scoped:
        return False
    current = invocation.parent
    while current and current != method:
        if current.type in ('lambda_expression','anonymous_method_expression','local_function_statement','query_expression'):
            return False
        current = current.parent
    if current != method:
        return False
    pending, seen_role = [method], False
    own_name = method.child_by_field_name('name')
    while pending:
        node = pending.pop()
        pending.extend(node.named_children)
        if node.type not in ('identifier','implicit_parameter') or node == own_name:
            continue
        token = raw[node.start_byte:node.end_byte].decode(codec)
        if token.removeprefix('@') != spelling:
            continue
        if node.type != 'identifier' or token != spelling:
            return False
        parent = node.parent
        if parent.type == 'invocation_expression' and parent.child_by_field_name('function') == node:
            continue
        if parent.type in ('member_access_expression','member_binding_expression') and parent.child_by_field_name('name') == node:
            seen_role = True
            continue
        if parent.type != 'argument' or [c for c in parent.children if c.type != 'comment'] != [node]:
            return False
        args = parent.parent
        creation = args.parent if args and args.type == 'argument_list' else None
        if (not creation or creation.type != 'object_creation_expression' or
                [c for c in args.named_children if c.type != 'comment'] != [parent]):
            return False
        kind = creation.child_by_field_name('type')
        ref = bindings.reference(kind, owner, method, raw, codec, aliases)
        target = bindings.resolve(ref)
        if (target not in bindings.types or bindings.kinds.get(target) != 'delegate' or
                bindings.type_parameters.get(target)):
            return False
        seen_role = True
    return seen_role


def member_context(node, types, raw, codec, bindings=None, aliases=None):
    parent, property_body = node.parent, False
    complex_initializer = False
    while parent and parent.type not in ('method_declaration', 'constructor_declaration',
            'local_function_statement', 'property_declaration', 'indexer_declaration', 'event_declaration',
            'conversion_operator_declaration'):
        if parent.type == 'variable_declarator' and parent.parent.type == 'variable_declaration' and (
                parent.parent.parent.type == 'field_declaration'):
            # The exact variable (not the whole field declaration) owns its
            # initializer, including when the declaration has multiple fields.
            equals = next((c for c in parent.children if c.type == '='), None)
            if not equals or node.start_byte < equals.end_byte:
                return None
            if complex_initializer:
                owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
                if not bindings or not owners or bindings.field_lambda_context(
                        node, parent, min(owners)[1], raw, codec, aliases or {}) is None:
                    return None
            break
        if parent.type in ('accessor_declaration', 'arrow_expression_clause'):
            property_body = True
        if parent.type in ('lambda_expression', 'anonymous_method_expression', 'initializer_expression',
                           'with_expression', 'anonymous_object_creation_expression'):
            complex_initializer = True
        if parent.type in ('class_declaration', 'struct_declaration', 'record_declaration',
                           'interface_declaration', 'attribute'):
            return None
        if node.type == 'identifier' and parent.type == 'initializer_expression':
            # In a collection/array initializer the values are ordinary
            # lexical expressions. An object member assignment's RHS is too;
            # its LHS belongs to the constructed object, never implicit this.
            entry = node
            while entry.parent != parent:
                entry = entry.parent
            if entry.type == 'assignment_expression':
                left = entry.child_by_field_name('left')
                if not left or left.start_byte <= node.start_byte < left.end_byte:
                    return None
        if node.type == 'identifier' and parent.type in (
                'with_expression', 'anonymous_object_creation_expression'):
            return None
        if parent.type == 'invocation_expression':
            function = parent.child_by_field_name('function')
            if function and raw[function.start_byte:function.end_byte].decode(codec) == 'nameof':
                return None
        parent = parent.parent
    if not parent or parent.type not in ('method_declaration', 'constructor_declaration',
                                         'local_function_statement', 'property_declaration', 'indexer_declaration',
                                         'event_declaration', 'variable_declarator', 'conversion_operator_declaration'):
        return None
    if parent.type == 'conversion_operator_declaration':
        body = parent.child_by_field_name('body')
        if not body or not body.start_byte <= node.start_byte < body.end_byte:
            return None
    if parent.type in ('indexer_declaration', 'event_declaration') and not property_body:
        return None
    if parent.type == 'property_declaration' and not property_body:
        value = parent.child_by_field_name('value')
        if not value or complex_initializer or not value.start_byte <= node.start_byte < value.end_byte:
            return None
    owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
    member = member_name_node(parent)
    return (parent, min(owners)[1], member) if owners and member else None


def enum_initializer_member_context(node, types, raw, codec, bindings):
    """A direct same-enum constant operand in a bitwise enum initializer."""
    if not node or node.type != 'identifier':
        return None
    current = node
    while current.parent:
        parent = current.parent
        if parent.type == 'enum_member_declaration':
            value, name = parent.child_by_field_name('value'), parent.child_by_field_name('name')
            if not value or value != current or not name or parent.has_error:
                return None
            members = parent.parent
            declaration = members.parent if members and members.type == 'enum_member_declaration_list' else None
            if not declaration or declaration.type != 'enum_declaration':
                return None
            owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
            owner = min(owners)[1] if owners else None
            spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
            known = bindings.enum_members.get(owner, ()) or bindings.nested_enum_members.get(owner, ())
            # Exclude self/cycles, unknown symbols and declarations in another
            # enum. The final member lookup still uses the exact owner.
            earlier = [c for c in members.named_children if c.type == 'enum_member_declaration' and c.end_byte < parent.start_byte and
                       (n := c.child_by_field_name('name')) and raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') == spelling]
            return (owner, name) if spelling in known and len(earlier) == 1 else None
        if parent.type == 'binary_expression':
            op = parent.child_by_field_name('operator')
            if not op or op.type not in ('|', '&', '^') or current not in (parent.child_by_field_name('left'), parent.child_by_field_name('right')):
                return None
        elif parent.type == 'parenthesized_expression':
            if [c for c in parent.named_children if c.type != 'comment'] != [current]:
                return None
        else:
            return None
        current = parent
    return None


def direct_conditional_condition(binding):
    """Only direct ?.Member or ?.Method(...), not a conditional write/chain."""
    tail = binding
    parent = binding.parent
    if parent and parent.type == 'invocation_expression' and parent.child_by_field_name('function') == binding:
        tail, parent = parent, parent.parent
    if not parent or parent.type != 'conditional_access_expression' or access_kind(parent) != 1:
        return None
    condition = parent.child_by_field_name('condition')
    if condition != tail:
        return condition
    # Tree-sitter nests a chain such as table?.Primary?.Name as the
    # second conditional's binding condition. Index the first direct
    # member too, but do not infer an ordinary chained method/result.
    outer = parent.parent
    if (tail.type == 'member_binding_expression' and outer and outer.type == 'conditional_access_expression' and
            access_kind(outer) == 1 and outer.child_by_field_name('condition') != parent):
        children = [c for c in outer.named_children if c.type != 'comment' and c != outer.child_by_field_name('condition')]
        if children == [parent]:
            return outer.child_by_field_name('condition')
    return None


def conditional_member_chain(node):
    """An ordinary dot chain rooted in a conditional property binding."""
    current = node
    while current and current.type == 'member_access_expression':
        name = current.child_by_field_name('name')
        if not name or name.type != 'identifier':
            return False
        current = current.child_by_field_name('expression')
    return bool(current and current.type == 'member_binding_expression')


def ordinary_conditional_getter_condition(binding):
    """Find the receiver of a pure ?.Property.Property chain, never a call/indexer."""
    tail = binding
    parent = tail.parent
    while parent and parent.type == 'member_access_expression' and parent.child_by_field_name('expression') == tail:
        name = parent.child_by_field_name('name')
        if not name or name.type != 'identifier':
            return None
        tail, parent = parent, parent.parent
    if tail == binding or not parent or parent.type != 'conditional_access_expression' or access_kind(parent) != 1:
        return None
    condition = parent.child_by_field_name('condition')
    if condition != tail:
        return condition
    # c?.P.Q?.R: the ordinary chain is the condition of the second
    # conditional. Recover the first receiver only from its direct parent.
    outer = parent.parent
    if (outer and outer.type == 'conditional_access_expression' and access_kind(outer) == 1 and
            outer.child_by_field_name('condition') != parent):
        children = [c for c in outer.named_children if c.type != 'comment' and c != outer.child_by_field_name('condition')]
        if children == [parent]:
            return outer.child_by_field_name('condition')
    return None


def conditional_source_receiver(condition, method, owner, raw, codec, bindings, aliases, depth=0):
    if not condition or depth > 12:
        return None
    if conditional_member_chain(condition):
        # Every preceding getter must yield an exact readable source
        # reference type. Do not follow conditional calls or indexers.
        previous = (direct_conditional_condition(condition) or ordinary_conditional_getter_condition(condition)
                    if condition.type == 'member_binding_expression' else condition.child_by_field_name('expression'))
        root = conditional_source_receiver(previous, method, owner, raw, codec, bindings, aliases, depth + 1)
        name = condition.child_by_field_name('name')
        if not root or not name or name.type != 'identifier':
            return None
        target = bindings.resolve_receiver(root)
        reference = bindings.receiver_reference(root, owner)
        spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
        value = bindings.scalar_member(target, spelling, owner, False, reference) if target else None
        if value and value.startswith('@global::') and bindings.reference_type(value) and bindings.resolve((owner, value[1:])):
            return 'type', (owner, value[1:])
        return None
    if condition.type == 'this' and not static_scope(method, raw, codec):
        return 'owner', owner
    root = bindings.receiver(condition, method, owner, raw, codec, aliases)
    if root:
        return root
    if condition.type in ('identifier', 'member_access_expression'):
        nominal = bindings.linq_source_member_value(condition, method, owner, raw, codec, aliases)
        if nominal and nominal.startswith('@global::') and bindings.reference_type(nominal) and bindings.resolve((owner, nominal[1:])):
            return 'type', (owner, nominal[1:])
    names = local_names(method, raw, codec)
    if names is None:
        return None
    if condition.type == 'identifier':
        return bindings.implicit_member(condition, method, owner, raw, codec, names)
    if condition.type == 'member_access_expression':
        return bindings.chain_receiver(condition, method, owner, raw, codec, aliases, names)
    return None


def qualified_static_field_context(node, types, raw, codec):
    """A field initializer value (including object initializer RHS), excluding captured scopes."""
    parent, child = node.parent, node
    while parent:
        if parent.type == 'assignment_expression':
            right = parent.child_by_field_name('right')
            if not right or not right.start_byte <= child.start_byte < right.end_byte or parent.parent.type != 'initializer_expression':
                return None
        elif parent.type not in ('initializer_expression', 'tuple_expression', 'argument', 'argument_list',
                                  'object_creation_expression', 'implicit_object_creation_expression',
                                  'array_creation_expression', 'implicit_array_creation_expression',
                                  'parenthesized_expression', 'binary_expression', 'prefix_unary_expression',
                                  'cast_expression', 'conditional_expression'):
            break
        child, parent = parent, parent.parent
    if (not parent or parent.type != 'variable_declarator' or parent.parent.type != 'variable_declaration' or
            parent.parent.parent.type != 'field_declaration'):
        return None
    equals = next((c for c in parent.children if c.type == '='), None)
    if not equals or node.start_byte < equals.end_byte:
        return None
    owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
    member = member_name_node(parent)
    return (parent, min(owners)[1], member) if owners and member else None


def static_tuple_initializer_member_context(node, types, raw, codec, bindings, aliases):
    """An own static scalar value used as a positional tuple initializer leaf."""
    argument = node.parent
    tuple_ = argument.parent if argument and argument.type == 'argument' else None
    if (not tuple_ or tuple_.type != 'tuple_expression' or tuple_.has_error or
            argument.child_by_field_name('name') or
            [c for c in argument.children if c.type != 'comment'] != [node] or
            tuple_.parent.type != 'initializer_expression'):
        return None
    context = qualified_static_field_context(node, types, raw, codec)
    if not context:
        return None
    parent, owner, member = context
    spelling = raw[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
    if not static_scope(parent, raw, codec) or owner not in bindings.classes:
        return None
    # No type-name inference and no receiver guess: the complete source
    # declaration prepass already proves this own readable static scalar.
    row = bindings.scalar_members.get((owner, spelling))
    if not row or not row[1] or not row[2] or row[0] not in PRIMITIVES:
        return None
    return parent, owner, member


def enum_static_field_context(node, types, raw, codec):
    """A direct static value expression in a field initializer, not a captured lambda."""
    parent = node.parent
    while parent and parent.type in ('initializer_expression', 'tuple_expression', 'argument', 'argument_list',
                                     'object_creation_expression', 'implicit_object_creation_expression',
                                     'array_creation_expression', 'implicit_array_creation_expression',
                                     'parenthesized_expression', 'binary_expression', 'prefix_unary_expression',
                                     'cast_expression', 'conditional_expression'):
        parent = parent.parent
    if (not parent or parent.type != 'variable_declarator' or parent.parent.type != 'variable_declaration' or
            parent.parent.parent.type != 'field_declaration' or
            not any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'static'
                    for c in parent.parent.parent.named_children)):
        return None
    equals = next((c for c in parent.children if c.type == '='), None)
    if not equals or node.start_byte < equals.end_byte:
        return None
    owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
    member = member_name_node(parent)
    return (parent, min(owners)[1], member) if owners and member else None


def static_array_selector_field_context(node, types, raw, codec, bindings):
    """Exact own static array capture in a direct field-initializer selector."""
    from csharp_method_candidates import SCALAR_TYPES
    element = node.parent
    if (not element or element.type != 'element_access_expression' or
            element.child_by_field_name('expression') != node or element.has_error):
        return None
    selector = element.parent
    if not selector or selector.type != 'lambda_expression' or selector.child_by_field_name('body') != element:
        return None
    parameter = selector.child_by_field_name('parameters')
    if not parameter or parameter.type != 'implicit_parameter' or selector.has_error:
        return None
    subscript = element.child_by_field_name('subscript')
    rows = [c for c in subscript.named_children if c.type != 'comment'] if subscript else []
    values = [c for c in rows[0].children if c.type != 'comment'] if len(rows)==1 and rows[0].type=='argument' else []
    def spelling(n):
        return raw[n.start_byte:n.end_byte].decode(codec).removeprefix('@') if n else ''
    name = spelling(node)
    if (len(values)!=1 or values[0].type!='identifier' or spelling(values[0])!=spelling(parameter) or
            name==spelling(parameter)):
        return None
    argument = selector.parent
    args = argument.parent if argument and argument.type == 'argument' else None
    invocation = args.parent if args and args.type == 'argument_list' else None
    if (not invocation or invocation.type != 'invocation_expression' or invocation.has_error or
            [c for c in argument.children if c.type!='comment'] != [selector]):
        return None
    field = invocation.parent
    declaration = field.parent if field and field.type=='variable_declarator' else None
    statement = declaration.parent if declaration and declaration.type=='variable_declaration' else None
    if (not statement or statement.type!='field_declaration' or statement.has_error or
            not any(c.type=='modifier' and spelling(c)=='static' for c in statement.named_children) or
            spelling(field.child_by_field_name('name'))==name):
        return None
    owners=[(end-begin,key) for begin,end,key in types if begin<=node.start_byte<end]
    if not owners:
        return None
    owner=min(owners)[1]
    row=bindings.scalar_members.get((owner,name))
    if (owner not in bindings.classes or owner in bindings.incomplete_type_bases or not row or
            not row[1] or not row[2] or row[0] not in {kind+'[]' for kind in SCALAR_TYPES | {'object'}}):
        return None
    # The lambda's implicit parameter is distinct from the captured array;
    # its actual element/index type is immaterial to the array field read.
    return field,owner,member_name_node(field)


def enum_attribute_context(node, types):
    """Find the direct declared member owning a constant attribute argument."""
    parent = node.parent
    while parent and parent.type in ('binary_expression', 'parenthesized_expression',
                                     'prefix_unary_expression', 'cast_expression', 'conditional_expression'):
        parent = parent.parent
    for kind in ('attribute_argument', 'attribute_argument_list', 'attribute', 'attribute_list'):
        if not parent or parent.type != kind:
            return None
        if kind == 'attribute_list' and any(c.type == 'attribute_target_specifier' for c in parent.named_children):
            return None
        parent = parent.parent
    if not parent or parent.type not in ('property_declaration', 'method_declaration', 'constructor_declaration'):
        return None
    owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
    member = member_name_node(parent)
    return (parent, min(owners)[1], member) if owners and member else None


def deferred_string_constant_context(node, types, raw, codec, bindings, aliases):
    """Exact simple source type in a property attribute or readonly object initializer RHS."""
    receiver, name = node.child_by_field_name('expression'), node.child_by_field_name('name')
    if (node.has_error or not receiver or receiver.type != 'identifier' or
            not name or name.type != 'identifier'):
        return None
    outer = node.parent
    if outer.type == 'attribute_argument':
        context = enum_attribute_context(node, types)
        if not context or context[0].type != 'property_declaration':
            return None
    elif (outer.type == 'assignment_expression' and outer.child_by_field_name('right') == node and
          outer.parent.type == 'initializer_expression' and outer.parent.parent.type == 'object_creation_expression'):
        context = qualified_static_field_context(node, types, raw, codec)
        if (not context or not any(c.type == 'modifier' and raw[c.start_byte:c.end_byte].decode(codec) == 'readonly'
                                   for c in context[0].parent.parent.named_children)):
            return None
    else:
        return None
    parent, owner, member = context
    qualifier = raw[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
    spelling = raw[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
    reference = bindings.reference(receiver, owner, parent, raw, codec, aliases)
    target = bindings.resolve(reference)
    names, scoped = local_names(parent, raw, codec), anonymous_shadows(receiver, parent, raw, codec)
    if (not target or target not in bindings.classes or '+' in target or bindings.type_parameters.get(target) or
            bindings.scoped_type(qualifier, owner, parent) != target or
            bindings.has_visible_external_type_name(qualifier, owner, parent) or bindings.static_imports(parent) or
            names is None or scoped is None or qualifier in names or qualifier in scoped):
        return None
    # Verify the lexical enclosing types and any class bases cannot supply
    # a competing nested type. Value/method shadow checks are deferred until
    # every source member is collected, as is the actual const-field check.
    scopes, current = [], owner
    while current:
        scopes.append(current)
        current = current.rpartition('+')[0]
    pending, seen = list(scopes), set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        if (current in bindings.incomplete_type_bases or (current, qualifier) in bindings.nested_names or
                current in bindings.base_types and not bindings.type_bases.get(current)):
            return None
        for base in bindings.type_bases.get(current, ()):
            if current in bindings.classes and bindings.external_interface_reference(base):
                continue
            source = bindings.resolve(base, base=True)
            if source:
                pending.append(source)
            elif not bindings.external_nested_type_absent(base, qualifier):
                return None
    row = bindings.scalar_members.get((target, spelling))
    if not row or row[0] != 'string' or not row[1] or not row[2]:
        return None
    return parent, owner, member, ('source_constant_context', (tuple(scopes), qualifier, target))


def dictionary_enum_key_member_context(node, types, raw, codec, bindings, aliases):
    """Direct source enum key of a verified framework delegate dictionary."""
    current = node
    for kind in ('argument', 'element_binding_expression', 'assignment_expression', 'initializer_expression'):
        current = current.parent
        if not current or current.type != kind:
            return None
        if kind == 'assignment_expression':
            expression = current.child_by_field_name('right')
            if not expression or expression.type != 'lambda_expression':
                return None
    creation = current.parent
    field = creation.parent if creation and creation.type in ('object_creation_expression', 'implicit_object_creation_expression') else None
    if not field or field.type != 'variable_declarator':
        return None
    owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
    member = field.child_by_field_name('name')
    if not owners or not member:
        return None
    owner = min(owners)[1]
    if (not bindings.static_field_enum_constant(node, field, owner, raw, codec, aliases) or
            bindings.field_delegate_parameters(field, expression, owner, raw, codec, aliases) is None):
        return None
    return field, owner, member


def dictionary_nameof_member_context(node, types, raw, codec, bindings, aliases):
    """A source member name used as the verified delegate dictionary key."""
    current = node
    for kind in ('argument', 'argument_list', 'invocation_expression', 'argument',
                 'element_binding_expression', 'assignment_expression', 'initializer_expression'):
        current = current.parent
        if not current or current.type != kind:
            return None
        if kind == 'invocation_expression':
            function = current.child_by_field_name('function')
            if not function or function.type != 'identifier' or raw[function.start_byte:function.end_byte].decode(codec) != 'nameof':
                return None
        if kind == 'assignment_expression':
            left = current.child_by_field_name('left')
            if not left or left.type != 'element_binding_expression':
                return None
            expression = current.child_by_field_name('right')
            if not expression or expression.type != 'lambda_expression':
                return None
    creation = current.parent
    field = creation.parent if creation and creation.type in ('object_creation_expression', 'implicit_object_creation_expression') else None
    if not field or field.type != 'variable_declarator':
        return None
    owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
    member = field.child_by_field_name('name')
    if not owners or not member:
        return None
    owner = min(owners)[1]
    if '+' in owner or chr(96) in owner or bindings.field_delegate_parameters(
            field, expression, owner, raw, codec, aliases) is None:
        return None
    return field, owner, member


def validate_previous(output, project, root):
    """Only replace an intact directory produced by this engine for this project."""
    if output.is_symlink() or not output.is_dir():
        raise ValueError('Invalid previous syntax index directory.')
    manifest_path = output / 'index.json'
    types = output / 'types'
    if manifest_path.is_symlink() or types.is_symlink() or not manifest_path.is_file() or not types.is_dir():
        raise ValueError('Invalid previous syntax index.')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if (manifest.get('Engine') != 'PythonTreeSitter' or manifest.get('Project') != project.name or
            (output / manifest.get('SourceRoot', '')).resolve() != root):
        raise ValueError('Previous index belongs to a different project or engine.')
    expected = set()
    for entry in manifest['Types']:
        name = entry[1]
        if not re.fullmatch(r'types/[0-9a-f]{32}\.json', name) or name in expected:
            raise ValueError('Invalid previous shard path.')
        expected.add(name)
        path = output / name
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry[5]:
            raise ValueError('Previous shard is missing or changed: ' + name)
    actual = {p.relative_to(output).as_posix() for p in output.rglob('*') if p != types}
    if actual != expected | {'index.json'}:
        raise ValueError('Previous index contains unrecognized files.')


def build_index(project, evaluated, replace=False, model_cache=None, external_usage=None, designer_inventory=None, request_hints=None, evaluated_guard=None):
    if request_hints is not None and not isinstance(request_hints,dict):
        raise ValueError('Receiver request hints require an optional dictionary sink.')
    if evaluated_guard is not None:
        from csharp_evaluated_seal import EvaluatedSeal
        if (not isinstance(evaluated_guard,EvaluatedSeal) or
                evaluated_guard.project!=Path(project).resolve() or evaluated_guard.evaluated!=Path(evaluated).resolve()):
            raise ValueError('Evaluated graph seal belongs to a different project/export.')
        if external_usage is not None or designer_inventory is not None:
            raise ValueError('Evaluated graph seal applies only to source V2 indexing.')
    if designer_inventory is not None:
        if replace or model_cache is not None or external_usage is not None or request_hints is not None:
            raise ValueError('Designer inventory is a separate read-only pass.')
        return _build_index(project, evaluated, designer_inventory=designer_inventory)
    if external_usage is not None:
        if replace or request_hints is not None:
            raise ValueError('External usage collection does not replace the source index or produce request hints.')
        if model_cache is None:
            return _build_index(project, evaluated, external_usage=external_usage)
        # Reuse only the same content-addressed syntax models and exact
        # CLR member-name metadata selection as the independent source
        # builder. Every semantic declaration/use pass is rebuilt.
        model_cache = Path(model_cache).absolute()
        if (model_cache.is_symlink() or model_cache.resolve().is_relative_to(Path(project).resolve().parent) or
                model_cache.resolve() == Path(evaluated).resolve()):
            raise ValueError('Keep external model cache outside the project and evaluated evidence.')
        from csharp_file_model_cache import PersistentFileModels
        with PersistentFileModels(model_cache, project) as persistent:
            return _build_index(project, evaluated, persistent=persistent, external_usage=external_usage)
    if model_cache is None:
        return _build_index(project, evaluated, replace, request_hints=request_hints,evaluated_guard=evaluated_guard)
    from csharp_file_model_cache import PersistentFileModels
    with PersistentFileModels(model_cache, project) as persistent:
        return _build_index(project, evaluated, replace, persistent, request_hints=request_hints,evaluated_guard=evaluated_guard)


def _build_index(project, evaluated, replace=False, persistent=None, external_usage=None, designer_inventory=None, request_hints=None, evaluated_guard=None):
    project = Path(project).resolve()
    root = project.parent
    output = root / 'analysis-out' / 'python-syntax'
    if external_usage is None and designer_inventory is None:
        if output.parent.is_symlink() or output.is_symlink() or (output.exists() and not replace):
            raise ValueError('Output must be a new directory: ' + str(output))
        if output.exists():
            validate_previous(output, project, root)

    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE).decode('utf-8').replace('\r\n', '\n').strip()

    commit = git('rev-parse', 'HEAD')
    tree = '\n'.join(line for line in git('-c', 'core.quotePath=true', 'ls-tree', '-r', 'HEAD', '--', '.').split('\n')
                     if not line.split('\t')[-1].strip('"').startswith('analysis-out/')
                     and line.split('\t')[-1].strip('"') != 'AGENTS.md')
    fingerprint = hashlib.sha256(tree.encode()).hexdigest()
    dirty = bool(git('status', '--porcelain', '--untracked-files=normal', '--', '.',
                     ':(exclude,glob)**/analysis-out/**', ':(exclude)AGENTS.md'))
    projections = {}
    models = FileSyntaxCache()
    catalog = type_catalog(project, evaluated, configured=True, projections=projections, models=models,
                           persistent=persistent)

    def parsed_model(file, projected):
        cached = models.get(file, projected)
        if cached is not None and cached[0] is not None:
            return cached[0]
        parsed = parse_source(projected)
        if cached is not None:
            models.attach_parsed(file, projected, parsed)
        return parsed
    if catalog['issues'] or any(t['conflict'] for t in catalog['types']):
        raise ValueError('Catalog contains issues or conflicting type declarations: ' +
                         json.dumps(catalog['issues'][:5], ensure_ascii=False))
    if persistent is not None:
        persistent.flush()
    symbols = catalog['configuration']['define_constants']
    declarations, groups, sources, calls, accesses, positional, signatures, base_signatures = {}, {}, {}, [], [], [], {}, {}
    hint_calls = [] if request_hints is not None else None
    nearest_using_arguments = {}
    scoped_inherited_arguments = {}
    source_extensions = []
    deferred_array_consumers = []
    deferred_result_consumers = []
    deferred_local_scalar_extensions = []
    deferred_local_result_arguments = []
    deferred_local_external_pairs = []
    exact_external_class_results = {}
    exact_object_results = set()
    anonymous_declarations, anonymous_accesses = {}, []
    delegate_invoke_declarations, delegate_invocations = {}, []
    own_delegate_events = {}
    indexer_declarations, indexer_accesses = {}, []
    constructors, constructor_initializers = {}, []
    base_constructors, base_initializers = {}, []
    constructor_only_members, constructor_assignments = {}, {}
    constant_fields, constant_case_sites = set(), set()
    method_info, all_signatures, generic_signatures = {}, {}, {}
    local_functions, local_declarations = {}, set()
    member_names = set()
    evidence = msbuild_evidence(evaluated, project)
    properties = evidence['properties']
    extension_names = {row['key'].rsplit('.', 1)[-1].rsplit('+', 1)[-1].split(chr(96))[0]
                       for row in catalog['types']}
    member_names = set(extension_names)
    if external_usage is not None:
        member_names.update(row['MetadataName'] for row in external_usage.catalog['Members'])
        member_names.add('MoveNext')  # exact opt-in foreach pattern metadata
    if evidence['items'].get('ReferencePath'):
        # Foreach binds GetEnumerator/Current without explicit calls in source.
        member_names.update(('GetEnumerator', 'Current', 'op_Implicit', 'op_Subtraction', 'StringComparer'))
        # Names at the root of source namespace qualifiers can be hidden by
        # inherited CLR value members, so include them in the metadata scan.
        member_names.update(part for row in catalog['types'] if not row['key'].startswith('file:')
                            for part in row['key'].split('+', 1)[0].rpartition('.')[0].split('.') if part)
        for projected in projections.values():
            codec = 'utf-16' if projected.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
            source = projected.decode(codec)
            # Query lowering can call Cast/Where without explicit member
            # spellings. Request their signatures for the bounded typed
            # query proof, including the static Convert qualifier.
            if re.search(r'\bfrom\b', source) and re.search(r'\bwhere\b', source) and re.search(r'\bselect\b', source):
                member_names.update(('Cast', 'Where', 'Select', 'Convert'))
            extension_names.update(re.findall(r'\b([A-Za-z_]\w*)\s*\(\s*this\s+', source))
            member_names.update(re.findall(r'\.\s*([A-Za-z_]\w*)', source))
            # An inherited Image getter can be the bare receiver of an
            # extension; no dotted Image member need appear elsewhere.
            # Select its CLR getter metadata for the exact nominal proof.
            if re.search(r'(?<![\w.])Image\s*\.', source):
                member_names.add('Image')
            # Check inherited external value names for simple static qualifiers.
            member_names.update(re.findall(r'\b([A-Za-z_]\w*)\s*\.\s*NewGuid\s*\(', source))
            member_names.update(re.findall(r'(?<![\w.])([A-Za-z_]\w*)\s*(?:<[^<>\r\n]+>)?\s*\(', source))
    metadata_cache = None
    if persistent is not None and evidence['items'].get('ReferencePath'):
        from csharp_assembly_cache import AssemblyMetadataCache
        metadata_cache = AssemblyMetadataCache(persistent.connection)
    reference_options = {'metadata_cache': metadata_cache} if metadata_cache is not None else {}
    external_types, reference_hashes = reference_types(evidence['items'].get('ReferencePath', ()),
                                                      project, member_names | extension_names, **reference_options)
    implicit_collections = (properties.get('UsingMicrosoftNETSdk', '').lower() == 'true' and
                            properties.get('ImplicitUsings', '').lower() in ('enable', 'true'))
    bindings = ReceiverBindings((row['key'] for row in catalog['types']), implicit_collections, external_types)
    if external_usage is not None:
        if any(row['MetadataOwner']=='System.Array' for row in external_usage.catalog['Members']):
            bindings.external_array_members={}
        external_usage.stage('source_and_reference_prepass')
    external_simple_names = {name.rsplit('.', 1)[-1] for name in external_types
                             if '+' not in name and chr(96) not in name}
    bindings.source_indexers = indexer_declarations
    extensions = ExtensionBindings()
    # Global imports apply to files that precede their declaration in the Compile list.
    for entry in catalog['files']:
        path = (root / entry['file']).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Source is outside the project: ' + entry['file'])
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('Source changed: ' + entry['file'])
        if b'global' not in raw and b'g\x00l\x00o\x00b\x00a\x00l' not in raw and b'\x00g\x00l\x00o\x00b\x00a\x00l' not in raw:
            continue
        codec = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
        if not re.search(r'\bglobal\b(?:\s|/\*[\s\S]*?\*/|//[^\r\n]*[\r\n]+)+using\b', raw.decode(codec)):
            continue
        projected = projections[entry['file']]
        codec, tree = parsed_model(entry['file'], projected)
        bindings.global_imports(tree, projected, codec)
        for node in tree.root_node.named_children:
            if node.type == 'using_directive':
                extensions.global_import(projected[node.start_byte:node.end_byte].decode(codec))
    for row in catalog['types']:
        key = row['key']
        groups[key] = []
        # The catalog already rejects conflicting declarations. Seed exact
        # reference-type kinds before processing any member signatures, so
        # a nullable reference to a later Compile item retains its type.
        # Base paths, generic slots and access visibility still come solely
        # from the declaration pass below.
        kind = row['declarations'][0]['kind']
        # The catalog's record kind covers both record classes and
        # record structs; do not seed that ambiguous category early.
        if kind in ('class', 'interface'):
            bindings.kinds[key] = kind
        for declaration in row['declarations']:
            declarations[(declaration['file'], declaration['start_byte'])] = key

    # Source delegates are declaration types, not CLR MulticastDelegate
    # metadata. Seed their exact nested visibility before any field/property
    # signature is evaluated, regardless of Compile order.
    for row in catalog['types']:
        declaration = row['declarations'][0]
        key = row['key']
        if (declaration['kind'] != 'delegate' or chr(96) in key or key.startswith('file:') or
                row['conflict'] or len(row['declarations']) != 1):
            continue
        projected = projections[declaration['file']]
        codec, tree = parsed_model(declaration['file'], projected)
        name = tree.root_node.descendant_for_byte_range(declaration['start_byte'], declaration['start_byte'] + 1)
        node = name.parent if name.type == 'identifier' else None
        if (not node or node.type != 'delegate_declaration' or node.has_error or
                node.child_by_field_name('name') != name):
            continue
        modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                     for c in node.named_children if c.type == 'modifier'}
        bindings.add_type(key, 'delegate', None, None, modifiers)
        # Roslyn anchors a synthesized Invoke at the delegate identifier,
        # exactly like its named type. Keep the restricted scalar declaration
        # signature separate; only a proved explicit invocation uses it.
        signature = scalar_signature(node, projected, codec)
        if signature is None:
            signature = scalar_signature(node, projected, codec, bindings=bindings,
                                         owner=key, aliases=bindings.aliases(tree, projected, codec))

        def closed_cli_event_formal(value):
            # Only exact non-generic CLR structs and single-dimensional
            # class vectors; no nominal conversion or unknown metadata.
            if not value.startswith('@external::') or any(c in value for c in ('<', '!', '?', '~')):
                return False
            vector = value.endswith('[]')
            definition = value[11:-2] if vector else value[11:]
            info = external_types.get(definition)
            return bool(info and definition not in bindings.types and
                        info[0] == ('class' if vector else 'struct'))

        if (signature is not None and not signature.generic_arity and not signature.params and
                not any(signature.modes) and all(value in PRIMITIVES | {'object'} or
                    closed_cli_event_formal(value) for value in signature) and
                (all(value in PRIMITIVES | {'object'} for value in signature) or not any(signature.optional))):
            anchor = source_position(projected, name, codec, declaration['file'])
            delegate_invoke_declarations[key] = (signature, declaration['file'], anchor['line'], anchor['column'])

    # Collect source type and scalar member declarations before binding any calls.
    # Compile item order must not change the result.
    extension_declarations = []
    if external_usage is not None and external_usage.catalog.get('QualifierHierarchy') is not None:
        bindings.external_qualifier_namespaces = set()
    type_nodes = ('class_declaration', 'struct_declaration', 'record_declaration', 'interface_declaration')
    containers = ('compilation_unit', 'namespace_declaration', 'file_scoped_namespace_declaration', 'declaration_list')
    for entry in catalog['files']:
        file = entry['file']
        projected = projections[file]
        codec, tree = parsed_model(file, projected)
        aliases = bindings.aliases(tree, projected, codec)
        indexer_raw = None
        pending = [(tree.root_node, None)]
        while pending:
            node, owner = pending.pop()
            if node.type in containers:
                if (external_usage is not None and external_usage.catalog.get('QualifierHierarchy') is not None and
                        node.type in ('namespace_declaration','file_scoped_namespace_declaration')):
                    from csharp_external_method_binding import record_qualifier_namespaces
                    record_qualifier_namespaces(bindings,node,projected,codec)
                pending.extend((child, owner) for child in node.named_children)
                continue
            if node.type == 'extension_declaration':
                # C# 14 extension blocks can expose methods/properties not
                # represented by the legacy this-parameter declaration pass.
                bindings.source_extension_inventory_complete = False
                continue
            if node.type == 'enum_declaration':
                name = node.child_by_field_name('name')
                target = declarations.get((file, name.start_byte)) if name else None
                body = node.child_by_field_name('body')
                if target and chr(96) not in target and not target.startswith('file:') and body and not node.has_error:
                    names = [child.child_by_field_name('name') for child in body.named_children
                             if child.type == 'enum_member_declaration']
                    if all(names):
                        values = [projected[n.start_byte:n.end_byte].decode(codec).removeprefix('@') for n in names]
                        if len(set(values)) == len(values):
                            if '+' in target:
                                modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                                             for c in node.named_children if c.type == 'modifier'}
                                bindings.add_type(target, 'enum', None, None, modifiers)
                                bindings.nested_enum_members[target] = frozenset(values)
                            else:
                                bindings.enum_members[target] = frozenset(values)
                                bindings.kinds[target] = 'enum'
                            for value in values:
                                # Enum members are implicitly public static readonly
                                # constants. Preserve their source read references.
                                bindings.add_member(target, value, (target, 'global::' + target.replace('+', '.')),
                                                    public=True, static=True, readable=True, assembly_readable=True)
                continue
            if node.type in type_nodes:
                name = node.child_by_field_name('name')
                owner = declarations.get((file, name.start_byte)) if name else None
                if not owner:
                    continue
                base_list = next((c for c in node.named_children if c.type == 'base_list'), None)
                first = base_list.named_children[0] if base_list and base_list.named_children else None
                base = bindings.reference(first, owner, node, projected, codec, aliases)
                value = bindings.value_type(first, projected, codec, owner, node, aliases)
                if not value and first and first.type in ('generic_name', 'qualified_name'):
                    value = bindings.external_value_type(first, projected, codec, owner, node, aliases, allow_open=True)
                if value and value.startswith('@external::'):
                    base = owner, value[1:]
                modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                             for c in node.named_children if c.type == 'modifier'}
                parameters = next((c for c in node.named_children if c.type == 'type_parameter_list'), None)
                names = [p.child_by_field_name('name') for p in parameters.named_children
                         if p.type == 'type_parameter'] if parameters else []
                kind = node.type.removesuffix('_declaration')
                if kind == 'record' and any(c.type == 'struct' for c in node.children):
                    kind = 'struct'
                bindings.add_type(owner, kind, base_list, base, modifiers,
                                  [projected[n.start_byte:n.end_byte].decode(codec).removeprefix('@') for n in names if n])
                if kind == 'class' and external_usage is not None and (hasattr(bindings,'external_array_members') or
                        external_usage.catalog.get('Hierarchy') is not None or
                        external_usage.catalog.get('QualifierHierarchy') is not None or
                        any(external_usage.catalog.get(flag) is True for flag in
                            ('GenericProperties','GenericMethods','GenericIndexers','NominalProperties'))):
                    from csharp_external_source_property import record_source_class_inventory
                    record_source_class_inventory(bindings, owner, node, projected, codec)
                if kind == 'class' and ('abstract' in modifiers or any(
                        child.type == 'parameter_list' for child in node.named_children)):
                    # Primary/abstract declarations are outside the copy
                    # constructor proof, including other partial declarations.
                    bindings.source_copy_constructors.setdefault(owner, []).append(False)
                if names:
                    bindings.add_class_interface_constraints(owner, node, projected, codec, aliases)
                    if ('+' in owner and kind == 'class' and 'partial' not in modifiers and not base_list and
                            not any(c.type == 'type_parameter_constraints_clause' for c in node.named_children)):
                        bindings.unconstrained_nested_types.add(owner)
                if base_list:
                    bases = bindings.type_bases.setdefault(owner, [])
                    for child in base_list.named_children:
                        ref = bindings.reference(child, owner, node, projected, codec, aliases)
                        value = bindings.value_type(child, projected, codec, owner, node, aliases)
                        if not value and child.type in ('generic_name', 'qualified_name'):
                            value = bindings.external_value_type(child, projected, codec, owner, node, aliases, allow_open=True)
                        if value and value.startswith('@external::'):
                            ref = owner, value[1:]
                        if ref:
                            bases.append(ref)
                        else:
                            bindings.incomplete_type_bases.add(owner)
                pending.extend((child, owner) for child in node.named_children if child.type == 'declaration_list')
                continue
            if not owner:
                continue
            if node.type == 'indexer_declaration':
                if indexer_raw is None:
                    indexer_raw = (root / file).read_bytes()
                    if hashlib.sha256(indexer_raw).hexdigest() != entry['sha256']:
                        raise ValueError('Source changed: ' + file)
                row = source_indexer_declaration(node, owner, file, indexer_raw, projected, codec, bindings, aliases)
                if row:
                    indexer_declarations.setdefault(owner, []).append(row)
                continue
            if node.type == 'conversion_operator_declaration' and any(c.type == 'implicit' for c in node.children):
                bindings.user_conversions.add(owner)
                continue
            if node.type == 'constructor_declaration':
                modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                             for c in node.named_children if c.type == 'modifier'}
                if 'static' not in modifiers:
                    bounds = parameter_range(node, allow_params=True)
                    if not bounds or bounds[0] <= 1 <= bounds[1]:
                        signature = (scalar_signature(node, projected, codec, bindings=bindings,
                                                      owner=owner, aliases=aliases)
                                     if bounds == (1, 1) and 'public' in modifiers and not node.has_error else None)
                        exact = bool(signature and not signature.params and not any(signature.modes) and
                                     not any(signature.optional) and
                                     list(signature) == ['@global::' + owner.replace('+', '.')])
                        bindings.source_copy_constructors.setdefault(owner, []).append(exact)
                continue
            if node.type in ('method_declaration', 'event_declaration'):
                # Explicit implementations are not ordinary members of the
                # class's simple-name lookup/overload set.
                if any(c.type == 'explicit_interface_specifier' for c in node.named_children):
                    continue
                name = node.child_by_field_name('name')
                if name:
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    bindings.scalar_members.setdefault((owner, spelling), None)
                    bindings.scalar_element_members.pop((owner, spelling), None)
                    if node.type == 'method_declaration':
                        if spelling in LINQ_OPERATIONS:
                            bindings.linq_methods.add(spelling)
                        parameters = node.child_by_field_name('parameters')
                        first = next((c for c in parameters.named_children if c.type == 'parameter'), None) if parameters else None
                        if first and any(c.type == 'modifier' and projected[c.start_byte:c.end_byte].decode(codec) == 'this'
                                         for c in first.named_children):
                            at = source_position(projected, name, codec, file)
                            location = owner, file, at['line'], at['column']
                            extension_declarations.append((owner, spelling, location, node, projected, codec, tree))
                            bindings.source_extension_names.add(spelling)
                        modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                                     for c in node.named_children if c.type == 'modifier'}
                        returns = node.child_by_field_name('returns')
                        primitive = primitive_type(returns, projected, codec)
                        reference = ((owner, '#' + primitive) if primitive else
                                     bindings.reference(returns, owner, node, projected, codec, aliases))
                        supported = (reference and node.child_by_field_name('parameters') and not any(
                            c.type in ('type_parameter_list', 'explicit_interface_specifier') for c in node.named_children))
                        if supported and primitive == 'object' and not any(
                                c.type == 'ref_type' for c in node.named_children):
                            at = source_position(projected, name, codec, file)
                            exact_object_results.add((owner, file, at['line'], at['column']))
                        if (supported and not node.has_error and not any(c.type == 'ref_type' for c in node.named_children) and
                                reference[1].startswith('external::') and
                                reference[1][10:] not in bindings.types and
                                bindings.external_types.get(reference[1][10:], (None,))[0] == 'class' and
                                not any(c in reference[1] for c in ('<','!','~','?',chr(96)))):
                            at = source_position(projected,name,codec,file)
                            exact_external_class_results[(owner,file,at['line'],at['column'])] = reference
                        if supported and not reference[1].startswith(('#', 'external::')) and not reference[1].endswith(('[]', '[key]')):
                            # The call selector will later prove the exact
                            # declaration. Unlike name/count inference this
                            # result does not need to exclude params methods.
                            at = source_position(projected, name, codec, file)
                            bindings.bound_method_returns[(owner, file, at['line'], at['column'])] = reference
                        bounds = parameter_range(node)
                        bindings.add_method_return(owner, spelling, reference, 'static' in modifiers,
                                                   bool(supported), bounds, inherited=bool(
                                                       modifiers & {'public', 'protected', 'internal'}) and
                                                   'private' not in modifiers)
                        if external_usage is not None:
                            from csharp_external_source_call import record_source_call_result
                            record_source_call_result(bindings, owner, spelling, node, projected, codec,
                                                      aliases, reference, supported)
                        result_signature = (scalar_signature(node, projected, codec, bindings=bindings,
                                                             owner=owner, aliases=aliases)
                                            if primitive and supported and 'static' not in modifiers else None)
                        result_row = None
                        if (result_signature is not None and not result_signature.params and
                                not any(result_signature.modes)):
                            result_row = result_signature, primitive, assembly_accessible(modifiers)
                        bindings.scalar_result_methods.setdefault((owner, spelling), []).append(result_row)
                        nominal_target = (bindings.resolve(reference) if supported and not primitive and
                                          'static' not in modifiers and reference and '<' not in reference[1] else None)
                        nominal = '@global::' + nominal_target.replace('+', '.') if nominal_target else None
                        nominal_signature = (scalar_signature(node, projected, codec, bindings=bindings,
                                                              owner=owner, aliases=aliases) if nominal else None)
                        nominal_row = None
                        if (nominal_signature is not None and not nominal_signature.params and
                                not any(nominal_signature.modes)):
                            nominal_row = nominal_signature, nominal, assembly_accessible(modifiers)
                            bindings.nominal_result_names.add(spelling)
                        bindings.nominal_result_methods.setdefault((owner, spelling), []).append(nominal_row)
                        if (not primitive and 'static' not in modifiers and
                                not modifiers.intersection(('public', 'protected', 'internal')) and not node.has_error and
                                not any(c.type in ('type_parameter_list', 'explicit_interface_specifier') for c in node.named_children)):
                            tuple_shape = bindings.named_tuple_list_shape(returns, node, owner, projected, codec, aliases)
                            if tuple_shape:
                                signature = scalar_signature(node, projected, codec, bindings=bindings,
                                                             owner=owner, aliases=aliases)
                                if signature is not None and not signature.params and not any(signature.modes) and not any(signature.optional):
                                    bindings.named_tuple_list_methods[(owner, spelling)] = signature, tuple_shape
                                    bindings.named_tuple_member_names.update(name for name, value in tuple_shape.items()
                                                                             if value.startswith(('global::', 'external::')))
                        # An exact ordinary own method may return a CLR
                        # class. Keep every competing source declaration as
                        # a row, including unsupported/unknown signatures.
                        external_row = None
                        if (supported and not node.has_error and 'static' not in modifiers and
                                reference and reference[1].startswith('external::') and
                                reference[1][10:] not in bindings.types and
                                bindings.external_types.get(reference[1][10:], (None,))[0] == 'class'):
                            sig = scalar_signature(node, projected, codec, bindings=bindings, owner=owner, aliases=aliases)
                            if (sig is not None and not sig.generic_arity and not sig.params and not sig.constraints and
                                    not any(sig.optional) and not any(sig.modes)):
                                external_row = sig, '@' + reference[1]
                        if external_row is not None:
                            bindings.own_external_nominal_returns.setdefault((owner, spelling), []).append(external_row)
                        # Separate inventory: do not broaden the ordinary
                        # nominal-result path. Cast proof requires every
                        # competing overload to have an exact CLR class
                        # return and a supported positional signature.
                        if (supported and not primitive and 'static' not in modifiers and
                                reference[1].startswith('external::') and '<' not in reference[1] and
                                reference[1][10:] not in bindings.types and
                                bindings.external_types.get(reference[1][10:], (None,))[0] == 'class'):
                            signature = scalar_signature(node, projected, codec, bindings=bindings,
                                                         owner=owner, aliases=aliases)
                            if signature is not None and not signature.params and not any(signature.modes):
                                bindings.external_class_result_methods.setdefault((owner, spelling), []).append(
                                    (signature, '@' + reference[1], assembly_accessible(modifiers)))
                        if (supported and not node.has_error and 'static' not in modifiers and
                                returns.type in ('generic_name', 'qualified_name')):
                            value = bindings.value_type(returns, projected, codec, owner, node, aliases)
                            if bindings.closed_dictionary_value(value):
                                signature = scalar_signature(node, projected, codec, bindings=bindings,
                                                             owner=owner, aliases=aliases)
                                if (signature is not None and not signature.params and not any(signature.modes) and
                                        not any(signature.optional)):
                                    bindings.closed_dictionary_result_methods.setdefault((owner, spelling), []).append(
                                        (signature, value, assembly_accessible(modifiers)))
                                    bindings.closed_dictionary_result_names.add(spelling)
                        if supported and 'static' in modifiers and not primitive and reference and '<' not in reference[1]:
                            static_nominal_target = bindings.resolve(reference)
                            static_nominal_signature = scalar_signature(
                                node, projected, codec, allow_static=True, bindings=bindings,
                                owner=owner, aliases=aliases) if static_nominal_target else None
                            if (static_nominal_signature is not None and not static_nominal_signature.params and
                                    not any(static_nominal_signature.modes)):
                                bindings.same_owner_static_nominal_methods[(owner, spelling)] = (
                                    static_nominal_signature, '@global::' + static_nominal_target.replace('+', '.'), True)
                        if (supported and not node.has_error and 'static' in modifiers and reference and
                                reference[1].startswith('external::') and reference[1][10:] not in bindings.types and
                                bindings.external_types.get(reference[1][10:], (None,))[0] == 'class'):
                            signature = scalar_signature(node, projected, codec, allow_static=True, bindings=bindings,
                                                         owner=owner, aliases=aliases)
                            if (signature is not None and not signature.params and not signature.generic_arity and
                                    not signature.constraints and not any(signature.optional) and not any(signature.modes)):
                                bindings.same_owner_static_external_methods[(owner, spelling)] = signature, '@' + reference[1]
                        static_signature = (scalar_signature(node, projected, codec, allow_static=True, bindings=bindings,
                                                             owner=owner, aliases=aliases)
                                            if primitive and supported and 'static' in modifiers else None)
                        static_row = None
                        if (static_signature is not None and not static_signature.params and
                                not any(static_signature.modes)):
                            static_row = static_signature, primitive, assembly_accessible(modifiers)
                        bindings.static_scalar_result_methods.setdefault((owner, spelling), []).append(static_row)
                        # Preserve a unique simple one-argument method declaration
                        # for contextual Action<T> applicability proof. Every
                        # duplicate/unsupported method remains a blocker.
                        callback = None
                        callback_signature = None
                        callback_bounds = parameter_range(node, allow_params=True)
                        if callback_bounds and not any(c.type in ('type_parameter_list',
                                'explicit_interface_specifier') for c in node.named_children):
                            sig = scalar_signature(node, projected, codec, allow_static=True,
                                                   bindings=bindings, owner=owner, aliases=aliases)
                            if sig and not sig.params and not any(sig.modes):
                                # A complete optional signature is still
                                # exact when every formal is supplied. Keep
                                # the old one-argument proof unchanged.
                                callback_signature = tuple(sig), 'static' in modifiers
                                if len(sig) == 1 and not any(sig.optional):
                                    callback = sig[0], 'static' in modifiers
                        callback_key = owner, spelling
                        bindings.callback_parameter_groups.setdefault(callback_key, []).append(
                            (callback_bounds, callback_signature))
                        # Exact arity is independent of the return type.
                        # Record only plain, well-formed parameter syntax
                        # with known ordinary modes and no params/attributes.
                        exact_arity = None
                        if (result_row is None and parameters and not node.has_error and not parameters.has_error and
                                all(c.type in ('(', ')', ',', 'parameter', 'comment') for c in parameters.children)):
                            formals = [c for c in parameters.named_children if c.type == 'parameter']
                            known = True
                            for formal in formals:
                                modes = [projected[c.start_byte:c.end_byte].decode(codec) for c in formal.named_children
                                         if c.type == 'modifier']
                                if (not formal.child_by_field_name('type') or not formal.child_by_field_name('name') or
                                        modes not in ([], ['ref'], ['out'], ['in']) or
                                        any(c.type == 'attribute_list' for c in formal.named_children) or
                                        modes and any(c.type == '=' for c in formal.children)):
                                    known = False
                                    break
                            if known:
                                exact_arity = (sum(not any(c.type == '=' for c in formal.children)
                                                   for formal in formals), len(formals))
                        if exact_arity is not None:
                            index = len(bindings.scalar_result_methods[callback_key]) - 1
                            bindings.callback_exact_arity_groups.setdefault(callback_key, {})[index] = exact_arity
                        if (modifiers == {'protected', 'override'} and returns and
                                projected[returns.start_byte:returns.end_byte].decode(codec) == 'void' and
                                callback_signature and not callback_signature[1] and callback_bounds and
                                callback_bounds[0] == callback_bounds[1] == len(callback_signature[0]) > 0 and
                                parameters and not node.has_error and
                                all(c.type in ('(', ')', ',', 'parameter', 'comment') for c in parameters.children) and
                                not any(c.type == 'attribute_list' for formal in parameters.named_children
                                        if formal.type == 'parameter' for c in formal.named_children)):
                            bindings.protected_required_source_overrides[callback_key] = (
                                bindings.protected_required_source_overrides.get(callback_key, 0) + 1)
                        bindings.callback_parameters[callback_key] = (
                            callback if callback_key not in bindings.callback_parameters else None)
                        if callback and 'public' in modifiers and 'static' not in modifiers:
                            bindings.public_callback_parameters.add(callback_key)
                        bindings.add_source_action_method(owner, spelling, node, projected, codec, aliases,
                                                          bounds, assembly_accessible(modifiers))
                        bindings.add_source_out_method(owner, spelling, node, projected, codec, aliases,
                                                       assembly_accessible(modifiers))
                        bindings.add_generic_source_method(owner, spelling, node, projected, codec, aliases,
                                                           'public' in modifiers, bounds)

                        sequence_row = None
                        if (supported and bounds and bounds[0] == bounds[1] and
                                returns.type in ('generic_name', 'qualified_name') and 'static' not in modifiers):
                            sequence = bindings.value_type(returns, projected, codec, owner, node, aliases)
                            signature = scalar_signature(node, projected, codec, bindings=bindings,
                                                         owner=owner, aliases=aliases) if sequence and sequence.startswith(
                                '@external::System.Collections.Generic.List' + chr(96) + '1<') else None
                            if signature is not None and not signature.params and not any(signature.optional) and not any(signature.modes):
                                sequence_row = signature, sequence
                        if sequence_row is not None:
                            bindings.grouped_source_returns.setdefault((owner, spelling), []).append(sequence_row)
                            if modifiers == {'protected', 'virtual'}:
                                bindings.protected_virtual_list_returns.add((owner, spelling))

                        if (supported and bounds == (0, 0) and returns.type in ('generic_name', 'qualified_name') and
                                bindings.method_returns.get((owner, spelling))):
                            value = bindings.value_type(returns, projected, codec, owner, node, aliases)
                            if value and value.startswith('@external::System.Collections.Generic.List' + chr(96) + '1<'):
                                bindings.source_zero_sequence_returns[(owner, spelling)] = value
                            if 'static' in modifiers and bindings.string_collection_enumerable(value):
                                bindings.static_sequence_returns[(owner, spelling)] = value, assembly_accessible(modifiers)
                continue
            if node.type not in ('field_declaration', 'property_declaration', 'event_field_declaration'):
                continue
            if any(c.type == 'explicit_interface_specifier' for c in node.named_children):
                continue
            variables = next((c for c in node.named_children if c.type == 'variable_declaration'), None)
            kind = variables.child_by_field_name('type') if variables else node.child_by_field_name('type')
            names = ([c.child_by_field_name('name') for c in variables.named_children if c.type == 'variable_declarator']
                     if variables else [node.child_by_field_name('name')])
            modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                         for c in node.named_children if c.type == 'modifier'}
            readable = node.type != 'event_field_declaration'
            implicit_interface_public = (node.type == 'property_declaration' and bindings.kinds.get(owner) == 'interface' and
                                         not modifiers & {'public', 'private', 'internal', 'protected'})
            public = 'public' in modifiers or implicit_interface_public
            assembly_readable = assembly_accessible(modifiers) or implicit_interface_public
            protected_readable = 'protected' in modifiers
            accessors = next((c for c in node.named_children if c.type == 'accessor_list'), None)
            if accessors:
                getter = next((c for c in accessors.named_children if c.type == 'accessor_declaration'
                               and any(a.type == 'get' for a in c.children)), None)
                readable = getter is not None
                public = public and readable and not any(c.type == 'modifier' for c in getter.named_children)
                assembly_readable = accessor_assembly_accessible(getter, assembly_readable, projected, codec)
                protected_readable = accessor_protected(getter, protected_readable, projected, codec)
            scalar = bindings.value_type(kind, projected, codec, owner, node, aliases)
            collection = scalar and (scalar.endswith('[]') or '<' in scalar)
            reference = bindings.reference(kind, owner, node, projected, codec, aliases) if not scalar or collection else None
            if not scalar:
                # Keep the exact CLR List<T> shape for a generic declaring
                # class slot. The legacy receiver encoding !T[] cannot be
                # substituted as a nominal getter for an inherited indexer.
                generic = kind if kind and kind.type == 'generic_name' else (
                    kind.child_by_field_name('name') if kind and kind.type == 'qualified_name' else None)
                identifier = next((c for c in generic.named_children if c.type == 'identifier'), None) if generic else None
                nominal = (bindings.external_value_type(kind, projected, codec, owner, node, aliases, allow_open=True)
                           if identifier and projected[identifier.start_byte:identifier.end_byte].decode(codec) == 'List' else None)
                if (nominal and re.fullmatch(r'@external::System\.Collections\.Generic\.List' + chr(96) + r'1<![A-Za-z_]\w*>', nominal)):
                    scalar = nominal
                elif reference and reference[1].startswith('!'):
                    scalar = reference[1]
                elif reference and reference[1].startswith('external::System.Collections.Concurrent.ConcurrentBag' + chr(96) + '1<'):
                    scalar = '@' + reference[1]
            for name in names:
                if not name:
                    continue
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                # Fill the candidate name index before binding any file.
                # Unqualified inherited/member uses may have no explicit dot
                # or invocation anywhere in the project, and the declaration
                # can occur in a later Compile item.
                if node.type in ('field_declaration', 'property_declaration'):
                    member_names.add(spelling)
                key = owner, spelling
                value = (scalar, bool(modifiers & {'static', 'const'}), readable, public,
                         assembly_readable, protected_readable) if scalar else None
                if hasattr(bindings,'external_array_members'):
                    from csharp_external_array_property import record_array_member
                    record_array_member(bindings,key,kind,node,projected,codec,aliases,
                                        bool(modifiers & {'static','const'}),readable and 'fixed' not in modifiers,
                                        public,assembly_readable,protected_readable)
                if key in bindings.scalar_members:
                    bindings.scalar_element_members.pop(key, None)
                elif (reference and reference[1].startswith('#') and reference[1].endswith('[]') and
                      readable and not modifiers & {'static', 'const', 'fixed'}):
                    bindings.scalar_element_members[key] = reference
                if key in bindings.scalar_members:
                    bindings.writable_nominal_struct_members.pop(key, None)
                elif (scalar and scalar.startswith('@external::') and
                      bindings.external_types.get(scalar[11:], (None,))[0] == 'struct' and
                      not modifiers & {'static', 'const', 'readonly', 'fixed'}):
                    # Preserve exact setter access before contextual lambda
                    # collection, independently of the later access pass.
                    setter = next((c for c in accessors.named_children if c.type == 'accessor_declaration' and
                                   any(a.type == 'set' for a in c.children)), None) if accessors else None
                    if node.type == 'field_declaration' or (node.type == 'property_declaration' and setter):
                        setter_public = 'public' in modifiers and (not setter or not any(
                            c.type == 'modifier' for c in setter.named_children))
                        setter_assembly = assembly_accessible(modifiers)
                        setter_protected = 'protected' in modifiers
                        if setter:
                            setter_assembly = accessor_assembly_accessible(setter,setter_assembly,projected,codec)
                            setter_protected = accessor_protected(setter,setter_protected,projected,codec)
                        bindings.writable_nominal_struct_members[key] = (
                            scalar, setter_public, setter_assembly, setter_protected)
                if key in bindings.scalar_members:
                    bindings.mutable_instance_fields.pop(key, None)
                elif (node.type == 'field_declaration' and scalar and
                        not modifiers & {'static', 'readonly', 'const', 'fixed'}):
                    bindings.mutable_instance_fields[key] = (scalar, assembly_readable or protected_readable)
                if key in bindings.scalar_members:
                    own_delegate_events.pop(key, None)
                elif (node.type == 'event_field_declaration' and value and
                      not modifiers & {'static', 'abstract', 'extern', 'virtual', 'override'} and
                      bindings.declared_source_delegate_value(scalar, owner)):
                    # The event's backing value is readable only inside its
                    # own declaring type. Do not change scalar_members.
                    own_delegate_events[key] = scalar
                bindings.scalar_members[key] = value if key not in bindings.scalar_members else None
                if (node.type == 'property_declaration' and not readable and accessors and scalar and
                        scalar.startswith('@global::') and kind and kind.type == 'identifier' and
                        projected[kind.start_byte:kind.end_byte].decode(codec).removeprefix('@') == spelling and
                        not modifiers & {'static', 'abstract', 'extern'}):
                    setters = [c for c in accessors.named_children if c.type != 'comment']
                    if (len(setters) == 1 and setters[0].type == 'accessor_declaration' and
                            any(c.type == 'set' for c in setters[0].children) and
                            not any(c.type == 'modifier' for c in setters[0].named_children)):
                        # Declaration visibility, independent of getter access.
                        # The ordinary scalar_members row remains unreadable.
                        bindings.set_only_enum_properties[key] = (
                            scalar, 'public' in modifiers, assembly_accessible(modifiers), 'protected' in modifiers)

    bindings.finalize_class_bases()
    if designer_inventory is not None:
        return designer_inventory(project, evaluated, catalog, declarations, bindings,
                                  projections, parsed_model, reference_hashes, commit, dirty)
    extension_tree = None
    for owner, spelling, location, node, projected, codec, tree in extension_declarations:
        if tree is not extension_tree:
            aliases = bindings.aliases(tree, projected, codec)
            extension_tree = tree
        extensions.add_method(owner, spelling, location, node, projected, codec, bindings, aliases)
    extension_declarations.clear()
    bindings.extension_bindings = extensions
    declared_value_names = {name for _, name in bindings.scalar_members}
    delegate_value_names = {name for (owner, name), row in bindings.scalar_members.items()
                            if row and (bindings.external_delegate_value(row[0]) or
                                        bindings.declared_source_delegate_value(row[0], owner))}
    enum_value_names = {name for members in (*bindings.enum_members.values(),
                                              *bindings.nested_enum_members.values()) for name in members}
    # The declaration prepass includes unsupported method signatures as names.
    # A qualified invocation cannot hit a source method or extension with any
    # other name. Unqualified calls can still address local functions.
    source_call_names = {name for _, name in bindings.method_returns} | set(extensions.methods)
    bindings.enable_final_type_cache()
    if external_usage is not None:
        bindings.external_source_value_names = frozenset(
            name for (_, name), row in bindings.scalar_members.items()
            if row and not row[1] and row[2] and row[0].startswith('@external::'))
        external_usage.stage('declaration_binding_prepass')

    for entry in catalog['files']:
        file = entry['file']
        path = (root / file).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Source is outside the project: ' + file)
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('Source changed: ' + file)
        sources[file] = entry['sha256']
        projected = projections.pop(file)
        cached = models.get(file, projected, release=True)
        if cached is not None:
            parsed, syntax = cached
            if parsed is None:
                parsed = parse_source(projected)
        else:
            parsed = parse_source(projected)
            syntax = analyze(projected, parsed)
        codec = syntax['encoding']
        types = []
        for d in syntax['declarations']:
            if d['kind'] in TYPE_KINDS and d['name_span']:
                key = declarations.get((file, d['name_span']['start_byte']))
                if not key:
                    raise ValueError('Unmapped type declaration: ' + file)
                types.append((d['span']['start_byte'], d['span']['end_byte'], key))
                groups[key].append((key, 'NamedType', file, *position(raw, codec, d['name_span'])))
        for d in syntax['declarations']:
            if d['kind'] not in MEMBER_KINDS or not d['name'] or not d['name_span']:
                continue
            start = d['name_span']['start_byte']
            owners = [(end - begin, key) for begin, end, key in types if begin <= start < end]
            if not owners:
                continue
            owner = min(owners)[1]
            explicit = d.get('explicit_interface')
            name = '.' + d['name'].removeprefix('@')
            if explicit:
                # Keep explicit implementations distinct from ordinary
                # members sharing the same name. Use the exact catalog
                # interface name when known; otherwise retain syntax spelling.
                qualifier = bindings.resolve((owner, explicit)) or explicit
                name = '.' + qualifier + name
            groups[owner].append((name, MEMBER_KINDS[d['kind']], file, *position(raw, codec, d['name_span'])))
            if d['kind'] == 'local_function':
                local_declarations.add((owner, file, *position(raw, codec, d['name_span'])))
            if d['kind'] in ('field', 'property') and not explicit:
                member_names.add(name[1:])

        _, tree = parsed
        aliases = bindings.aliases(tree, projected, codec)
        pending, shadows, locals_by_method = [tree.root_node], {}, {}
        top_shadows = None
        extension_scopes = {}
        owner_declarations = Counter(key for _, _, key in types)

        def extension_scope(owner, node):
            # A single declaration in this file has one namespace import
            # scope. Only split partial declarations need the AST ancestor walk.
            if owner_declarations[owner] == 1:
                key = owner, None
            else:
                scope = node
                while scope.parent and scope.type not in ('class_declaration', 'struct_declaration',
                                                           'record_declaration', 'interface_declaration'):
                    scope = scope.parent
                key = owner, scope.id
            if key not in extension_scopes:
                extension_scopes[key] = visible_namespaces(owner, tree.root_node, projected, codec,
                                                          extensions.imports, bindings, node)
            return extension_scopes[key]

        array_lambda_cache = {}
        array_callback_arguments = {}
        selector_bound = set()

        def receiver_shadows(parent, owner):
            names = possible_shadows(parent, projected, codec, ignore_receivers=True)
            declared = local_names(parent, projected, codec)
            if declared is not None:
                names.difference_update(name for name in names.copy()
                                        if name in declared_value_names and name not in declared
                                        and bindings.declared_value_member(owner, name))
            # A local-function receiver must not bypass a capture in the
            # enclosing scope. The implicit setter parameter is also a shadow.
            if parent.type == 'local_function_statement':
                outer = enclosing_shadows(parent, projected, codec)
                if outer is None:
                    return possible_shadows(parent, projected, codec, ignore_receivers=False)
                names.update(outer)
            if parent.type in ('property_declaration', 'indexer_declaration', 'event_declaration'):
                names.add('value')
            return names

        def element_target(receiver, parent, owner):
            expression = receiver.child_by_field_name('expression')
            if expression:
                closed = bindings.closed_source_generic_indexer_reference(expression, receiver, parent, owner, projected, codec, aliases)
                if closed:
                    return 'type', closed
            vector = (bindings.generic_integer_indexer_reference(receiver, parent, owner, projected, codec, aliases) or
                      bindings.source_vector_index_reference(receiver, parent, owner, projected, codec, aliases))
            if vector:
                return 'type', vector
            dictionary = dictionary_element_reference(receiver, parent, owner, projected, codec, bindings, aliases)
            if dictionary:
                return 'type', dictionary
            key = parent.id, 'receivers'
            if key not in shadows:
                shadows[key] = receiver_shadows(parent, owner)
            fallback = bindings.element_receiver(receiver, parent, owner, projected, codec, aliases, shadows[key])
            expression = receiver.child_by_field_name('expression')
            target = source_indexer_receiver(expression, parent, owner, projected, codec, bindings, aliases) if expression else None
            if target and target[1]:
                arguments = indexer_scalar_arguments(receiver, parent, owner, projected, codec, bindings, aliases)
                if arguments is None:
                    arguments = extension_indexer_concat_arguments(receiver, parent, owner, projected, codec,
                                                                    bindings, aliases, extensions,
                                                                    extension_scope(owner, receiver))
                if arguments is not None:
                    return 'source_indexer_result', (target, arguments, fallback)
            return fallback

        def top_level(node):
            while node and node.type != 'global_statement':
                node = node.parent
            return node is not None and node.parent == tree.root_node

        statements = [node for node in tree.root_node.named_children if node.type == 'global_statement'
                      and not any(c.type == 'local_function_statement' for c in node.named_children)]
        entry = source_position(raw, statements[0], codec, file) if statements else None
        if entry:
            groups.setdefault('Program', []).append(('.<top-level>', 'Method', file, entry['line'], entry['column']))
            local_declarations.add(('Program', file, entry['line'], entry['column']))

        local_pending = [tree.root_node]
        while local_pending:
            node = local_pending.pop()
            local_pending.extend(node.named_children)
            if node.type != 'local_function_statement':
                continue
            global_function = node.parent.type == 'global_statement' and top_level(node)
            if node.parent.type != 'block' and not global_function:
                continue
            name = node.child_by_field_name('name')
            owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
            synthetic_top = not owners and top_level(node)
            if synthetic_top:
                owners = [(0, 'Program')]
            if name and owners:
                at = source_position(raw, name, codec, file)
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                parameters = next((c for c in node.named_children if c.type == 'type_parameter_list'), None)
                arity = 1 + sum(c.type == ',' for c in parameters.children) if parameters else 0
                scope = tree.root_node if global_function else node.parent
                key = file, scope.start_byte, spelling
                owner = min(owners)[1]
                value = owner, file, at['line'], at['column'], arity
                local_functions[key] = value if key not in local_functions else None
                if synthetic_top:
                    groups.setdefault(owner, []).append(('.' + spelling, 'Method', file, at['line'], at['column']))
                    local_declarations.add((owner, file, at['line'], at['column']))

        anonymous_cache = {}
        while pending:
            node = pending.pop()
            pending.extend(node.named_children)
            if external_usage is not None:
                # Opt-in bounded pass only: no source V2 collection,
                # side effects, or replacement of normal source indexes.
                access_node = None
                kind = None
                if node.type == 'object_creation_expression' and external_usage.requested('.ctor','Constructor'):
                    anchors = [child for child in node.children if child.type == 'new']
                    if len(anchors) == 1:
                        context = member_context(node, types, projected, codec, bindings, aliases)
                        if context:
                            method, owner, _ = context
                            external_usage.observe(node, method, owner, raw, projected, codec,
                                                   bindings, aliases, file, anchors[0], 'Constructor')
                elif node.type == 'attribute' and external_usage.catalog.get('AttributeConstructors') is True:
                    from csharp_external_attribute_binding import member_attribute_owner
                    name = node.child_by_field_name('name')
                    context = member_attribute_owner(node, types) if name else None
                    if context:
                        declaration, owner = context
                        external_usage.observe(node, declaration, owner, raw, projected, codec,
                                               bindings, aliases, file, name, 'AttributeConstructor')
                elif node.type == 'element_access_expression' and external_usage.requested('Item','Indexer'):
                    context = member_context(node, types, projected, codec, bindings, aliases)
                    if context:
                        method, owner, _ = context
                        external_usage.observe(node, method, owner, raw, projected, codec,
                                               bindings, aliases, file, node, 'Indexer')
                elif node.type == 'invocation_expression':
                    fn = node.child_by_field_name('function')
                    if fn and fn.type == 'member_access_expression':
                        access_node, kind = fn, 'Method'
                    elif fn and fn.type == 'identifier':
                        # The inherited method binder additionally demands
                        # an explicit hierarchy and complete source shadows.
                        access_node, kind = fn, 'Method'
                elif node.type == 'member_access_expression':
                    p = node.parent
                    if not (p and p.type == 'invocation_expression' and p.child_by_field_name('function') == node):
                        access_node, kind = node, 'Property'
                elif node.type == 'identifier' and node.parent and node.parent.type in ('member_access_expression','element_access_expression') and node.parent.child_by_field_name('expression') == node:
                    # Exact unqualified inherited value as a chain receiver;
                    # binder independently proves ordinary lexical/CLR lookup.
                    from csharp_external_implicit_property import implicit_property_public_anchor
                    if implicit_property_public_anchor(node):
                        access_node, kind = node, 'Property'
                if access_node is not None:
                    name = access_node if access_node.type == 'identifier' else access_node.child_by_field_name('name')
                    if name and name.type == 'identifier':
                        spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        if external_usage.requested(spelling, kind):
                            context = member_context(node, types, projected, codec, bindings, aliases)
                            if context:
                                method, owner, _ = context
                                external_usage.observe(node, method, owner, raw, projected, codec,
                                                       bindings, aliases, file, name, kind)
                continue
            if node.type == 'assignment_expression':
                right = node.child_by_field_name('right')
                if right and right.type == 'lambda_expression':
                    context = member_context(node, types, projected, codec, bindings, aliases)
                    if context:
                        bindings.bind_external_event_lambda(node, context[0], context[1], projected, codec, aliases)
            if node.type == 'anonymous_object_creation_expression':
                context = member_context(node, types, projected, codec, bindings, aliases)
                if context:
                    parent, owner, member = context
                    shape = anonymous_shape(node, parent, owner, projected, codec, bindings, aliases,
                                            anonymous_cache, (extensions, extension_scope(owner, node)))
                    if shape:
                        synthetic, properties = shape
                        enclosing = source_position(raw, member, codec, file)
                        for spelling, _, anchor, explicit in properties:
                            at = source_position(raw, anchor, codec, file)
                            location = file, at['line'], at['column']
                            anonymous_declarations.setdefault(synthetic, {}).setdefault('.' + spelling, set()).add(location)
                            # Roslyn treats projected names as declarations,
                            # not anonymous member writes (the source read is separate).
                            if explicit:
                                anonymous_accesses.append((synthetic, '.' + spelling, owner, file, at['line'], at['column'],
                                                           enclosing['line'], enclosing['column'], 2))
                        ordered = bindings.framework_anonymous_order_read(
                            node, properties, parent, owner, projected, codec, aliases, extension_scope(owner, node))
                        if ordered:
                            spelling, anchor = ordered
                            at = source_position(raw, anchor, codec, file)
                            anonymous_accesses.append((synthetic, '.' + spelling, owner, file, at['line'], at['column'],
                                                       enclosing['line'], enclosing['column'], 1))
                        pipeline = framework_anonymous_array_pipeline(
                            node, properties, parent, owner, projected, codec, bindings, aliases,
                            (extensions, extension_scope(owner, node)))
                        if pipeline:
                            reads, predicate = pipeline
                            for spelling, _, anchor in reads:
                                at = source_position(raw, anchor, codec, file)
                                anonymous_accesses.append((synthetic, '.' + spelling, owner, file, at['line'], at['column'],
                                                           enclosing['line'], enclosing['column'], 1))
                            if predicate:
                                call, identifier, location = predicate
                                at = source_position(raw, identifier, codec, file)
                                # The expression may already have been visited.
                                # Never add a competing route at the same site.
                                if not any(row[3:6] == (file, at['line'], at['column']) for row in calls):
                                    selector_bound.add(call.id)
                                    calls.append((('verified_selector_extension', location), '.' + projected[
                                                  identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@'),
                                                  owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'],
                                                  None, 'member_access_expression', None, 0))
            if node.type in ('class_declaration', 'struct_declaration', 'record_declaration', 'interface_declaration'):
                owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
                base_list = next((c for c in node.named_children if c.type == 'base_list'), None)
                if owners:
                    owner = min(owners)[1]
                    kind = node.type.removesuffix('_declaration')
                    if any(c.type == 'modifier' and projected[c.start_byte:c.end_byte].decode(codec) == 'abstract'
                           for c in node.named_children):
                        bindings.abstract_types.add(owner)
                    if node.type == 'record_declaration' and not base_list and not any(
                            c.type == 'type_parameter_list' for c in node.named_children):
                        parameters = next((c for c in node.named_children if c.type == 'parameter_list'), None)
                        for parameter in parameters.named_children if parameters else ():
                            name = parameter.child_by_field_name('name')
                            if parameter.type != 'parameter' or not name:
                                continue
                            reference = bindings.reference(parameter.child_by_field_name('type'), owner, node,
                                                           projected, codec, aliases)
                            at = source_position(raw, name, codec, file)
                            spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                            member_names.add(spelling)
                            positional.append((owner, spelling, reference, file, at['line'], at['column']))
            if (node.type in ('field_declaration', 'property_declaration') and
                    not any(c.type == 'explicit_interface_specifier' for c in node.named_children)):
                owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
                if owners:
                    owner = min(owners)[1]
                    modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                                 for c in node.named_children if c.type == 'modifier'}
                    reference = None
                    implicit_interface_public = (node.type == 'property_declaration' and bindings.kinds.get(owner) == 'interface' and
                                                 not modifiers & {'public', 'private', 'internal', 'protected'})
                    public = public_write = 'public' in modifiers or implicit_interface_public
                    assembly_readable = assembly_writable = assembly_accessible(modifiers) or implicit_interface_public
                    protected_readable = protected_writable = 'protected' in modifiers
                    readable, writable = True, not modifiers.intersection(('readonly', 'const', 'fixed'))
                    constructor_only = (node.type == 'field_declaration' and 'readonly' in modifiers and
                                        not modifiers.intersection(('const', 'fixed')))
                    if not any(c.type == 'explicit_interface_specifier' for c in node.named_children):
                        declaration = next((c for c in node.named_children if c.type == 'variable_declaration'), None)
                        kind = declaration.child_by_field_name('type') if declaration else node.child_by_field_name('type')
                        readable = True
                        if node.type == 'property_declaration':
                            accessors = next((c for c in node.named_children if c.type == 'accessor_list'), None)
                            if accessors:
                                getter = next((c for c in accessors.named_children if c.type == 'accessor_declaration'
                                               and any(a.type == 'get' for a in c.children)), None)
                                setter = next((c for c in accessors.named_children if c.type == 'accessor_declaration'
                                               and any(a.type == 'set' for a in c.children)), None)
                                readable = getter is not None
                                public = public and readable and not any(c.type == 'modifier' for c in getter.named_children)
                                writable = setter is not None
                                constructor_only = (getter is not None and len(accessors.named_children) == 1 and
                                                    any(c.type == ';' for c in getter.children) and
                                                    not modifiers.intersection(('abstract', 'extern', 'override')) and
                                                    bindings.kinds.get(owner) in ('class', 'struct', 'record'))
                                public_write = public_write and writable and not any(c.type == 'modifier' for c in setter.named_children)
                                assembly_readable = accessor_assembly_accessible(getter, assembly_readable, projected, codec)
                                assembly_writable = accessor_assembly_accessible(setter, assembly_writable, projected, codec)
                                protected_readable = accessor_protected(getter, protected_readable, projected, codec)
                                protected_writable = accessor_protected(setter, protected_writable, projected, codec)
                            else:
                                writable = public_write = assembly_writable = False
                        if readable and 'fixed' not in modifiers:
                            reference = bindings.reference(kind, owner, node, projected, codec, aliases)
                    if node.type == 'field_declaration':
                        declaration = next((c for c in node.named_children if c.type == 'variable_declaration'), None)
                        names = [c.child_by_field_name('name') for c in declaration.named_children
                                 if c.type == 'variable_declarator'] if declaration else []
                    else:
                        names = [node.child_by_field_name('name')]
                    for name in names:
                        if name:
                            spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                            instance = (not modifiers.intersection(('static', 'const', 'fixed')) and
                                        not any(c.type == 'explicit_interface_specifier' for c in node.named_children))
                            if constructor_only:
                                constructor_only_members[(owner, spelling)] = 'static' in modifiers
                            if node.type == 'field_declaration' and 'const' in modifiers:
                                constant_fields.add((owner, spelling))
                            bindings.add_member(owner, spelling,
                                                reference, public=public,
                                                readable_instance=readable and instance,
                                                writable_instance=writable and instance,
                                                public_writable=public_write and writable and instance,
                                                static=bool(modifiers.intersection(('static', 'const'))) and not any(
                                                    c.type == 'explicit_interface_specifier' for c in node.named_children),
                                                readable=readable, writable=writable, assembly_readable=assembly_readable,
                                                assembly_writable=assembly_writable, protected_readable=protected_readable,
                                                protected_writable=protected_writable)
            if node.type == 'element_access_expression':
                receiver = node.child_by_field_name('expression')
                access = access_kind(node)
                context = member_context(node, types, projected, codec, bindings, aliases) if receiver and access else None
                if context:
                    parent, owner, member = context
                    target = source_indexer_receiver(receiver, parent, owner, projected, codec, bindings, aliases)
                    if target and target[1]:
                        if target[0] == 'closed_source':
                            from csharp_scalar_binding import closed_source_indexer_arguments
                            values = closed_source_indexer_arguments(node, parent, owner, projected, codec, bindings, aliases)
                        else:
                            values = indexer_scalar_arguments(node, parent, owner, projected, codec, bindings, aliases)
                        if values is None:
                            values = indexer_extension_scalar_arguments(node, parent, owner, projected, codec,
                                                                        bindings, aliases, extensions,
                                                                        extension_scope(owner, node))
                        if values is not None:
                            at = source_position(raw, node, codec, file)
                            enclosing = source_position(raw, member, codec, file)
                            indexer_accesses.append((target, values, owner, file, at['line'], at['column'],
                                                     enclosing['line'], enclosing['column'], access))
            if node.type == 'constructor_declaration':
                modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                             for c in node.named_children if c.type == 'modifier'}
                parameters = node.child_by_field_name('parameters')
                owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
                if owners and 'public' in modifiers and 'static' not in modifiers and parameters and not parameters.named_children:
                    bindings.public_default_constructors.add(min(owners)[1])
                if owners and 'static' not in modifiers:
                    owner = min(owners)[1]
                    name = node.child_by_field_name('name')
                    if name:
                        at = source_position(raw, name, codec, file)
                        location = owner, file, at['line'], at['column']
                        signature = scalar_signature(node, projected, codec, bindings=bindings, owner=owner, aliases=aliases)
                        # Preserve optional signatures for direct base and
                        # same-owner initializer overload selection.
                        base_signature = signature if signature is not None and not (
                            signature.params or any(signature.modes)) else None
                        derived_accessible = bool(modifiers & {'public', 'protected', 'internal'}) and (
                            'private' not in modifiers or 'protected' in modifiers)
                        base_constructors.setdefault(owner, []).append(
                            (location, base_signature, derived_accessible, parameter_range(node, allow_params=True)))
                        constructors.setdefault(owner, []).append(
                            (location, base_signature, parameter_range(node, allow_params=True)))
                        initializer = next((c for c in node.named_children if c.type == 'constructor_initializer'), None)
                        this = next((c for c in initializer.children if c.type == 'this'), None) if initializer else None
                        base = next((c for c in initializer.children if c.type == 'base'), None) if initializer else None
                        if base:
                            values = scalar_arguments(initializer, node, projected, codec, bindings, owner, aliases)
                            if values is not None:
                                position_ = source_position(raw, initializer, codec, file)
                                base_initializers.append((location, position_['line'], position_['column'], values))
                        if this:
                            values = scalar_arguments(initializer, node, projected, codec, bindings, owner, aliases)
                            result = None
                            if values is None:
                                items = next((c for c in initializer.named_children if c.type == 'argument_list'), None)
                                args = [c for c in items.named_children if c.type != 'comment'] if items else []
                                if (len(args) == 1 and args[0].type == 'argument' and not args[0].child_by_field_name('name') and
                                        not any(c.type in ('ref', 'out', 'in') for c in args[0].children)):
                                    expressions = [c for c in args[0].named_children if c.type != 'comment']
                                    if len(expressions) == 1 and expressions[0].type == 'element_access_expression':
                                        result = element_target(expressions[0], node, owner)
                            if values is not None or result:
                                # Roslyn anchors the constructor initializer at its colon.
                                position_ = source_position(raw, initializer, codec, file)
                                constructor_initializers.append((location, position_['line'], position_['column'], values, result))
            if node.type == 'method_declaration':
                name = node.child_by_field_name('name')
                if name:
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
                if name and owners:
                    at = source_position(raw, name, codec, file)
                    key = (min(owners)[1], file, at['line'], at['column'])
                    owner = min(owners)[1]
                    signature = scalar_signature(node, projected, codec, allow_generic=True, bindings=bindings,
                                                 owner=owner, aliases=aliases, allow_constraints=True)
                    all_signatures[key] = scalar_signature(node, projected, codec, allow_static=True, allow_generic=True,
                                                           bindings=bindings, owner=owner, aliases=aliases,
                                                           allow_constraints=True)
                    signatures[key] = signature
                    parameters = next((c for c in node.named_children if c.type == 'type_parameter_list'), None)
                    arity = sum(c.type == 'type_parameter' for c in parameters.named_children) if parameters else 0
                    modifiers = {projected[c.start_byte:c.end_byte].decode(codec)
                                 for c in node.named_children if c.type == 'modifier'}
                    owner = min(owners)[1]
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    parameters = node.child_by_field_name('parameters')
                    first = next((c for c in parameters.named_children if c.type == 'parameter'), None) if parameters else None
                    first_type = (all_signatures[key][0] if all_signatures[key] else
                                  bindings.value_type(first.child_by_field_name('type'), projected, codec, owner, node, aliases)
                                  if first else None)
                    implicit_interface_method = (bindings.kinds.get(owner) == 'interface' and
                        not modifiers.intersection(('public', 'private', 'protected', 'internal', 'static')) and
                        node.child_by_field_name('body') is None and
                        not any(c.type == 'explicit_interface_specifier' for c in node.named_children))
                    base_signatures[key] = signature if (modifiers.intersection(('public', 'protected'))
                                                        and 'private' not in modifiers) else None
                    method_info[key] = {
                        'implicit_interface_method': implicit_interface_method,
                        'static': 'static' in modifiers,
                        'public': 'public' in modifiers,
                        'override': 'override' in modifiers,
                        'virtual_origin': bool(modifiers & {'virtual', 'abstract'}) and 'override' not in modifiers,
                        'abstract': 'abstract' in modifiers,
                        'lexical_protected_virtual': 'protected' in modifiers and 'virtual' in modifiers and 'private' not in modifiers,
                        'lexical_private': (owner in bindings.classes and
                                            not modifiers.intersection(('public', 'protected', 'internal'))),
                        'assembly_accessible': ('public' in modifiers or
                                                'internal' in modifiers and 'private' not in modifiers),
                        'inherited': bool(modifiers.intersection(('public', 'protected', 'internal'))) and
                                     'private' not in modifiers,
                        'supported': all_signatures[key] is not None or not any(
                            c.type in ('type_parameter_constraints_clause', 'explicit_interface_specifier')
                            for c in node.named_children),
                        'arity': arity,
                        'no_implicit_inference': bool(arity and method_has_return_only_type_parameter(node, projected, codec)),
                        'parameter_range': parameter_range(node, allow_params=True),
                        'first_parameter': first_type,
                        'inference_blockers': (scalar_inference_blockers(node, projected, codec, bindings, owner)
                                               if arity and signature is None else ()),
                    }
                    if arity:
                        generic_signatures[key] = all_signatures[key]
            if node.type == 'member_binding_expression':
                name = node.child_by_field_name('name')
                condition = direct_conditional_condition(node) or ordinary_conditional_getter_condition(node)
                if name and name.type == 'identifier' and condition:
                    context = member_context(node, types, projected, codec, bindings, aliases)
                    if context:
                        parent, owner, member = context
                        call = node.parent if node.parent.type == 'invocation_expression' else None
                        if (call and call.child_by_field_name('function') == node and condition.type == 'identifier' and
                                projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@') == 'Invoke' and
                                call.parent and call.parent.type == 'conditional_access_expression' and
                                call.parent.child_by_field_name('condition') == condition):
                            event_proved = False
                            delegate_receiver = bindings.receiver(condition, parent, owner, projected, codec, aliases)
                            reference = (bindings.receiver_reference(delegate_receiver, owner)
                                         if delegate_receiver and delegate_receiver[0] == 'type' else None)
                            if not delegate_receiver:
                                value = bindings.linq_source_member_value(condition, parent, owner, projected, codec, aliases)
                                if bindings.declared_source_delegate_value(value, owner):
                                    reference = owner, value[1:]
                                elif (parent.type in ('method_declaration', 'constructor_declaration',
                                                      'property_declaration', 'indexer_declaration') and
                                      owner in bindings.classes):
                                    spelling = projected[condition.start_byte:condition.end_byte].decode(codec).removeprefix('@')
                                    event = own_delegate_events.get((owner, spelling))
                                    event_shadows = local_names(parent, projected, codec)
                                    if (event and event_shadows is not None and spelling not in event_shadows and
                                            bindings.implicit_member(condition, parent, owner, projected, codec, event_shadows)):
                                        reference = owner, event[1:]
                                        event_proved = True
                            delegate = bindings.resolve(reference)
                            proof = delegate_invoke_declarations.get(delegate)
                            if proof and (event_proved or all(value in PRIMITIVES | {'object'} for value in proof[0])):
                                values = scalar_arguments(call, parent, projected, codec, bindings, owner, aliases)
                                if values is None:
                                    values = contextual_scalar_arguments(call, parent, owner, projected, codec, bindings, aliases)
                                if (values is not None and not any(getattr(values, 'names', ())) and
                                        not any(getattr(values, 'modes', ())) and not getattr(values, 'type_arguments', ()) and
                                        all(not formal.startswith('@external::') or actual == formal
                                            for actual, formal in zip(values, proof[0])) and
                                        select_overload(values, [delegate], {delegate: proof[0]}, require_scalar=True,
                                                        bindings=bindings) == delegate):
                                    at = source_position(raw, name, codec, file)
                                    enclosing = source_position(raw, member, codec, file)
                                    delegate_invocations.append((delegate, owner, file, at['line'], at['column'],
                                                                 enclosing['line'], enclosing['column']))
                                    continue
                        if (call and call.child_by_field_name('function') == node and call.parent and
                                call.parent.type == 'conditional_access_expression' and
                                call.parent.child_by_field_name('condition') == condition and
                                argument_count(call) == 0 and not call.has_error and
                                condition.type in ('identifier', 'member_access_expression', 'element_access_expression')):
                            spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                            if spelling in extensions.methods:
                                namespaces = extension_scope(owner, call)
                                exact = bindings.external_expression_reference(condition, parent, owner, projected, codec, aliases)
                                primitive = (exact[1][1:] if exact and exact[1] in ('#object', '#string') else
                                             primitive_receiver(condition, parent, owner, projected, codec, bindings, aliases))
                                if primitive in ('object', 'string') and namespaces and extensions.cli_extension_absent(
                                        spelling, bindings, namespaces):
                                    location = extensions.resolve(spelling, primitive, 0, namespaces, [],
                                                                  bindings=bindings, require_applicable=True)
                                    if location:
                                        at = source_position(raw, name, codec, file)
                                        enclosing = source_position(raw, member, codec, file)
                                        calls.append((('verified_selector_extension', location), '.' + spelling, owner, file,
                                                      at['line'], at['column'], enclosing['line'], enclosing['column'],
                                                      None, 'conditional', None, 0))
                                        continue
                        target = conditional_source_receiver(condition, parent, owner, projected, codec, bindings, aliases)
                        if target:
                            spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                            at = source_position(raw, name, codec, file)
                            enclosing = source_position(raw, member, codec, file)
                            call = node.parent if node.parent.type == 'invocation_expression' else None
                            if call and spelling in source_call_names:
                                values = scalar_arguments(call, parent, projected, codec, bindings, owner, aliases)
                                calls.append((target, '.' + spelling, owner, file, at['line'], at['column'],
                                              enclosing['line'], enclosing['column'], values,
                                              'this' if condition.type == 'this' else 'conditional', None,
                                              argument_count(call)))
                            elif not call and spelling in member_names:
                                accesses.append((target, spelling, owner, file, at['line'], at['column'],
                                                 enclosing['line'], enclosing['column'], 1))
            if node.type == 'member_access_expression':
                receiver = node.child_by_field_name('expression')
                name = node.child_by_field_name('name')
                parent_node = node.parent
                access = access_kind(node)
                is_call = parent_node.type == 'invocation_expression' and parent_node.child_by_field_name('function') == node
                if (is_call and receiver and receiver.type in ('this', 'identifier') and name and name.type == 'identifier' and
                        (spelling := projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')) in delegate_value_names):
                    # Invoking a delegate property/field reads the value.
                    # The same spelling on an ordinary method is still an
                    # invocation only. The existing receiver and exact CLR
                    # delegate proofs must both succeed.
                    context = member_context(node, types, projected, codec, bindings, aliases)
                    if context:
                        parent, owner, member = context
                        target = bindings.qualified_source_delegate_value_receiver(receiver, spelling, parent, owner,
                                                                                   projected, codec, aliases)
                        if target:
                            at = source_position(raw, name, codec, file)
                            enclosing = source_position(raw, member, codec, file)
                            accesses.append((target, spelling, owner, file, at['line'], at['column'],
                                             enclosing['line'], enclosing['column'], 1))
                if receiver and receiver.type in ('this', 'base', 'identifier', 'member_access_expression', 'element_access_expression',
                        'invocation_expression', 'parenthesized_expression', 'cast_expression', 'member_binding_expression',
                        'alias_qualified_name', 'object_creation_expression') and name and name.type == 'identifier' and access and not is_call:
                    context = member_context(node, types, projected, codec, bindings, aliases)
                    if (not context and access == 1 and receiver.type == 'identifier' and
                            parent_node.type == 'argument' and parent_node.parent.type == 'argument_list'):
                        invocation = parent_node.parent.parent
                        if invocation and invocation.type == 'invocation_expression':
                            function = invocation.child_by_field_name('function')
                            if function and function.type == 'identifier' and projected[
                                    function.start_byte:function.end_byte].decode(codec) == 'nameof':
                                candidate = member_context(invocation, types, projected, codec, bindings, aliases)
                                if candidate:
                                    parent, owner, member = candidate
                                    target = bindings.qualified_nameof_member_receiver(node, invocation, parent, owner,
                                                                                         projected, codec, aliases)
                                    if target:
                                        at = source_position(raw, name, codec, file)
                                        enclosing = source_position(raw, member, codec, file)
                                        accesses.append((target, projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@'),
                                                         owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'], 1))
                                        continue
                    enum_candidate = (access == 1 and receiver.type in ('identifier', 'member_access_expression') and
                                      projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@') in enum_value_names)
                    deferred_constant = (deferred_string_constant_context(node, types, projected, codec, bindings, aliases)
                                         if not context and access == 1 and receiver.type == 'identifier' and
                                         parent_node.type in ('attribute_argument', 'assignment_expression') and
                                         projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@') in declared_value_names
                                         else None)
                    attribute = not context and enum_candidate
                    field_context = ((dictionary_enum_key_member_context(node, types, projected, codec, bindings, aliases)
                                      if enum_candidate else None) or enum_static_field_context(node, types, projected, codec)
                                     if not context and access == 1 and (enum_candidate or
                                         receiver.type == 'identifier' and projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@') in member_names)
                                     else None)
                    qualified_field = (qualified_static_field_context(node, types, projected, codec)
                                       if not context and not field_context and access == 1 and
                                       receiver.type == 'member_access_expression' else None)
                    if field_context:
                        context = field_context
                    elif qualified_field:
                        context = qualified_field
                        attribute = False
                    elif attribute:
                        context = enum_attribute_context(node, types)
                    if not context and deferred_constant:
                        parent, owner, member, target = deferred_constant
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        accesses.append((target, projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@'),
                                         owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'], 1))
                        continue
                    if context:
                        parent, owner, member = context
                        absolute_owner = bindings.absolute_static_member_owner(receiver, name, owner, projected, codec)
                        relative_owner = (bindings.relative_static_member_owner(node, parent, owner, projected, codec, aliases)
                                          if receiver.type == 'member_access_expression' else None)
                        if qualified_field and not relative_owner:
                            continue
                        if receiver.type == 'alias_qualified_name' and not absolute_owner:
                            continue
                        enum = (bindings.source_enum_key_reference(node, parent, owner, projected, codec, aliases)
                                if enum_candidate else None)
                        nested_enum = ((bindings.nested_source_enum_constant(node, parent, owner, projected, codec, aliases) or
                                        bindings.qualified_source_enum_constant(node, parent, owner, projected, codec, aliases) or
                                        (bindings.own_property_enum_attribute_constant(node, parent, owner, projected, codec, aliases)
                                         if attribute else None) or
                                        bindings.inherited_same_name_enum_constant(node, parent, owner, projected, codec, aliases) or
                                        bindings.same_name_enum_parameter_constant(node, parent, owner, projected, codec, aliases) or
                                        bindings.same_name_set_only_enum_constant(node, parent, owner, projected, codec, aliases) or
                                        bindings.static_field_enum_constant(node, parent, owner, projected, codec, aliases))
                                       if enum_candidate and not enum else None)
                        static_field_owner = (bindings.static_field_source_member_owner(node, parent, owner, projected, codec, aliases)
                                              if field_context and not enum and not nested_enum else None)
                        if (attribute or field_context) and not enum and not nested_enum and not static_field_owner and not absolute_owner:
                            # Do not reinterpret an unproved initializer or
                            # attribute constant as an ordinary body access.
                            if deferred_constant:
                                parent, owner, member, target = deferred_constant
                                at = source_position(raw, name, codec, file)
                                enclosing = source_position(raw, member, codec, file)
                                accesses.append((target, projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@'),
                                                 owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'], 1))
                            continue
                        if absolute_owner or static_field_owner:
                            target = ('static_field_constant', absolute_owner or static_field_owner)
                        elif nested_enum:
                            target = ('nested_enum_constant', nested_enum)
                        elif enum:
                            spelling = projected[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
                            target = ('static_qualifier', (owner, spelling, (owner, enum), None, None, ()))
                        elif receiver.type in ('this', 'base'):
                            target = ('owner' if receiver.type == 'this' else 'base', owner)
                        elif receiver.type == 'element_access_expression':
                            target = element_target(receiver, parent, owner)
                        elif receiver.type == 'invocation_expression':
                            result = bindings.linq_element_result(receiver, parent, owner, projected, codec, aliases)
                            if result and bindings.resolve(result):
                                target = 'type', result
                            else:
                                fallback = static_result_candidate(receiver, parent, owner, projected, codec, bindings, aliases)
                                function = receiver.child_by_field_name('function')
                                called = (function.child_by_field_name('name')
                                          if function and function.type == 'member_access_expression' else function)
                                if called and called.type == 'identifier':
                                    at = source_position(raw, called, codec, file)
                                    target = ('bound_call_result', ((owner, file, at['line'], at['column']), fallback))
                                else:
                                    target = fallback
                        elif conditional_member_chain(receiver):
                            target = conditional_source_receiver(receiver, parent, owner, projected, codec, bindings, aliases)
                        elif receiver.type == 'member_access_expression':
                            key = parent.id, 'member_chain'
                            if key not in shadows:
                                names = receiver_shadows(parent, owner)
                                if parent.type in ('property_declaration', 'indexer_declaration', 'event_declaration'):
                                    names.add('value')
                                if parent.type == 'local_function_statement':
                                    outer = enclosing_shadows(parent, projected, codec)
                                    if outer is None:
                                        continue
                                    names.update(outer)
                                shadows[key] = names
                            target = bindings.chain_receiver(receiver, parent, owner, projected, codec, aliases, shadows[key])
                            root_node, chain = receiver, []
                            while root_node and root_node.type == 'member_access_expression':
                                part = root_node.child_by_field_name('name')
                                if not part or part.type != 'identifier':
                                    break
                                chain.append(projected[part.start_byte:part.end_byte].decode(codec).removeprefix('@'))
                                root_node = root_node.child_by_field_name('expression')
                            if root_node and root_node.type == 'element_access_expression':
                                element_root = element_target(root_node, parent, owner)
                                if element_root and chain:
                                    target = ('chain', (element_root, tuple(reversed(chain)), owner))
                            if root_node and root_node.type == 'identifier':
                                spelling = projected[root_node.start_byte:root_node.end_byte].decode(codec).removeprefix('@')
                                scoped = anonymous_shadows(root_node, parent, projected, codec)
                                reference = bindings.reference(receiver, owner, parent, projected, codec, aliases)
                                root_reference = bindings.reference(root_node, owner, parent, projected, codec, aliases)
                                if ((reference or root_reference) and scoped is not None and
                                        spelling not in shadows[key] and spelling not in scoped):
                                    target = ('static_qualifier', (owner, spelling, reference, target,
                                                                   root_reference, tuple(reversed(chain))))
                            # A direct KeyValuePair or IEnumerator getter
                            # can carry a closed source slot across CLI metadata;
                            # the ordinary source-only chain cannot resolve it.
                            pair_name = receiver.child_by_field_name('name')
                            if (pair_name and pair_name.type == 'identifier' and
                                    projected[pair_name.start_byte:pair_name.end_byte].decode(codec).removeprefix('@') in ('Key', 'Value', 'Current')):
                                pair_target = bindings.receiver(receiver, parent, owner, projected, codec, aliases)
                                if (pair_target and pair_target[0] == 'type' and
                                        pair_target[1][1].startswith('global::') and bindings.resolve(pair_target[1])):
                                    target = pair_target
                        else:
                            target = bindings.receiver(receiver, parent, owner, projected, codec, aliases,
                                                       allow_source_catch_member=True)
                            if (receiver.type == 'identifier' and parent.type == 'method_declaration' and
                                    not any(c.type == 'type_parameter_list' for c in parent.named_children) and
                                    target and target[0] == 'type' and target[1][0] == owner and
                                    target[1][1].startswith('!') and owner not in bindings.base_types and
                                    owner not in bindings.incomplete_type_bases):
                                # Reuse the exact effective class constraint
                                # already recorded for C<T> where T:C<T>.
                                # Only an own nonstatic declared value in
                                # this lexical class is admitted; ordinary
                                # instance accessibility checks run below.
                                slot = target[1][1][1:]
                                bound = bindings.recursive_class_constraints.get((owner,slot))
                                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                                value = bindings.scalar_members.get((owner,spelling))
                                if bound and bindings.resolve(bound) == owner and value and not value[1]:
                                    target = ('type',bound)
                            if not target:
                                key = parent.id, 'member_chain'
                                if key not in shadows:
                                    names = receiver_shadows(parent, owner)
                                    if parent.type in ('property_declaration', 'indexer_declaration', 'event_declaration'):
                                        names.add('value')
                                    if parent.type == 'local_function_statement':
                                        outer = enclosing_shadows(parent, projected, codec)
                                        if outer is None:
                                            continue
                                        names.update(outer)
                                    shadows[key] = names
                                target = bindings.implicit_member(receiver, parent, owner, projected, codec, shadows[key])
                                if not target and receiver.type == 'identifier' and static_scope(parent, projected, codec):
                                    value = bindings.linq_source_member_value(receiver, parent, owner, projected, codec, aliases)
                                    if value and value.startswith('@global::') and bindings.resolve((owner, value[1:])):
                                        # Retain the exact own static value as
                                        # fallback when the simple name also
                                        # denotes a source type.
                                        target = 'type', (owner, value[1:])
                                if receiver.type == 'identifier':
                                    spelling = projected[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
                                    scoped = anonymous_shadows(receiver, parent, projected, codec)
                                    reference = bindings.reference(receiver, owner, parent, projected, codec, aliases)
                                    if reference and scoped is not None and spelling not in scoped:
                                        if (spelling not in shadows[key] or
                                                access == 1 and spelling in bindings.simple_type_names and
                                                disjoint_local_shadow(parent, receiver, spelling, projected, codec) and
                                                bindings.static_source_member_value(node, parent, owner, projected, codec, aliases) is not None) or (
                                                not target and spelling in bindings.simple_type_names and
                                                static_type_position_only_shadow(parent, receiver, spelling, projected, codec,
                                                                                 bindings, owner, aliases, reference)):
                                            # Only the already-proved readable source static member
                                            # can bypass a whole-body shadow, and only when the
                                            # actual lexical local declaration is disjoint.
                                            target = ('static_qualifier', (owner, spelling, reference, target, None, ()))
                        if not target and receiver.type in ('identifier', 'member_access_expression'):
                            nominal = bindings.linq_source_member_value(receiver, parent, owner, projected, codec, aliases)
                            if nominal and nominal.startswith('@global::') and bindings.resolve((owner, nominal[1:])):
                                target = 'type', (owner, nominal[1:])
                        if ((not target or target[0] == 'call_result' and not bindings.receiver_reference(target,owner)) and
                                receiver.type == 'identifier' and
                                projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@') in member_names):
                            # Only an already-bound call determines the type
                            # of this implicit local. No name/count fallback.
                            called = bindings.local_bound_call_initializer(receiver, parent, projected, codec, aliases)
                            if called:
                                at = source_position(raw, called, codec, file)
                                target = ('bound_local_call_result', ((owner, file, at['line'], at['column']), target))
                        if relative_owner:
                            declaring, qualifier = relative_owner
                            target = ('relative_static_qualifier', (owner, qualifier, declaring, target if not qualified_field else None))
                        if target:
                            at = source_position(raw, name, codec, file)
                            enclosing = source_position(raw, member, codec, file)
                            if receiver.type == 'this' and direct_constructor_assignment(node, parent) and not static_scope(parent, projected, codec):
                                constructor_assignments[(owner, file, at['line'], at['column'])] = False
                            accesses.append((target, projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@'),
                                          owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'], access))
            if node.type == 'identifier':
                spelling = projected[node.start_byte:node.end_byte].decode(codec).removeprefix('@')
                parent_node = node.parent
                if spelling in enum_value_names and parent_node.type in ('binary_expression', 'parenthesized_expression', 'enum_member_declaration'):
                    init = enum_initializer_member_context(node, types, projected, codec, bindings)
                    if init:
                        enum_owner, member = init
                        at = source_position(raw, node, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        accesses.append((('nested_enum_constant', enum_owner), spelling, enum_owner,
                                         file, at['line'], at['column'], enclosing['line'], enclosing['column'], 1))
                        continue
                if spelling in member_names and parent_node.type == 'argument':
                    context = dictionary_nameof_member_context(node, types, projected, codec, bindings, aliases)
                    if context:
                        parent, owner, member = context
                        at = source_position(raw, node, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        # nameof references a member symbol without evaluating
                        # an instance, including instance members in static fields.
                        accesses.append((('unqualified', (owner, False, None, ())), spelling, owner,
                                         file, at['line'], at['column'], enclosing['line'], enclosing['column'], 1))
                        continue
                if (spelling in member_names and parent_node.type == 'assignment_expression' and
                        parent_node.child_by_field_name('left') == node and
                        parent_node.parent.type == 'initializer_expression'):
                    initializer = parent_node.parent
                    creation = initializer.parent
                    # An object-initializer member belongs to the explicit new
                    # object's type, not the enclosing instance or lexical local.
                    # A direct nested initializer reads the existing member;
                    # an ordinary assignment writes it. Target-typed new and
                    # deeper nesting need separate proof, never implicit this.
                    right = parent_node.child_by_field_name('right')
                    if creation.type == 'object_creation_expression' and access_kind(node) == 2 and right is not None:
                        context = member_context(creation, types, projected, codec, bindings, aliases)
                        if context:
                            parent, owner, member = context
                            reference = bindings.reference(creation.child_by_field_name('type'), owner,
                                                           parent, projected, codec, aliases)
                            if reference:
                                at = source_position(raw, node, codec, file)
                                enclosing = source_position(raw, member, codec, file)
                                accesses.append((('type', reference), spelling, owner, file, at['line'],
                                                 at['column'], enclosing['line'], enclosing['column'],
                                                 1 if right.type == 'initializer_expression' else 2))
                    continue
                expression_roles = ('argument', 'assignment_expression', 'binary_expression', 'prefix_unary_expression',
                                    'postfix_unary_expression', 'return_statement', 'arrow_expression_clause',
                                    'parenthesized_expression', 'conditional_expression', 'variable_declarator',
                                    'element_access_expression', 'throw_statement', 'checked_expression', 'cast_expression',
                                    'interpolation', 'initializer_expression')
                # A bare member used as a condition/governing expression has
                # no intervening expression node. Accept only the operand role,
                # never loop declarations, case patterns or statement bodies.
                control_operand = (
                    parent_node.type in ('if_statement', 'while_statement', 'do_statement', 'for_statement') and
                    parent_node.child_by_field_name('condition') == node or
                    parent_node.type == 'switch_statement' and parent_node.child_by_field_name('value') == node or
                    parent_node.type == 'foreach_statement' and parent_node.child_by_field_name('right') == node or
                    parent_node.type == 'is_pattern_expression' and parent_node.child_by_field_name('expression') == node or
                    parent_node.type in ('is_expression', 'as_expression') and parent_node.child_by_field_name('left') == node or
                    parent_node.type == 'lambda_expression' and parent_node.child_by_field_name('body') == node or
                    parent_node.type in ('lock_statement', 'switch_expression') and
                    next((c for c in parent_node.named_children if c.type != 'comment'), None) == node or
                    parent_node.type == 'conditional_access_expression' and parent_node.child_by_field_name('condition') == node)
                # Direct array size or awaited expression is an ordinary read.
                # Restrict array rank to named expression children, never the
                # array element type, and await to its unique value operand.
                direct_value_operand = (parent_node.type == 'array_rank_specifier' and
                    parent_node.parent.type == 'array_type' and node in parent_node.named_children or
                    parent_node.type == 'await_expression' and
                    [c for c in parent_node.named_children if c.type != 'comment'] == [node])
                # A bare switch case constant is a value reference only
                # when the final lookup proves an actual const field. Do
                # not reinterpret a type pattern or a scoped local constant.
                constant_case = (parent_node.type == 'constant_pattern' and
                    parent_node.parent.type == 'switch_section' and parent_node.named_children == [node] and
                    spelling not in bindings.simple_type_names and spelling not in external_simple_names)
                delegate_operand = (spelling in delegate_value_names and parent_node.type == 'invocation_expression' and
                                    parent_node.child_by_field_name('function') == node)
                role = (parent_node.type in expression_roles or control_operand or direct_value_operand or delegate_operand or constant_case or
                        parent_node.type == 'property_declaration' and parent_node.child_by_field_name('value') == node or
                        parent_node.type == 'member_access_expression' and
                        parent_node.child_by_field_name('expression') == node)
                if (spelling in member_names and role and parent_node.child_by_field_name('name') != node and
                        parent_node.child_by_field_name('type') != node and (access := access_kind(node))):
                    context = member_context(node, types, projected, codec, bindings, aliases)
                    if not context and access == 1 and parent_node.type == 'element_access_expression':
                        context = static_array_selector_field_context(node,types,projected,codec,bindings)
                    if (not context and access == 1 and spelling in bindings.simple_type_names and
                            parent_node.type == 'member_access_expression' and
                            parent_node.child_by_field_name('expression') == node and
                            parent_node.parent.type == 'anonymous_object_creation_expression'):
                        # A direct explicit anonymous property value contains
                        # an ordinary member receiver, not a projected name.
                        # Keep the broad identifier-context guard intact and
                        # admit only a proven own same-name source instance
                        # value. Final lookup still checks lexical shadows,
                        # type identity and the accessed instance member.
                        entries = anonymous_properties_syntax(parent_node.parent, projected, codec)
                        if entries and any(value == parent_node and explicit for _, _, value, explicit in entries):
                            candidate = member_context(parent_node, types, projected, codec, bindings, aliases)
                            if candidate:
                                parent, owner, _ = candidate
                                row = bindings.scalar_members.get((owner, spelling))
                                reference = bindings.reference(node, owner, parent, projected, codec, aliases)
                                value = row[0] if row and not row[1] and row[2] else None
                                target = bindings.resolve((owner, value[1:])) if value and value.startswith('@global::') else None
                                if (target in bindings.classes and not bindings.type_parameters.get(target) and
                                        '<' not in value and target == bindings.resolve(reference)):
                                    context = candidate
                    if not context and access == 1 and parent_node.type == 'argument':
                        static_tuple = static_tuple_initializer_member_context(node, types, projected, codec,
                                                                                bindings, aliases)
                        if static_tuple:
                            parent, owner, member = static_tuple
                            at = source_position(raw, node, codec, file)
                            enclosing = source_position(raw, member, codec, file)
                            accesses.append((('static_field_constant', owner), spelling, owner, file, at['line'],
                                             at['column'], enclosing['line'], enclosing['column'], 1))
                            continue
                    nameof_operand = False
                    if not context and parent_node.type == 'argument':
                        argument_list = parent_node.parent
                        invocation = argument_list.parent if argument_list and argument_list.type == 'argument_list' else None
                        if invocation and invocation.type == 'invocation_expression':
                            candidate = member_context(invocation, types, projected, codec, bindings, aliases)
                            if candidate and bindings.simple_nameof_operand(
                                    invocation, candidate[0], candidate[1], projected, codec) == node:
                                context, nameof_operand = candidate, True
                    if context:
                        parent, owner, member = context
                        if delegate_operand and not bindings.source_delegate_value_read(owner, spelling, static_scope(parent, projected, codec)):
                            # An ordinary method identifier is not a data
                            # reference; only an exact delegate value is read.
                            continue
                        if parent.id not in locals_by_method:
                            names = local_names(parent, projected, codec)
                            if names is not None and parent.type == 'local_function_statement':
                                outer = enclosing_shadows(parent, projected, codec)
                                names = names | outer if outer is not None else None
                            if names is not None and (parent.type == 'event_declaration' or
                                    parent.type in ('property_declaration', 'indexer_declaration') and not static_scope(parent, projected, codec)):
                                names.add('value')
                            locals_by_method[parent.id] = names
                        names = locals_by_method[parent.id]
                        scoped = anonymous_shadows(node, parent, projected, codec)
                        if (names is not None and scoped is not None and spelling not in scoped and
                                (spelling not in names or parent.type != 'local_function_statement' and
                                 not (parent.type in ('property_declaration', 'indexer_declaration', 'event_declaration') and spelling == 'value') and
                                 disjoint_local_shadow(parent, node, spelling, projected, codec) or
                                 access == 1 and bindings.initial_query_source_implicit_member(node, parent, owner, projected, codec)) and
                                owner in bindings.kinds):
                            at = source_position(raw, node, codec, file)
                            enclosing = source_position(raw, member, codec, file)
                            qualifier = None
                            if (parent_node.type == 'member_access_expression' and
                                    (spelling in bindings.simple_type_names or spelling in external_simple_names)):
                                part = parent_node.child_by_field_name('name')
                                called = (parent_node.parent.type == 'invocation_expression' and
                                          parent_node.parent.child_by_field_name('function') == parent_node)
                                call_count = (argument_count(parent_node.parent)
                                              if called and part and part.type == 'identifier' else None)
                                if called and part and part.type == 'generic_name':
                                    part = next((c for c in part.named_children if c.type == 'identifier'), None)
                                if part and part.type == 'identifier':
                                    location = source_position(raw, part, codec, file)
                                    qualifier_name = projected[part.start_byte:part.end_byte].decode(codec).removeprefix('@')
                                    point_argument = (bindings.point_to_client_argument(parent_node.parent, parent, owner, projected, codec, aliases)
                                                      if called and call_count == 1 and qualifier_name == 'PointToClient' else None)
                                    scalar_call_arguments = None
                                    if called and call_count == 8 and qualifier_name == 'Show':
                                        scalar_call_arguments = bindings.rectangle_show_arguments(
                                            parent_node.parent, parent, owner, projected, codec, aliases)
                                    if called and call_count == 1 and qualifier_name == 'ToString':
                                        scalar_call_arguments = (scalar_arguments(parent_node.parent, parent, projected, codec,
                                                                                  bindings, owner, aliases) or
                                                                 contextual_scalar_arguments(parent_node.parent, parent, owner,
                                                                                             projected, codec, bindings, aliases))
                                    if called and call_count == 1 and qualifier_name in ('IsInstanceOfType', 'GetProperties'):
                                        args = parent_node.parent.child_by_field_name('arguments')
                                        rows = [c for c in args.named_children if c.type != 'comment'] if args else []
                                        if (len(rows) == 1 and rows[0].type == 'argument' and
                                                not rows[0].child_by_field_name('name') and
                                                len([c for c in rows[0].children if c.type != 'comment']) == 1 and
                                                not parent_node.parent.has_error and
                                                bindings.same_external_nominal_type(
                                                    (owner, 'external::System.Type'),
                                                    bindings.reference(node, owner, parent, projected, codec, aliases))):
                                            # This token proves syntax only, never an argument type.
                                            scalar_call_arguments = ('ordinary-one-argument',)
                                    qualifier = (qualifier_name, called, location['line'], location['column'],
                                                 bindings.reference(node, owner, parent, projected, codec, aliases), call_count,
                                                 point_argument, scalar_call_arguments)
                                else:
                                    qualifier = (None, False, 0, 0, None, None, None, None)
                            elif parent_node.type == 'member_access_expression':
                                qualifier = (None, False, 0, 0, None, None, None, None)
                            imports = bindings.static_imports(parent)
                            if constant_case:
                                constant_case_sites.add((owner, file, at['line'], at['column']))
                            if direct_constructor_assignment(node, parent):
                                constructor_assignments[(owner, file, at['line'], at['column'])] = static_scope(parent, projected, codec)
                            accesses.append((('unqualified', (owner, False if nameof_operand else static_scope(parent, projected, codec), qualifier, imports)),
                                             spelling, owner, file, at['line'], at['column'],
                                             enclosing['line'], enclosing['column'], access))
            if node.type != 'invocation_expression' or node.id in selector_bound:
                continue
            function = node.child_by_field_name('function')
            if not function or function.type not in ('identifier', 'generic_name', 'member_access_expression'):
                continue
            receiver = function.child_by_field_name('expression') if function.type == 'member_access_expression' else None
            name = function.child_by_field_name('name') if receiver else function
            arity = None
            if name and name.type == 'generic_name':
                arguments = next((c for c in name.named_children if c.type == 'type_argument_list'), None)
                arity = 1 + sum(c.type == ',' for c in arguments.children) if arguments else None
                name = next((c for c in name.named_children if c.type == 'identifier'), None)
            if not name or name.type != 'identifier' or receiver and receiver.type not in (
                    'this', 'base', 'identifier', 'member_access_expression', 'alias_qualified_name',
                    'element_access_expression', 'invocation_expression', 'object_creation_expression',
                    'anonymous_object_creation_expression', 'array_creation_expression', 'implicit_array_creation_expression',
                    'typeof_expression', 'parenthesized_expression', 'cast_expression', 'string_literal', 'verbatim_string_literal',
                    'raw_string_literal', 'interpolated_string_expression', 'integer_literal', 'real_literal',
                    'boolean_literal', 'character_literal'):
                continue
            if receiver is not None and projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@') not in source_call_names:
                # Normal source V2 intentionally skips external-only call
                # names. When explicitly requested, keep a lexical direct
                # value receiver hint here using the existing binding proof;
                # no source invocation rows or second AST pass are added.
                if hint_calls is not None and receiver.type=='identifier' and arity is None and not node.has_error:
                    from csharp_external_receiver_hints import receiver_request
                    context=member_context(node,types,projected,codec,bindings,aliases)
                    if context:
                        method,owner,_=context
                        route=bindings.receiver(receiver,method,owner,projected,codec,aliases)
                        spelling=projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        request=receiver_request(bindings,route,owner,spelling)
                        if request:
                            at=source_position(raw,name,codec,file)
                            hint_calls.append((request,file,at['line'],at['column']))
                continue
            parent = node.parent
            while parent and parent.type not in ('method_declaration', 'constructor_declaration',
                    'local_function_statement', 'property_declaration', 'indexer_declaration', 'accessor_declaration',
                    'operator_declaration', 'global_statement'):
                if (parent.type == 'variable_declarator' and parent.parent.type == 'variable_declaration' and
                        parent.parent.parent.type == 'field_declaration'):
                    break
                parent = parent.parent
            if parent and parent.type in ('property_declaration', 'indexer_declaration', 'accessor_declaration', 'variable_declarator'):
                context = member_context(node, types, projected, codec, bindings, aliases)
                if not context:
                    continue
                parent = context[0]
            if parent and parent.type == 'global_statement' and top_level(parent) and entry:
                if receiver and receiver.type not in ('identifier', 'alias_qualified_name'):
                    continue
                member = None
            else:
                member = member_name_node(parent)
            field_initializer = bool(parent and parent.type == 'variable_declarator')
            if not parent or parent.type not in ('method_declaration', 'constructor_declaration',
                                                 'local_function_statement', 'property_declaration', 'indexer_declaration',
                                                 'operator_declaration', 'variable_declarator'):
                if not (parent and parent.type == 'global_statement' and top_level(parent) and entry):
                    continue
            owners = [(end - begin, key) for begin, end, key in types if begin <= node.start_byte < end]
            if not owners and top_level(node):
                owners = [(0, 'Program')]
            if (not member and parent.type != 'global_statement') or not owners:
                continue
            owner = min(owners)[1]
            if parent.type == 'operator_declaration':
                values = operator_parameter_call_arguments(node, parent, owner, projected, codec, bindings, aliases) if arity is None else None
                if values is not None:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_operator_parameter_call', owner), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'],
                                  values, 'operator_parameter', None, len(values)))
                continue
            if (arity is None and receiver is not None and member and not field_initializer and
                    receiver.type == 'invocation_expression' and not node.has_error):
                producer = receiver.child_by_field_name('function')
                called = (producer.child_by_field_name('name')
                          if producer and producer.type == 'member_access_expression' else producer)
                if (called and called.type == 'identifier' and
                        projected[called.start_byte:called.end_byte].decode(codec).removeprefix('@') in source_call_names):
                    values = deferred_result_arguments(node,parent,owner,projected,codec,bindings,aliases)
                    if values is not None:
                        producer_at = source_position(raw, called, codec, file)
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        target = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        deferred_result_consumers.append(((owner,file,producer_at['line'],producer_at['column']),
                           target, values, extension_scope(owner,node), (owner,file,at['line'],at['column']),
                           (owner,file,enclosing['line'],enclosing['column'])))
            if (arity is not None and receiver is not None and receiver.type == 'member_access_expression' and
                    member and not field_initializer and argument_count(node) == 0 and not node.has_error):
                # The string property's receiver may be an implicit local
                # initialized by an overloaded source call. Save its exact
                # initializer site; don't infer the producer from its name.
                instance = receiver.child_by_field_name('expression')
                getter = receiver.child_by_field_name('name')
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                namespaces = extension_scope(owner,node)
                if (instance and instance.type == 'identifier' and getter and getter.type == 'identifier' and
                        spelling in extensions.methods and namespaces and not extensions.static_import and
                        extensions.global_scope_complete and bindings.source_extension_inventory_complete and
                        extensions.cli_extension_absent(spelling,bindings,namespaces)):
                    called = bindings.local_bound_call_initializer(instance,parent,projected,codec,aliases)
                    values = scalar_arguments(node,parent,projected,codec,bindings,owner,aliases)
                    if (called and values is not None and not values and len(getattr(values,'type_arguments',())) == arity and
                            all(bindings.exact_closed_nominal_slot(owner,v[1:]) for v in values.type_arguments
                                if v.startswith('@')) and all(v.startswith('@') or v in PRIMITIVES for v in values.type_arguments)):
                        producer = source_position(raw,called,codec,file)
                        at = source_position(raw,name,codec,file)
                        enclosing = source_position(raw,member,codec,file)
                        deferred_local_scalar_extensions.append(((owner,file,producer['line'],producer['column']),
                            projected[getter.start_byte:getter.end_byte].decode(codec).removeprefix('@'),
                            spelling,values,namespaces,(owner,file,at['line'],at['column']),
                            (owner,file,enclosing['line'],enclosing['column'])))
            if (arity is None and receiver is not None and receiver.type == 'identifier' and member and
                    not field_initializer and argument_count(node)==1 and not node.has_error):
                args = node.child_by_field_name('arguments')
                rows = [c for c in args.named_children if c.type!='comment'] if args else []
                parts = [c for c in rows[0].children if c.type!='comment'] if len(rows)==1 and rows[0].type=='argument' else []
                if len(parts)==1 and parts[0].type=='identifier' and receiver != parts[0]:
                    # Two dominating implicit locals can independently
                    # inherit one already selected source declaration's exact
                    # CLR result. Save producer sites, never guess by name.
                    target = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    namespaces = extension_scope(owner,node)
                    if (target in extensions.methods and namespaces and not extensions.static_import and
                            extensions.global_scope_complete and bindings.source_extension_inventory_complete and
                            extensions.cli_extension_absent(target,bindings,namespaces)):
                        called = bindings.local_bound_call_initializer(receiver,parent,projected,codec,aliases)
                        argument_call = bindings.local_bound_call_initializer(parts[0],parent,projected,codec,aliases)
                        if (called and argument_call and called != argument_call and
                                projected[called.start_byte:called.end_byte] == projected[argument_call.start_byte:argument_call.end_byte] and
                                projected[called.start_byte:called.end_byte].decode(codec).removeprefix('@') in source_call_names):
                            root_at = source_position(raw,called,codec,file)
                            arg_at = source_position(raw,argument_call,codec,file)
                            at = source_position(raw,name,codec,file)
                            enclosing = source_position(raw,member,codec,file)
                            deferred_local_external_pairs.append(((owner,file,root_at['line'],root_at['column']),
                                (owner,file,arg_at['line'],arg_at['column']),target,namespaces,
                                (owner,file,at['line'],at['column']),(owner,file,enclosing['line'],enclosing['column'])))
                if len(parts)==1 and parts[0].type=='invocation_expression':
                    called = bindings.local_bound_call_initializer(receiver,parent,projected,codec,aliases)
                    function = parts[0].child_by_field_name('function')
                    argument_call = (function.child_by_field_name('name')
                                     if function and function.type=='member_access_expression' else function)
                    if called and argument_call and argument_call.type=='identifier':
                        root_at = source_position(raw,called,codec,file)
                        arg_at = source_position(raw,argument_call,codec,file)
                        at = source_position(raw,name,codec,file)
                        enclosing = source_position(raw,member,codec,file)
                        target = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        deferred_local_result_arguments.append(((owner,file,root_at['line'],root_at['column']),
                            (owner,file,arg_at['line'],arg_at['column']),target,
                            (owner,file,at['line'],at['column']),(owner,file,enclosing['line'],enclosing['column'])))
            if receiver is None and arity is not None and not field_initializer and bindings.nested_open_generic_call_definition(
                    node, parent, owner, projected, codec, aliases):
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                at = source_position(raw, name, codec, file)
                enclosing = source_position(raw, member, codec, file)
                calls.append((('verified_nested_open_call', owner), '.' + spelling, owner, file,
                              at['line'], at['column'], enclosing['line'], enclosing['column'],
                              None, 'unqualified', arity, argument_count(node)))
                continue
            if receiver is not None and arity is None and not field_initializer and projected[name.start_byte:name.end_byte].decode(codec) == 'ForEach':
                list_action = bindings.concrete_list_property_action_parameter(node, parent, owner, projected, codec, aliases)
                if list_action:
                    expression, parameter, reference = list_action
                    bindings.contextual_parameters[expression.id] = parameter, reference
                    # The exact external instance method wins over every
                    # source extension; there is no source invocation edge.
                    continue
            source_action = (receiver is not None and arity is None and not field_initializer and
                             bindings.contextual_source_action(node, parent, owner, projected, codec, aliases))
            if source_action:
                declaring, actual_reference = source_action
                action_name = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                if bindings.constructed_external_class_name_absent(bindings.bases.get(declaring), action_name):
                    enclosing = source_position(raw, member, codec, file)
                    at = source_position(raw, name, codec, file)
                    calls.append((('verified_source_action', (declaring, actual_reference)), '.' + action_name, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'],
                                  None, receiver.type, None, 1))
                    continue
            forwarded = bindings.proven_source_slot_callback_calls.get(node.id)
            if forwarded and receiver and name and name.type == 'identifier' and arity is None and not field_initializer:
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                at = source_position(raw, name, codec, file)
                enclosing = source_position(raw, member, codec, file)
                calls.append((('verified_source_slot_callback', forwarded), '.' + spelling, owner, file,
                              at['line'], at['column'], enclosing['line'], enclosing['column'],
                              None, receiver.type, None, argument_count(node)))
                continue
            if receiver and receiver.type == 'this' and arity is None and not field_initializer and not source_action:
                selected = (extensions.source_this_external_zero_call(node, parent, owner, projected, codec, bindings,
                                                                      aliases, extension_scope(owner, node)) or
                            extensions.source_this_action_block_call(node, parent, owner, projected, codec, bindings,
                                                                     aliases, extension_scope(owner, node)) or
                            (extensions.source_this_named_action_assignment_call(node, parent, owner, projected, codec,
                                                                                bindings, aliases, extension_scope(owner, node))
                             if argument_count(node) == 4 else None) or
                            extensions.source_this_func_getter_call(node, parent, owner, projected, codec, bindings,
                                                                    aliases, extension_scope(owner, node)))
                if selected:
                    enclosing = source_position(raw, member, codec, file)
                    at = source_position(raw, name, codec, file)
                    selector_bound.add(node.id)
                    calls.append((('verified_selector_extension', selected[0][2]), '.' + projected[
                                  name.start_byte:name.end_byte].decode(codec).removeprefix('@'), owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'],
                                  None, receiver.type, None, argument_count(node)))
                    continue
            typeof_object = (extensions.typeof_object_zero_call(node, receiver, parent, owner, projected,
                             codec, bindings, aliases, extension_scope(owner, node))
                             if receiver and not source_action and arity is None and not field_initializer and receiver.type == 'typeof_expression' else None)
            if typeof_object:
                at = source_position(raw, name, codec, file)
                enclosing = source_position(raw, member, codec, file)
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                calls.append((('verified_selector_extension', typeof_object), '.' + spelling, owner, file,
                              at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                              receiver.type, None, 0))
                continue
            if receiver and receiver.type == 'typeof_expression':
                continue
            if not source_action and receiver and receiver.type in (
                    'identifier', 'member_access_expression', 'element_access_expression', 'parenthesized_expression',
                    'cast_expression', 'object_creation_expression', 'invocation_expression', 'array_creation_expression',
                    'anonymous_object_creation_expression', 'implicit_array_creation_expression', 'string_literal', 'verbatim_string_literal',
                    'raw_string_literal', 'interpolated_string_expression', 'integer_literal', 'real_literal',
                    'boolean_literal', 'character_literal'):
                if arity is None and not field_initializer:
                    selected = (extensions.data_row_where_object_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                       extension_scope(owner, node)) or
                                extensions.typed_lambda_local_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                  extension_scope(owner, node)) or
                                extensions.anonymous_object_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                  extension_scope(owner, node)) or
                                extensions.zero_action_this_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                  extension_scope(owner, node)) or
                                extensions.list_enum_selector_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                   extension_scope(owner, node)) or
                                extensions.func_selector_call(node, parent, owner, projected, codec, bindings, aliases,
                                                              extension_scope(owner, node)) or
                                extensions.open_nested_list_action_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                        extension_scope(owner, node)) or
                                extensions.concurrent_bag_sequence_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                        extension_scope(owner, node)) or
                                extensions.closed_dictionary_identity_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                           extension_scope(owner, node)) or
                                extensions.dictionary_action_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                  extension_scope(owner, node)) or
                                extensions.enumerable_action_call(node, parent, owner, projected, codec, bindings, aliases,
                                                                  extension_scope(owner, node)))
                    if selected:
                        enclosing = source_position(raw, member, codec, file)
                        for call, identifier, location in selected:
                            at = source_position(raw, identifier, codec, file)
                            selector_bound.add(call.id)
                            if location is None:
                                continue
                            calls.append((('verified_selector_extension', location), '.' + projected[
                                          identifier.start_byte:identifier.end_byte].decode(codec).removeprefix('@'),
                                          owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'],
                                          None, receiver.type, None, argument_count(call)))
                        continue
                constrained_sequence = ((extensions.open_sequence_scalar_call(
                    node, parent, owner, projected, codec, bindings, aliases, extension_scope(owner, node)) or
                    extensions.constrained_sequence_enum_call(
                    node, parent, owner, projected, codec, bindings, aliases, extension_scope(owner, node)))
                    if arity is None and not field_initializer else None)
                if constrained_sequence:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension', constrained_sequence), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                                  receiver.type, None, 1))
                    continue
                explicit_nominal = (extensions.explicit_nominal_zero_call(
                    node, parent, owner, projected, codec, bindings, aliases, extension_scope(owner, node))
                    if arity is not None and not field_initializer else None)
                if explicit_nominal:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension', explicit_nominal), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                                  receiver.type, arity, 0))
                    continue
                contextual_byte = (extensions.contextual_byte_vector_call(node, parent, owner, projected, codec,
                                   bindings, aliases, extension_scope(owner, node)) or
                                   extensions.contextual_byte_nominal_local_call(node, parent, owner, projected, codec,
                                   bindings, aliases, extension_scope(owner, node))
                                   if arity is None and not field_initializer else None)
                if contextual_byte:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension', contextual_byte), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                                  receiver.type, None, argument_count(node)))
                    continue
                byte_vector = (extensions.exact_byte_vector_zero_call(node, receiver, parent, owner, projected,
                                codec, bindings, aliases, extension_scope(owner, node)) if arity is None and not field_initializer else None)
                if byte_vector:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension', byte_vector), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                                  receiver.type, None, 0))
                    continue
                private_range = (extensions.private_float_range_call(node, receiver, parent, owner,
                                 projected, codec, bindings, aliases, extension_scope(owner, node))
                                 if arity is None and not field_initializer and
                                 receiver.type == 'parenthesized_expression' else None)
                if private_range:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension', private_range), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                                  receiver.type, None, 2))
                    continue
                exact_byte_pair = (extensions.exact_external_byte_pair_call(node, receiver, parent, owner,
                                   projected, codec, bindings, aliases, extension_scope(owner, node))
                                   if arity is None and not field_initializer else None)
                if exact_byte_pair:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension', exact_byte_pair), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                                  receiver.type, None, 1))
                    continue
                exact_array_zero = (extensions.exact_array_zero_call(node, receiver, parent, owner, projected, codec,
                                    bindings, aliases, extension_scope(owner,node))
                                    if arity is None and not field_initializer else None)
                if exact_array_zero:
                    at = source_position(raw,name,codec,file)
                    enclosing = source_position(raw,member,codec,file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension',exact_array_zero),'.' + spelling,owner,file,
                                  at['line'],at['column'],enclosing['line'],enclosing['column'],None,receiver.type,None,0))
                    continue
                array_count = (declared_array_call(node, receiver, parent, owner, projected, codec, bindings, aliases,
                                                        extension_scope(owner, node))
                               if not field_initializer else None)
                if array_count is not None:
                    count, element, non_generic_safe = array_count
                    namespaces = extension_scope(owner, node)
                    if namespaces:
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        # All extension declarations are already indexed. A
                        # selected outer array Action overload provides the
                        # precise parameter type before visiting its body.
                        if count == 1 and extensions.resolve_array(spelling, count, namespaces, non_generic_safe):
                            args = node.child_by_field_name('arguments')
                            row = next(c for c in args.named_children if c.type == 'argument')
                            expression = next(c for c in row.named_children if c.type == 'lambda_expression')
                            parameter = expression.child_by_field_name('parameters')
                            param_name = projected[parameter.start_byte:parameter.end_byte].decode(codec).removeprefix('@')
                            if element.startswith('@global::') or element == '@external::System.Type':
                                bindings.contextual_parameters[expression.id] = (param_name, (owner, element[1:]))
                            # Persist arguments only after the containing
                            # array Action overload has actually been selected.
                            pending_callbacks = [expression.child_by_field_name('body')]
                            while pending_callbacks:
                                callback_call = pending_callbacks.pop()
                                values = multi_callback_requires_element(callback_call, param_name, element, parent,
                                                                          owner, projected, codec, bindings, aliases)
                                if values:
                                    array_callback_arguments[callback_call.id] = values
                                pending_callbacks.extend(callback_call.named_children)
                        calls.append((('array_extension', (spelling, count, namespaces, non_generic_safe)),
                                      '.' + spelling, owner, file, at['line'], at['column'],
                                      enclosing['line'], enclosing['column'], None, receiver.type, None, count))
                        continue
                if arity is None and not field_initializer and receiver.type == 'invocation_expression':
                    prepared = extensions.deferred_source_array_consumer(
                        node,receiver,parent,owner,projected,codec,bindings,aliases,extension_scope(owner,node))
                    if prepared:
                        called, producer_locations, element, location = prepared
                        producer_at = source_position(raw,called,codec,file)
                        at = source_position(raw,name,codec,file)
                        enclosing = source_position(raw,member,codec,file)
                        deferred_array_consumers.append(((owner,file,producer_at['line'],producer_at['column']),
                                                         producer_locations,element,location,
                                                         (owner,file,at['line'],at['column']),
                                                         (owner,file,enclosing['line'],enclosing['column'])))
                    # The ordinary collector still runs below. A successful
                    # existing binding must never be replaced by this route.
                if arity is None and not field_initializer and receiver.type == 'member_access_expression':
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    enum_target = extensions.source_enum_constant_call(
                        node, receiver, spelling, parent, owner, projected, codec, bindings, aliases,
                        extension_scope(owner, node))
                    if enum_target:
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        calls.append((('verified_selector_extension', enum_target), '.' + spelling, owner, file,
                                      at['line'], at['column'], enclosing['line'], enclosing['column'],
                                      None, receiver.type, None, argument_count(node)))
                        continue
                inherited_image = (extensions.inherited_image_getter_extension_call(
                    node, receiver, parent, owner, projected, codec, bindings, aliases, extension_scope(owner, node))
                    if arity is None and not field_initializer and receiver.type == 'identifier' and
                    projected[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@') == 'Image' else None)
                if inherited_image:
                    at = source_position(raw, name, codec, file)
                    enclosing = source_position(raw, member, codec, file)
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    calls.append((('verified_selector_extension', inherited_image), '.' + spelling, owner, file,
                                  at['line'], at['column'], enclosing['line'], enclosing['column'], None,
                                  receiver.type, None, argument_count(node)))
                    continue
                array_context = (array_lambda_receiver(receiver, parent, owner, projected, codec, bindings, aliases,
                                                      array_lambda_cache, extension_scope(owner, node)) if bindings.contextual_parameters and
                                 arity is None and not field_initializer else None)
                primitive = (None if array_context else primitive_receiver(
                    receiver, parent, owner, projected, codec, bindings, aliases, (extensions, extension_scope(owner, node))))
                if primitive:
                    namespaces = extension_scope(owner, node)
                    if namespaces:
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        count = argument_count(node)
                        values = scalar_arguments(node, parent, projected, codec, bindings, owner, aliases)
                        mode = 'strict_scalar_extension' if field_initializer else 'extension'
                        if receiver.id in bindings.proven_inherited_scalar_results:
                            # A newly proved inherited scalar producer must
                            # not feed the legacy unknown-argument arity fallback.
                            if (not extensions.global_scope_complete or not bindings.source_extension_inventory_complete or
                                    not extensions.cli_extension_absent(spelling, bindings, namespaces)):
                                continue
                            mode = 'strict_scalar_extension'
                        if not field_initializer and values is None and primitive == 'string' and count == 1 and arity is None:
                            verified_values = (scoped_string_vector_arguments(node, parent, owner, projected, codec, bindings, aliases) or
                                               scoped_external_indexed_object_arguments(node, parent, owner, projected, codec, bindings, aliases))
                            if verified_values is not None:
                                mode, values = 'strict_scalar_extension', verified_values
                        if not field_initializer and values is None and primitive == 'object' and count == 1 and arity is None:
                            verified_values = scoped_datetime_extension_argument(node, parent, owner, projected, codec, bindings, aliases)
                            if verified_values is not None:
                                mode = 'strict_scalar_extension'
                                if (extensions.global_scope_complete and bindings.source_extension_inventory_complete and
                                        extensions.cli_extension_absent(spelling, bindings, namespaces)):
                                    values = verified_values
                        if field_initializer and values is None and arity is None and bindings.field_lambda_context(
                                node, parent, owner, projected, codec, aliases) is not None:
                            values = contextual_scalar_arguments(node, parent, owner, projected, codec, bindings, aliases)
                        if not field_initializer and values is None and count and arity is None:
                            context = node.parent
                            while context and context != parent and context.type not in (
                                    'lambda_expression', 'anonymous_method_expression',
                                    'local_function_statement', 'query_expression'):
                                context = context.parent
                            if context and context.type == 'lambda_expression':
                                iteration = bindings.linq_parameter(context, parent, owner, projected, codec, aliases)
                                if (iteration and (iteration[0] == 'type' or
                                        iteration[0] == 'linq_iteration' and
                                        iteration[1][2] in LINQ_PREDICATES | LINQ_ORDERING and
                                        iteration[1][2] not in bindings.linq_methods)):
                                    # Receiver and LINQ scope are known; do not infer a target
                                    # from arity when an argument cannot be proved.
                                    mode = 'strict_scalar_extension'
                                    values = contextual_scalar_arguments(node, parent, owner, projected, codec,
                                                                         bindings, aliases)
                        # Only extension_scope() supplies the exact lexical
                        # namespace proof needed by the special instance exclusion.
                        if spelling == 'Substring' and primitive == 'string' and arity is None:
                            mode = 'scoped_substring_extension'
                        calls.append(((mode, (spelling, primitive, count, namespaces, values)),
                                      '.' + spelling, owner, file, at['line'], at['column'],
                                      enclosing['line'], enclosing['column'], None, receiver.type, None, argument_count(node)))
                        continue
                if arity is None and not field_initializer:
                    spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    nullable = (nullable_receiver(receiver, parent, owner, projected, codec, bindings, aliases)
                                if spelling in extensions.methods else None)
                    if nullable:
                        namespaces = extension_scope(owner, node)
                        values = scalar_arguments(node, parent, projected, codec, bindings, owner, aliases)
                        if values is None:
                            values = contextual_scalar_arguments(node, parent, owner, projected, codec, bindings, aliases)
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        calls.append((('nullable_extension', (spelling, nullable, argument_count(node), namespaces, values)),
                                      '.' + spelling, owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'],
                                      None, receiver.type, None, argument_count(node)))
                        continue
                    sequence = (bindings.declared_string_sequence_reference(receiver, parent, owner, projected, codec, aliases)
                                if spelling in extensions.methods else None)
                    if sequence:
                        namespaces = extension_scope(owner, node)
                        values = scalar_arguments(node, parent, projected, codec, bindings, owner, aliases)
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        calls.append((('sequence_extension', (spelling, sequence, argument_count(node), namespaces, values)),
                                      '.' + spelling, owner, file, at['line'], at['column'],
                                      enclosing['line'], enclosing['column'], None, receiver.type, None, argument_count(node)))
                        continue
                    nominal_result = (extensions.nominal_result_reference(
                        receiver, parent, owner, projected, codec, bindings, aliases, extension_scope(owner, node))
                        if spelling in extensions.methods and receiver.type in ('identifier', 'invocation_expression') else None)
                    if (not nominal_result and spelling in extensions.methods and receiver.type == 'identifier' and
                            argument_count(node) == 0 and node.parent and node.parent.type == 'binary_expression' and
                            (operator := node.parent.child_by_field_name('operator')) and operator.type == '+' and
                            not node.has_error):
                        # The concatenation proof can use an independent
                        # zero-argument extension on a captured nominal value.
                        # Publish only an exact source string result after the
                        # same lexical and CLI collision checks.
                        namespaces = extension_scope(owner, node)
                        nominal = bindings.external_expression_reference(receiver, parent, owner, projected, codec, aliases)
                        if (nominal and nominal[1].startswith('external::') and namespaces and
                                extensions.cli_extension_absent(spelling, bindings, namespaces)):
                            location = extensions.resolve_external_nominal(spelling, '@' + nominal[1], 0, namespaces, [], bindings)
                            if extensions.scalar_returns.get(location) == 'string':
                                at = source_position(raw, name, codec, file)
                                enclosing = source_position(raw, member, codec, file)
                                calls.append((('verified_selector_extension', location), '.' + spelling, owner, file,
                                              at['line'], at['column'], enclosing['line'], enclosing['column'],
                                              None, receiver.type, None, 0))
                                continue
                    if not nominal_result and spelling in extensions.methods and receiver.type == 'invocation_expression':
                        nominal_result = bindings.static_external_nominal_method_result(receiver, parent, owner, projected, codec, aliases)
                    if not nominal_result and spelling in extensions.methods and receiver.type in (
                            'parenthesized_expression', 'cast_expression'):
                        nominal_result = bindings.explicit_external_cast_reference(receiver, parent, owner, projected, codec, aliases)
                    if nominal_result:
                        values = scalar_arguments(node, parent, projected, codec, bindings, owner, aliases,
                                                  extension_context=(extensions, extension_scope(owner, node)))
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        calls.append((('nominal_result_extension', (spelling, '@' + nominal_result[1],
                                      argument_count(node), extension_scope(owner, node), values)), '.' + spelling,
                                      owner, file, at['line'], at['column'], enclosing['line'], enclosing['column'],
                                      None, receiver.type, None, argument_count(node)))
                        continue
                    contextual = array_context or array_lambda_receiver(receiver, parent, owner, projected, codec,
                                                                         bindings, aliases, array_lambda_cache, extension_scope(owner, node))
                    if contextual:
                        namespaces = extension_scope(owner, node)
                        if namespaces:
                            outer_name, count, non_generic_safe, kind = contextual
                            at = source_position(raw, name, codec, file)
                            enclosing = source_position(raw, member, codec, file)
                            spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                            values = contextual_scalar_arguments(node, parent, owner, projected, codec, bindings, aliases)
                            if values is not None:
                                calls.append((('array_lambda_extension', (outer_name, count, namespaces, non_generic_safe,
                                                                          spelling, kind, values)),
                                              '.' + spelling, owner, file, at['line'], at['column'],
                                              enclosing['line'], enclosing['column'], None, receiver.type, None, len(values)))
                            continue
            # Field initializers use the exact field owner and only proven
            # scalar extension applicability; do not enter ordinary instance
            # method/implicit-this fallback binding.
            if field_initializer:
                if receiver is None and arity is None:
                    values = bindings.field_static_out_arguments(node, parent, owner, projected, codec, aliases)
                    route = 'verified_field_static_out'
                    if values is None:
                        values = bindings.field_static_positional_arguments(node, parent, owner, projected, codec, aliases)
                        route = 'verified_field_static_positional'
                    if values is None:
                        values = bindings.field_direct_static_arguments(node, parent, owner, projected, codec, aliases)
                        route = 'verified_field_static_positional'
                    if values is not None:
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        target = '.' + projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        calls.append(((route, owner), target, owner, file, at['line'], at['column'],
                                      enclosing['line'], enclosing['column'], values, 'unqualified', None, len(values)))
                elif receiver is not None and arity is None:
                    values = bindings.field_instance_positional_arguments(node, parent, owner, projected, codec, aliases,
                                                                           extensions, extension_scope(owner, node))
                    if values is not None:
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        target = '.' + projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        calls.append((('verified_field_instance_positional', owner), target, owner, file,
                                      at['line'], at['column'], enclosing['line'], enclosing['column'],
                                      values, 'typed', None, len(values)))
                continue
            if receiver and receiver.type in ('string_literal', 'verbatim_string_literal', 'raw_string_literal',
                    'interpolated_string_expression', 'integer_literal', 'real_literal', 'boolean_literal', 'character_literal'):
                continue
            if receiver and receiver.type in ('parenthesized_expression', 'cast_expression') and not (
                    bindings.explicit_source_cast_reference(receiver, parent, owner, projected, codec, aliases) or
                    receiver.type == 'parenthesized_expression' and
                    bindings.coalesced_source_reference(receiver, parent, owner, projected, codec, aliases)):
                continue
            generic_receiver = None
            static_ref_position = False
            if arity is not None and receiver and receiver.type != 'this':
                # Explicit generic calls on proved source instances or
                # unshadowed source type qualifiers use the typed pass.
                reference = bindings.explicit_generic_instance_reference(receiver, parent, owner, projected, codec, aliases)
                if reference:
                    generic_receiver = 'type', reference
                else:
                    reference = bindings.explicit_generic_static_reference(receiver, parent, owner, projected, codec, aliases)
                    if not reference:
                        continue
                    generic_receiver = 'static_type', reference
            target_owner = owner
            receiver_kind = receiver.type if receiver else 'unqualified'
            local_target, found_local = None, False
            if receiver is None:
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                current = node.parent
                while current and current.type not in ('method_declaration', 'constructor_declaration'):
                    if current.type == 'block' or current == tree.root_node:
                        key = file, current.start_byte, spelling
                        if key in local_functions:
                            local_target = local_functions[key]
                            found_local = True
                            break
                    current = current.parent
                if local_target and (arity is None or local_target[4] == arity):
                    target_owner = ('local', local_target[:4])
                elif found_local:
                    continue
            elif parent.type == 'local_function_statement' and receiver.type not in (
                    'this', 'base', 'identifier', 'alias_qualified_name'):
                # A local function may call an instance through an exact
                # public static source getter, independent of captured
                # instance state. Keep arbitrary captured chains excluded.
                qualifier = receiver.child_by_field_name('expression') if receiver.type == 'member_access_expression' else None
                member_name = receiver.child_by_field_name('name') if qualifier else None
                if (arity is not None or not qualifier or qualifier.type != 'identifier' or
                        not member_name or member_name.type != 'identifier' or node.has_error):
                    continue
                root_name = projected[qualifier.start_byte:qualifier.end_byte].decode(codec).removeprefix('@')
                getter = projected[member_name.start_byte:member_name.end_byte].decode(codec).removeprefix('@')
                locals_ = local_names(parent, projected, codec)
                scoped = anonymous_shadows(qualifier, parent, projected, codec)
                outer = enclosing_shadows(parent, projected, codec)
                if (locals_ is None or scoped is None or outer is None or
                        root_name in locals_ or root_name in scoped or root_name in outer):
                    continue
                qualifier_ref = bindings.reference(qualifier, owner, parent, projected, codec, aliases)
                if not qualifier_ref:
                    continue
                # Source member inventory is populated during collection;
                # resolve this route only after the complete inventory.
                generic_receiver = ('local_static_getter', (owner, root_name, qualifier_ref, getter))
            if parent.type == 'global_statement':
                if receiver is None and not found_local:
                    continue
                if receiver is None:
                    scoped = anonymous_shadows(node, parent, projected, codec)
                    if scoped is None or spelling in scoped or spelling in possible_shadows(parent, projected, codec):
                        continue
                if receiver:
                    if top_shadows is None:
                        top_shadows = enclosing_shadows(parent, projected, codec)
                    scoped = anonymous_shadows(node, parent, projected, codec)
                    spelling = projected[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
                    if top_shadows is None or scoped is None or spelling in top_shadows or spelling in scoped:
                        continue
                    reference = bindings.reference(receiver, owner, parent, projected, codec, aliases)
                    if not reference:
                        continue
                    target_owner = ('static_type', reference)
                at = source_position(raw, name, codec, file)
                calls.append((target_owner, '.' + projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@'),
                              owner, file, at['line'], at['column'], entry['line'], entry['column'],
                              scalar_arguments(node, parent, projected, codec, bindings, owner, aliases), receiver_kind, arity, argument_count(node)))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'local':
                at = source_position(raw, name, codec, file)
                enclosing = source_position(raw, member, codec, file)
                calls.append((target_owner, '.' + spelling, owner, file, at['line'], at['column'],
                              enclosing['line'], enclosing['column'], None, 'local', arity, argument_count(node)))
                continue
            if receiver is None:
                if parent.id not in shadows:
                    names = possible_shadows(parent, projected, codec)
                    if parent.type == 'local_function_statement':
                        outer = enclosing_shadows(parent, projected, codec)
                        if outer is None:
                            continue
                        names.update(outer)
                    shadows[parent.id] = names
                spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                if spelling in shadows[parent.id]:
                    # Recursive calls may coexist with bare method-group
                    # arguments (e.g. values.Any(Visit)). Those identifiers
                    # are uses, not declarations. Only permit this narrow
                    # self-name case after checking actual local and enclosing
                    # anonymous scopes; keep other opaque shadows blocked.
                    method_name = parent.child_by_field_name('name')
                    locals_ = local_names(parent, projected, codec)
                    scoped = anonymous_shadows(node, parent, projected, codec)
                    if (parent.type != 'method_declaration' or not method_name or
                            projected[method_name.start_byte:method_name.end_byte].decode(codec).removeprefix('@') != spelling or
                            locals_ is None or spelling in locals_ or scoped is None or spelling in scoped):
                        if arity is None and exact_method_role_only_shadow(
                                parent, node, spelling, owner, projected, codec, bindings, aliases):
                            values = scalar_arguments(node, parent, projected, codec, bindings, owner, aliases)
                            if values is not None and not any(getattr(values, 'names', ())) and not any(
                                    getattr(values, 'modes', ())) and not getattr(values, 'type_arguments', ()):
                                at = source_position(raw, name, codec, file)
                                enclosing = source_position(raw, member, codec, file)
                                calls.append((('verified_method_group_role_shadow', owner), '.' + spelling, owner, file,
                                              at['line'], at['column'], enclosing['line'], enclosing['column'],
                                              values, 'unqualified', None, len(values)))
                                continue
                        if (arity is None and not static_scope(parent, projected, codec) and
                                type_position_only_shadow(parent, node, spelling, projected, codec, bindings, owner, aliases)):
                            values = type_shadow_array_arguments(node, parent, projected, codec, bindings, owner, aliases)
                            if values is not None:
                                at = source_position(raw, name, codec, file)
                                enclosing = source_position(raw, member, codec, file)
                                calls.append((('verified_type_shadow_array', owner), '.' + spelling, owner, file,
                                              at['line'], at['column'], enclosing['line'], enclosing['column'],
                                              values, 'unqualified', None, len(values)))
                        continue
                static = static_scope(parent, projected, codec)
                target_owner = ('lookup', (owner, '.' + spelling, 'unqualified', static, bindings.static_imports(parent)))
            elif receiver.type == 'this' and arity is not None:
                target_owner = ('lookup', (owner, None, 'this', False))
            elif receiver.type == 'base':
                target_owner = ('base', owner)
            elif receiver.type == 'alias_qualified_name':
                reference = bindings.reference(receiver, owner, parent, projected, codec, aliases)
                if not reference:
                    continue
                target_owner = ('static_type', reference)
            elif receiver.type != 'this':
                target_owner = generic_receiver or bindings.receiver(receiver, parent, owner, projected, codec, aliases)
                if arity is None and receiver.type == 'identifier' and argument_count(node) == 1:
                    same_local = bindings.same_name_foreach_static_string_reference(
                        node, receiver, parent, owner, projected, codec, aliases)
                    if same_local:
                        at = source_position(raw, name, codec, file)
                        enclosing = source_position(raw, member, codec, file)
                        target = '.' + projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                        calls.append((('verified_same_name_local_static_concat', same_local), target, owner, file,
                                      at['line'], at['column'], enclosing['line'], enclosing['column'],
                                      ['string'], receiver.type, None, 1))
                        continue
                if (arity is None and receiver.type == 'identifier' and parent.type == 'method_declaration' and
                        not any(c.type == 'type_parameter_list' for c in parent.named_children) and
                        target_owner and target_owner[0] == 'type' and target_owner[1][0] == owner and
                        target_owner[1][1].startswith('!')):
                    slot = target_owner[1][1][1:]
                    bound = bindings.recursive_class_constraints.get((owner, slot))
                    member_spelling = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                    if (bound and (owner, member_spelling) in bindings.method_returns and
                            owner not in bindings.base_types and owner not in bindings.incomplete_type_bases):
                        target_owner = 'recursive_class_constraint', bound

                if not target_owner and arity is None and receiver.type == 'member_access_expression':
                    reference = bindings.nominal_source_tuple_item_receiver(receiver, parent, owner, projected, codec, aliases)
                    if reference:
                        target_owner = ('source_tuple_item', reference)
                proved_callback = bindings.proven_constrained_action_calls.get(node.id)
                if (proved_callback and arity is None and receiver.type == 'identifier' and
                        target_owner == ('type', proved_callback[0])):
                    target_owner = 'constrained_type', proved_callback[0]
                if not target_owner and arity is None and receiver.type == 'identifier':
                    constrained = bindings.constrained_method_receiver_reference(
                        receiver, parent, owner, projected, codec, aliases)
                    if constrained:
                        target_owner = 'constrained_type', constrained
                if arity is None and receiver.type in ('identifier', 'member_access_expression'):
                    args = node.child_by_field_name('arguments')
                    if args and any(c.type == 'argument' and any(x.type == 'out' for x in c.children)
                                    for c in args.named_children):
                        reference = bindings.source_out_receiver_reference(
                            receiver, name, parent, owner, projected, codec, aliases)
                        if reference and '<' in reference[1]:
                            target_owner = 'source_out_type', reference
                if (not target_owner and bindings.external_types and
                        receiver.type in ('member_access_expression', 'element_access_expression')):
                    reference = bindings.external_expression_reference(receiver, parent, owner, projected, codec, aliases)
                    if reference and reference[1].startswith('external::'):
                        target_owner = ('type', reference)
                if not target_owner and receiver.type == 'element_access_expression':
                    target_owner = element_target(receiver, parent, owner)
                elif not target_owner and receiver.type == 'identifier':
                    key = parent.id, 'receivers'
                    if key not in shadows:
                        names = receiver_shadows(parent, owner)
                        if parent.type == 'local_function_statement':
                            outer = enclosing_shadows(parent, projected, codec)
                            if outer is None:
                                continue
                            names.update(outer)
                        shadows[key] = names
                    spelling = projected[receiver.start_byte:receiver.end_byte].decode(codec).removeprefix('@')
                    static_ref_position = bool(spelling in shadows[key] and arity is None and
                        (ref_args := node.child_by_field_name('arguments')) and
                        any(c.type == 'argument' and any(p.type in ('ref', 'out') for p in c.children)
                            for c in ref_args.named_children) and
                        static_ref_type_position_shadow(parent, node, spelling, projected, codec, bindings, owner, aliases,
                                                        bindings.reference(receiver, owner, parent, projected, codec, aliases)))
                    setter_reference = (bindings.static_setter_vector_initializer_reference(
                        node, receiver, parent, owner, projected, codec, aliases)
                        if spelling in shadows[key] and arity is None and parent.type == 'property_declaration' else None)
                    if setter_reference:
                        target_owner = ('static_type', setter_reference)
                    elif (static_ref_position or spelling not in shadows[key] or parent.type != 'local_function_statement' and
                            not (parent.type in ('property_declaration', 'indexer_declaration') and spelling == 'value') and
                            disjoint_local_shadow(parent, receiver, spelling, projected, codec)):
                        implicit = bindings.implicit_member(receiver, parent, owner, projected, codec, shadows[key])
                        reference = bindings.reference(receiver, owner, parent, projected, codec, aliases)
                        target_owner = ('name', (owner, spelling, reference, bool(implicit)))
                elif not target_owner and receiver.type == 'member_access_expression':
                    spelling = projected[receiver.start_byte:receiver.end_byte].decode(codec)
                    if re.fullmatch(r'global::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', spelling):
                        target_owner = ('static_type', (owner, spelling))
                    else:
                        current, names = receiver, []
                        while current and current.type == 'member_access_expression':
                            part = current.child_by_field_name('name')
                            if not part or part.type != 'identifier':
                                break
                            names.append(projected[part.start_byte:part.end_byte].decode(codec).removeprefix('@'))
                            current = current.child_by_field_name('expression')
                        root_receiver = None
                        if current and current.type == 'this':
                            root_receiver = ('owner', owner)
                        elif current and current.type == 'identifier':
                            root_receiver = bindings.receiver(current, parent, owner, projected, codec, aliases)
                            if not root_receiver:
                                key = parent.id, 'receivers'
                                if key not in shadows:
                                    shadows[key] = receiver_shadows(parent, owner)
                                root_receiver = bindings.implicit_member(current, parent, owner, projected, codec, shadows[key])
                                reference = bindings.reference(receiver, owner, parent, projected, codec, aliases)
                                scoped = anonymous_shadows(current, parent, projected, codec)
                                spelling = projected[current.start_byte:current.end_byte].decode(codec).removeprefix('@')
                                if reference and scoped is not None and spelling not in shadows[key] and spelling not in scoped:
                                    root_reference = bindings.reference(current, owner, parent, projected, codec, aliases)
                                    target_owner = ('qualified_receiver', (owner, spelling, tuple(reversed(names)), reference,
                                                                           root_reference, bool(root_receiver)))
                        elif current and current.type == 'element_access_expression':
                            root_receiver = element_target(current, parent, owner)
                        elif current and current.type in ('parenthesized_expression', 'cast_expression', 'object_creation_expression'):
                            root_receiver = bindings.receiver(current, parent, owner, projected, codec, aliases)
                        if root_receiver and names:
                            target_owner = target_owner or ('chain', (root_receiver, tuple(reversed(names)), owner))
                if not target_owner and arity is None and receiver.type == 'identifier' and not node.has_error:
                    called = bindings.local_bound_call_initializer(receiver, parent, projected, codec, aliases)
                    if called and projected[called.start_byte:called.end_byte].decode(codec).removeprefix('@') in source_call_names:
                        values = deferred_result_arguments(node,parent,owner,projected,codec,bindings,aliases)
                        if values is not None:
                            producer_at = source_position(raw,called,codec,file)
                            at = source_position(raw,name,codec,file)
                            enclosing = source_position(raw,member,codec,file)
                            target = projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
                            deferred_result_consumers.append(((owner,file,producer_at['line'],producer_at['column']),
                              target,values,extension_scope(owner,node),(owner,file,at['line'],at['column']),
                              (owner,file,enclosing['line'],enclosing['column'])))
                if not target_owner:
                    continue
            target = '.' + projected[name.start_byte:name.end_byte].decode(codec).removeprefix('@')
            at = source_position(raw, name, codec, file)
            enclosing = source_position(raw, member, codec, file)
            proved_arguments = array_callback_arguments.get(node.id)
            proved_callback = bindings.proven_constrained_action_calls.get(node.id)
            if proved_callback and target_owner == ('constrained_type', proved_callback[0]):
                proved_arguments = list(proved_callback[1])
            if proved_arguments is not None and receiver is None:
                target_owner = ('verified_array_callback', owner)
            ordinary_arguments = (proved_arguments if proved_arguments is not None else
                                  scalar_arguments(node, parent, projected, codec, bindings, owner, aliases))
            if receiver is not None and receiver.type == 'identifier' and bindings.captured_guard_out_kind(
                    receiver, parent, projected, codec):
                # Do not let an inferred captured receiver take the ordinary
                # arity-only fallback when its callback arguments are unknown.
                ordinary_arguments = guarded_out_callback_arguments(node, parent, projected, codec, bindings, owner, aliases)
                if ordinary_arguments is None or arity is not None:
                    continue
            if (ordinary_arguments is None and arity is None and receiver is not None and
                    receiver.type == 'identifier' and isinstance(target_owner, tuple) and target_owner[0] == 'type'):
                ordinary_arguments = captured_loop_scalar_argument(node, parent, projected, codec, bindings, owner, aliases)
            if receiver is not None and (receiver.id, parent.id) in bindings.assigned_pattern_receivers:
                if (ordinary_arguments is None or arity is not None or
                        any(getattr(ordinary_arguments, 'names', ())) or any(getattr(ordinary_arguments, 'modes', ())) or
                        getattr(ordinary_arguments, 'type_arguments', ())):
                    continue
                ordinary_arguments = ScalarArguments(list(ordinary_arguments), [None] * len(ordinary_arguments))
                ordinary_arguments.assigned_pattern_receiver = True
            if (ordinary_arguments is None and arity is None and receiver is not None and
                    receiver.type == 'identifier' and isinstance(target_owner, tuple) and target_owner[0] == 'type'):
                ordinary_arguments = interface_callback_nominal_arguments(node, parent, projected, codec, bindings, owner, aliases)
            if (ordinary_arguments is None and arity is None and receiver is not None and receiver.type == 'identifier' and
                    isinstance(target_owner, tuple) and target_owner[0] == 'type'):
                ordinary_arguments = source_control_point_vector_arguments(node, parent, projected, codec, bindings, owner, aliases)
            if (ordinary_arguments is None and arity is None and receiver is not None and
                    isinstance(target_owner, tuple) and target_owner[0] in ('name', 'static_type')):
                type_reference = target_owner[1][2] if target_owner[0] == 'name' else target_owner[1]
                if bindings.resolve(type_reference) in bindings.classes:
                    ordinary_arguments = extensions.source_string_byte_vector_arguments(
                        node, parent, owner, projected, codec, bindings, aliases, extension_scope(owner, node))
            if static_ref_position:
                if ordinary_arguments is None or not any(getattr(ordinary_arguments, 'modes', ())):
                    continue
                ordinary_arguments.static_ref_position = True
            if (ordinary_arguments is None and arity is None and receiver is not None and
                    isinstance(target_owner, tuple) and target_owner[0] == 'type' and
                    bindings.resolve(target_owner[1]) == owner):
                ordinary_arguments = (own_params_capture_argument(
                    node, parent, projected, codec, bindings, owner, aliases) or
                    own_fixed_capture_arguments(node, parent, projected, codec, bindings, owner, aliases))
            if ordinary_arguments is None and arity is None:
                ordinary_arguments = single_nominal_source_arguments(node, parent, projected, codec, bindings,
                                                                      owner, aliases)
            if (ordinary_arguments is None and arity is None and receiver is not None and
                    isinstance(target_owner, tuple) and target_owner[0] == 'type'):
                ordinary_arguments = switch_ref_field_arguments(node, parent, projected, codec,
                                                                 bindings, owner, aliases)
            if (ordinary_arguments is None and isinstance(target_owner, tuple) and
                    target_owner[0] == 'constrained_type' and parent.type == 'local_function_statement'):
                ordinary_arguments = bindings.constrained_local_function_arguments(
                    node, parent, owner, projected, codec, aliases)
            if (ordinary_arguments is None and receiver is not None and receiver.type == 'identifier' and
                    arity is None and isinstance(target_owner, tuple) and target_owner[0] == 'type'):
                resource_arguments = scoped_using_object_arguments(
                    node, parent, projected, codec, bindings, owner, aliases, target_owner[1])
                if resource_arguments is not None:
                    nearest_using_arguments[(file, at['line'], at['column'], owner)] = resource_arguments
                    if getattr(resource_arguments, 'using_resource_getters', False):
                        ordinary_arguments = resource_arguments
            if (ordinary_arguments is None and arity is None and receiver is None and
                    isinstance(target_owner,tuple) and target_owner[0] == 'lookup' and not node.has_error):
                # Interpolated strings retain their target-typed provenance.
                # Their static shape does not depend on the loop variable's
                # value. Use it only for the inherited inapplicability proof,
                # never in the ordinary arity-only or own-group fallback.
                from csharp_scalar_binding import InterpolatedStringValue
                current, loop = node.parent, False
                while current and current != parent:
                    if current.type in ('lambda_expression','anonymous_method_expression','local_function_statement','query_expression'):
                        break
                    loop |= current.type == 'for_statement'
                    current = current.parent
                if current == parent and loop:
                    args = node.child_by_field_name('arguments')
                    values = []
                    for row in args.named_children if args else ():
                        if row.type == 'comment':
                            continue
                        parts = [c for c in row.children if c.type != 'comment'] if row.type == 'argument' else []
                        if len(parts) != 1:
                            break
                        operand = parts[0]
                        if operand.type == 'interpolated_string_expression' and not operand.has_error:
                            values.append(InterpolatedStringValue('string'))
                        elif operand.type in ('string_literal','verbatim_string_literal','raw_string_literal') and not (
                                projected[operand.start_byte:operand.end_byte].decode(codec).lower().endswith('u8')):
                            values.append('string')
                        else:
                            break
                    else:
                        if values and any(isinstance(v,InterpolatedStringValue) for v in values):
                            scoped_inherited_arguments[(file,at['line'],at['column'],owner)] = values
            calls.append((target_owner, target, owner, file, at['line'], at['column'],
                          enclosing['line'], enclosing['column'], ordinary_arguments,
                          receiver_kind, arity, argument_count(node)))
            if (receiver and arity is None and isinstance(target_owner, tuple) and
                    target_owner[0] in ('name', 'type', 'member', 'chain', 'element', 'iteration', 'call_result', 'source_indexer_result')):
                namespaces = extension_scope(owner, node)
                if namespaces:
                    extension_arguments = scalar_arguments(node, parent, projected, codec, bindings, owner, aliases,
                                                           extension_context=(extensions, namespaces))
                    if (extension_arguments is None and target_owner[0] == 'type' and
                            receiver.type == 'identifier' and not node.has_error and
                            bindings.external_interface_reference(target_owner[1]) and
                            chr(96) not in target_owner[1][1] and
                            bindings.source_extension_inventory_complete and extensions.global_scope_complete and
                            not extensions.static_import and
                            extensions.cli_extension_absent(target[1:], bindings, namespaces)):
                        # A lexically proved interface receiver needs no
                        # inferred operand types for an ordinary zero-input
                        # call, including a setter's nested callback.
                        zero_arguments = node.child_by_field_name('arguments')
                        if zero_arguments and not any(c.type != 'comment' for c in zero_arguments.named_children):
                            extension_arguments = []
                    if (extension_arguments is None and target_owner[0] == 'type' and
                            receiver.type in ('identifier', 'member_access_expression')):
                        from csharp_extension_binding import (external_class_for_offset_arguments,
                                                              external_class_datarow_object_arguments,
                                                              external_class_scoped_identity_arguments)
                        extension_arguments = (external_class_for_offset_arguments(
                            node, parent, owner, projected, codec, bindings, aliases,
                            extensions, namespaces, target_owner[1]) or
                            external_class_datarow_object_arguments(
                                node, parent, owner, projected, codec, bindings, aliases,
                                extensions, namespaces, target_owner[1]) or
                            external_class_scoped_identity_arguments(
                                node, parent, owner, projected, codec, bindings, aliases,
                                extensions, namespaces, target_owner[1]))
                    source_extensions.append((target_owner, target, owner, file, at['line'], at['column'],
                                              enclosing['line'], enclosing['column'], argument_count(node),
                                              namespaces, extension_arguments))

        clear_scope_caches()

    if external_usage is not None:
        external_usage.stage('targeted_collection')
        if persistent is not None:
            external_usage.model_cache_stats = persistent.stats()
            external_usage.metadata_cache_stats = metadata_cache.stats() if metadata_cache is not None else None
        return external_usage.finish(project, evaluated, sources, reference_hashes,
                                     commit, fingerprint, dirty, symbols)
    for owner, name, reference, file, line, column in positional:
        if any(row[0] == '.' + name for row in groups[owner]):
            continue
        groups[owner].append(('.' + name, 'Property', file, line, column))
        bindings.add_member(owner, name, reference, public=True, readable_instance=True)

    for synthetic, properties in anonymous_declarations.items():
        groups[synthetic] = [(name, 'Property', *min(locations)) for name, locations in properties.items()]

    synthetic_delegate_methods = {item[0] for item in delegate_invocations}
    for delegate in synthetic_delegate_methods:
        _, file, line, column = delegate_invoke_declarations[delegate]
        groups[delegate].append(('.Invoke', 'Method', file, line, column))

    if not groups:
        raise ValueError('No source types or top-level functions were found.')
    output.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.python-syntax-', dir=output.parent) as temp:
        folder = Path(temp) / 'index'
        (folder / 'types').mkdir(parents=True)
        entries, counts, reference_count = [], Counter(), 0
        rows_by_owner, ids, methods = {}, {}, {}
        for owner, rows in sorted(groups.items()):
            rows.sort(key=lambda r: (r[0], r[1], r[2], r[3], r[4]))
            rows_by_owner[owner] = rows
            for i, (name, kind, file, line, column) in enumerate(rows):
                ids[(owner, file, line, column)] = i
                if kind == 'Method':
                    # Synthetic delegate Invoke shares a declaration anchor
                    # with its NamedType and is only consumed by the explicit
                    # delegate proof, not ordinary source method selection.
                    if (owner, file, line, column) not in local_declarations and not (
                            owner in synthetic_delegate_methods and name == '.Invoke'):
                        methods.setdefault((owner, name), []).append(i)
        nonmethods = {(owner, name) for owner, rows in rows_by_owner.items()
                      for name, kind, *_ in rows if kind in ('Field', 'Property', 'Event')}
        # Explicit method type arguments fix the arity before C# searches
        # source base groups. A nongeneric same-name declaration cannot
        # compete with a generic invocation. Keep all same-arity groups
        # and nonmethod blockers, and prove applicability as before.
        explicit_arity_groups, implicit_arity_groups, return_only_groups = {}, {}, set()
        for (declaring, name), candidates in methods.items():
            for candidate in candidates:
                row = rows_by_owner[declaring][candidate]
                info = method_info.get((declaring, *row[2:5]), {})
                method_arity = info.get('arity', 0)
                if method_arity:
                    explicit_arity_groups.setdefault(method_arity, {}).setdefault((declaring, name), []).append(candidate)
                if info.get('no_implicit_inference'):
                    return_only_groups.add((declaring, name))
                else:
                    implicit_arity_groups.setdefault((declaring, name), []).append(candidate)
        generic_nonmethods = nonmethods | {(declaring, '.' + name) for declaring, name in bindings.nested_names}

        def same_name_instance_type(caller, spelling, type_reference):
            # C# permits the same simple name to denote both a value and its
            # type in a member access. Prove identity before allowing the type
            # interpretation; generic definitions alone are not type identity.
            declaring = caller
            value = bindings.members.get((caller, spelling))
            if not value and (caller, spelling) not in bindings.scalar_members:
                inherited = bindings.declared_value_member(caller, spelling)
                if inherited and inherited == bindings.member_owner(caller, '.' + spelling, methods, nonmethods):
                    declaring = inherited
                    value = bindings.members.get((declaring, spelling))
            target = bindings.resolve(type_reference)
            if (value and target and '<' not in value[1] and '<' not in type_reference[1] and
                    bindings.resolve(value) == target and
                    bindings.instance_accessible((declaring, spelling), caller, caller)):
                return target
            return None

        def same_name_method_mode(target_type, target):
            declaring = bindings.method_owner(target_type, target, methods, nonmethods, 'typed')
            candidates = methods.get((declaring, target), ())
            modes = {method_info.get((declaring, *rows_by_owner[declaring][i][2:5]), {}).get('static')
                     for i in candidates}
            if modes == {True}:
                return declaring, 'static_type'
            if modes == {False}:
                return declaring, 'typed'
            return None, None

        def indexer_match(receiver, arguments, caller, access=1):
            if receiver[0] == 'closed_source':
                reference = receiver[1]
                target = bindings.resolve(reference)
                return bindings.closed_source_indexer_match(reference, indexer_declarations.get(target),
                                                             arguments, access, caller)
            if receiver[0] == 'static':
                reference, qualifier, name = receiver[1]
                if not bindings.unshadowed_qualifier(caller, qualifier, methods, nonmethods):
                    return None
                target = bindings.resolve(bindings.static_chain_reference(reference, (name,), caller))
            else:
                target = receiver[1]
            if not bindings.own_indexer_type(target):
                return None
            return source_indexer_match(indexer_declarations.get(target), arguments, access, target == caller)

        def has_indexer(receiver):
            return bool(receiver and (receiver[0] == 'source_indexer_result' or
                                      receiver[0] == 'chain' and has_indexer(receiver[1][0])))

        def receiver_ref(receiver, caller):
            if receiver and receiver[0] == 'source_indexer_result':
                target, arguments, fallback = receiver[1]
                match = indexer_match(target, arguments, caller)
                if match:
                    return match[4]
                return bindings.receiver_reference(fallback, caller) if fallback else None
            if receiver and receiver[0] == 'chain' and has_indexer(receiver):
                root, names, owner = receiver[1]
                reference = receiver_ref(root, owner)
                for name in names:
                    reference = bindings.instance_member_reference(bindings.resolve(reference), name, owner, reference)
                    if not reference:
                        return None
                return reference
            return bindings.receiver_reference(receiver, caller) if receiver else None

        def receiver_target(receiver, caller):
            return bindings.resolve(receiver_ref(receiver, caller)) if has_indexer(receiver) else bindings.resolve_receiver(receiver)

        def nearest_exact_static_destination(receiver, name, arguments, count):
            # A type-qualified call has no instance receiver. A complete,
            # applicable ordinary static group on that exact type wins before
            # inherited overloads. Do not infer an inherited destination or
            # cross an opaque nearest group.
            if getattr(arguments, 'static_ref_position', False):
                if (receiver not in bindings.classes or receiver in bindings.incomplete_type_bases or
                        bindings.type_parameters.get(receiver) or (receiver, name) in nonmethods or
                        (receiver, name.removeprefix('.')) in bindings.nested_names):
                    return None
                group = methods.get((receiver, name), ())
                if len(group) != 1:
                    return None
                row = rows_by_owner[receiver][group[0]]
                key = receiver, *row[2:5]
                info, sig = method_info.get(key, {}), all_signatures.get(key)
                if (not info.get('public') or not info.get('static') or not info.get('supported') or
                        sig is None or sig.generic_arity or sig.params or sig.constraints or any(sig.optional) or
                        list(sig) != list(arguments) or tuple(sig.modes) != tuple(arguments.modes)):
                    return None
                return receiver
            if (receiver not in bindings.classes or receiver in bindings.incomplete_type_bases or
                    bindings.type_parameters.get(receiver) or (receiver, name) in nonmethods or
                    (receiver, name.removeprefix('.')) in bindings.nested_names or
                    arguments is None or count != len(arguments) or any(getattr(arguments, 'names', ())) or
                    any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
                return None
            hierarchy = bindings.source_hierarchy(receiver)
            if (not hierarchy or any(item in bindings.incomplete_type_bases or
                                     bindings.type_parameters.get(item) for item in hierarchy)):
                return None
            group = methods.get((receiver, name), ())
            signatures = {}
            for target in group:
                row = rows_by_owner[receiver][target]
                key = receiver, *row[2:5]
                info, sig = method_info.get(key, {}), all_signatures.get(key)
                if (not info.get('static') or not info.get('public') or not info.get('supported') or
                        info.get('arity') or sig is None or sig.params or any(sig.modes)):
                    return None
                signatures[target] = sig
            selected = select_overload(arguments, group, signatures, require_scalar=True, bindings=bindings)
            return receiver if selected is not None and list(signatures[selected]) == list(arguments) else None

        def lexical_outer_static_destination(caller, name, arguments, count):
            # Simple-name lookup inside a nested class proceeds to its containing
            # class only after the inner class and its base path have no group.
            # Prove absence rather than treating an ambiguous lookup as absence.
            from csharp_extension_binding import OBJECT_MEMBERS
            spelling = name.removeprefix('.')
            if ('+' not in caller or spelling in OBJECT_MEMBERS or arguments is None or
                    count != len(arguments) or any(getattr(arguments, 'names', ())) or
                    any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
                return None
            current = caller
            while '+' in current:
                if current not in bindings.classes or bindings.type_parameters.get(current):
                    return None
                base, seen = current, set()
                while base:
                    if (base in seen or base not in bindings.classes or base in bindings.incomplete_type_bases or
                            bindings.type_parameters.get(base) or (base, name) in methods or
                            (base, name) in nonmethods or (base, spelling) in bindings.nested_names):
                        return None
                    seen.add(base)
                    if base not in bindings.base_types:
                        break
                    reference = bindings.bases.get(base)
                    base = bindings.resolve(reference, base=True)
                    if not base and not (bindings.external_extension_safe(reference, spelling) and
                                         bindings.external_nested_type_absent(reference, spelling)):
                        return None
                current = current.rsplit('+', 1)[0]
                if (current not in bindings.classes or current in bindings.incomplete_type_bases or
                        bindings.type_parameters.get(current) or (current, name) in nonmethods or
                        (current, spelling) in bindings.nested_names):
                    return None
                group = methods.get((current, name), ())
                if not group:
                    continue
                signatures = {}
                for target in group:
                    row = rows_by_owner[current][target]
                    key = current, *row[2:5]
                    info = method_info.get(key, {})
                    signature = all_signatures.get(key)
                    if (not info.get('static') or not info.get('supported') or info.get('arity') or
                            signature is None or signature.params or any(signature.modes)):
                        return None
                    signatures[target] = signature
                selected = select_overload(arguments, group, signatures, require_scalar=True, bindings=bindings)
                if selected is not None and list(signatures[selected]) == list(arguments):
                    return current
                return None
            return None

        def closed_generic_own_scalar_destination(receiver, reference, name, arguments, count):
            # A constructed source class's applicable own nonoverride
            # method wins over base CLI methods. All formal types here are
            # closed intrinsic scalars, independent of class slot inference.
            from csharp_receiver_binding import generic_parts
            if (receiver not in bindings.classes or receiver in bindings.incomplete_type_bases or
                    not reference or not reference[1].startswith('global::') or
                    bindings.resolve(reference) != receiver or arguments is None or len(arguments) != count or
                    any(type(value) is not str or value not in PRIMITIVES for value in arguments) or
                    any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
                    getattr(arguments, 'type_arguments', ()) or
                    (receiver, name) in nonmethods or (receiver, name.removeprefix('.')) in bindings.nested_names):
                return None
            parts = generic_parts(reference[1])
            parameters = bindings.type_parameters.get(receiver, ())
            if (not parts or not parameters or len(parts[1]) != len(parameters) or
                    not all(bindings.exact_closed_nominal_slot(reference[0], slot) for slot in parts[1])):
                return None
            base = bindings.substitute(reference, bindings.bases.get(receiver))
            base_parts = generic_parts(base[1]) if base else None
            if (not base_parts or not base_parts[0].startswith('external::') or
                    bindings.external_types.get(base_parts[0][10:], (None,))[0] != 'class' or
                    not bindings.exact_closed_nominal_slot(base[0], base[1])):
                return None
            group = methods.get((receiver, name), ())
            if len(group) != 1:
                return None
            row = rows_by_owner[receiver][group[0]]
            key = receiver, *row[2:5]
            info, sig = method_info.get(key, {}), all_signatures.get(key)
            if (not info.get('public') or info.get('static') or info.get('override') or
                    not info.get('supported') or sig is None or sig.generic_arity or sig.params or
                    sig.constraints or any(sig.optional) or any(sig.modes) or list(sig) != list(arguments)):
                return None
            return receiver

        def nearest_exact_inherited_destination(caller, name, arguments, count, static_context, typed=False):
            # With an applicable most-derived source member group, deeper
            # class overloads do not compete. Keep the existing exact
            # positional proof; typed calls can additionally use a known
            # ordinary scalar-to-object vector with validated named slots.
            named = any(getattr(arguments, 'names', ()))
            if getattr(arguments, 'switch_ref_fields', False):
                if not typed or static_context:
                    return None
                declaring = bindings.method_owner(caller, name, methods, nonmethods, 'typed', nearest_known_group=True)
                if declaring != caller:
                    return None
                group = methods.get((declaring, name), ())
                if len(group) != 1:
                    return None
                row = rows_by_owner[declaring][group[0]]
                info = method_info.get((declaring, *row[2:5]), {})
                sig = all_signatures.get((declaring, *row[2:5]))
                if (not info.get('public') or info.get('static') or info.get('override') or
                        not info.get('supported') or sig is None or sig.generic_arity or sig.params or
                        sig.constraints or any(sig.optional) or list(sig) != list(arguments) or
                        tuple(sig.modes) != tuple(arguments.modes)):
                    return None
                return declaring
            if (static_context or arguments is None or len(arguments) != count or named and not typed or
                    any(getattr(arguments, 'modes', ())) or getattr(arguments, 'type_arguments', ())):
                return None
            declaring = (bindings.method_owner(caller, name, methods, nonmethods, 'typed', nearest_known_group=True)
                         if typed else bindings.nearest_source_method_group(caller, name, methods, nonmethods))
            if not declaring or not typed and declaring == caller:
                return None
            candidates = []
            signatures = {}
            override_candidate = False
            for target in methods.get((declaring, name), ()):
                row = rows_by_owner[declaring][target]
                key = declaring, row[2], row[3], row[4]
                info = method_info.get(key, {})
                bounds = info.get('parameter_range')
                if typed and not bounds:
                    return None
                if bounds and not bounds[0] <= count <= bounds[1]:
                    continue
                signature = all_signatures.get(key)
                if (not info.get('supported') or not info.get('inherited') or typed and not info.get('public') or
                        info.get('static') or info.get('arity') or
                        signature is None or signature.params or any(signature.modes) or
                        any('!' in t or '~' in t or t.startswith('?') for t in signature)):
                    return None
                candidates.append(target)
                signatures[target] = signature
                override_candidate |= bool(info.get('override'))
            chosen = select_overload(arguments, candidates, signatures, require_scalar=True, bindings=bindings)
            if chosen is not None:
                signature = signatures[chosen]
                if not named and list(signature[:len(arguments)]) == list(arguments):
                    return declaring
                # An override is associated with its original declaring
                # group; it must not hide deeper exact overloads merely
                # because its signature accepts a boxed scalar.
                # Scalar binding does not yet model every constant or
                # target-typed conversion. For nonidentity object boxing or
                # optional named arguments, require a single nearest
                # arity-compatible method, not merely a presumed best
                # member in a competing overload group.
                if (typed and len(candidates) == 1 and not override_candidate and
                        typed_nearest_object_arguments_match(signature, arguments)):
                    return declaring
            return None

        def noninvocable_integer_property_destination(receiver, receiver_reference, name, arguments, count):
            """Explicit new-instance call through an exact non-invocable source property."""
            from csharp_receiver_binding import generic_parts
            if (count != 2 or arguments is None or list(arguments) != ['object', 'object'] or
                    any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
                    getattr(arguments, 'type_arguments', ()) or receiver not in bindings.classes or
                    bindings.type_parameters.get(receiver) or '<' in receiver_reference[1] or
                    name.removeprefix('.') in {'Equals', 'GetHashCode', 'GetType', 'ToString'}):
                return None
            current, reference, visited, crossed = receiver, receiver_reference, set(), False
            while current:
                if (current in visited or current not in bindings.classes or current in bindings.incomplete_type_bases or
                        (current, name.removeprefix('.')) in bindings.nested_names):
                    return None
                visited.add(current)
                slots = bindings.type_parameters.get(current, ())
                parts = generic_parts(reference[1])
                if slots:
                    if (not parts or len(parts[1]) != len(slots) or
                            not all(slot.startswith('global::') and not any(c in slot for c in '!~?<>[]') and
                                    bindings.exact_pair_slot(receiver, slot) for slot in parts[1])):
                        return None
                elif parts:
                    return None
                group = methods.get((current, name), ())
                if (current, name) in nonmethods:
                    # In method-invocation lookup a simple Int32 property
                    # is not invocable. Do not skip a delegate, dynamic,
                    # field, event, nested type or unknown property.
                    declarations = [(n, kind) for n, kind, *_ in rows_by_owner.get(current, ()) if n == name]
                    prop = bindings.scalar_members.get((current, name.removeprefix('.')))
                    if (crossed or not slots or group or declarations != [(name, 'Property')] or
                            not prop or prop[:4] != ('int', False, True, True)):
                        return None
                    crossed = True
                elif group:
                    if not crossed or slots or len(group) != 1:
                        return None
                    symbol = group[0]
                    row = rows_by_owner[current][symbol]
                    key = current, *row[2:5]
                    info, sig = method_info.get(key, {}), all_signatures.get(key)
                    if (not info.get('public') or not info.get('inherited') or info.get('static') or
                            not info.get('supported') or info.get('arity') or info.get('override') or
                            not sig or sig.generic_arity or sig.params or sig.constraints or any(sig.modes) or
                            len(sig) != 3 or list(sig[:2]) != list(arguments) or not sig.optional[2] or
                            not sig[2].startswith('@global::') or any(c in sig[2] for c in '!~?<>[]') or
                            bindings.resolve((current, sig[2][1:])) not in bindings.classes):
                        return None
                    return current if select_overload(arguments, [symbol], {symbol: sig},
                                                       require_scalar=True, bindings=bindings) == symbol else None
                base = bindings.bases.get(current)
                reference = bindings.substitute(reference, base)
                if not reference:
                    return None
                current = bindings.resolve(reference, base=True)
            return None

        def exact_base_override_destination(caller, name, arguments, count):
            # A base-qualified call bypasses the caller's own override. A
            # complete source chain of exact override signatures denotes the
            # nearest concrete base implementation, not its original virtual.
            if (caller not in bindings.classes or caller in bindings.incomplete_type_bases or
                    bindings.type_parameters.get(caller) or not arguments or len(arguments) != count or
                    any(type(value) is not str or value not in PRIMITIVES for value in arguments) or
                    any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
                    getattr(arguments, 'type_arguments', ())):
                return None
            current = bindings.resolve(bindings.bases.get(caller), base=True)
            seen, chain = {caller}, []
            while current:
                if (current in seen or current not in bindings.classes or
                        current in bindings.incomplete_type_bases or bindings.type_parameters.get(current) or
                        (current, name) in nonmethods or (current, name.removeprefix('.')) in bindings.nested_names):
                    return None
                seen.add(current)
                group = methods.get((current, name), ())
                if group:
                    applicable = []
                    for target in group:
                        key = current, *rows_by_owner[current][target][2:5]
                        info, sig = method_info.get(key, {}), all_signatures.get(key)
                        bounds = info.get('parameter_range')
                        if bounds is None:
                            return None
                        if not bounds[0] <= count <= bounds[1]:
                            continue
                        if (not info.get('supported') or not info.get('inherited') or info.get('static') or
                                info.get('arity') or sig is None or sig.params or sig.constraints or
                                any(sig.modes) or any(sig.optional) or list(sig) != list(arguments)):
                            return None
                        applicable.append(info)
                    if len(applicable) != 1:
                        return None
                    chain.append((current, applicable[0]))
                if current not in bindings.base_types:
                    break
                reference = bindings.bases.get(current)
                parent = bindings.resolve(reference, base=True)
                if not parent:
                    if (reference and reference[1].startswith('external::') and
                            bindings.external_extension_safe(reference, name.removeprefix('.'))):
                        break
                    return None
                current = parent
            if (len(chain) >= 2 and not chain[0][1].get('abstract') and
                    all(info.get('override') for _, info in chain[:-1]) and chain[-1][1].get('virtual_origin')):
                return chain[0][0]
            return None

        def inapplicable_source_groups_destination(caller, name, arguments, count, static_context):
            # A nearer method group hides deeper overloads only if applicable.
            # Cross it only when every ordinary declaration is ruled out by
            # exact positional count or a proved string conversion mismatch.
            if (static_context or not arguments or len(arguments) != count or
                    any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
                    getattr(arguments, 'type_arguments', ())):
                return None
            current, visited = caller, set()
            while current:
                if (current in visited or current not in bindings.classes or
                        current in bindings.incomplete_type_bases or bindings.type_parameters.get(current) or
                        (current, name) in nonmethods or (current, name.removeprefix('.')) in bindings.nested_names):
                    return None
                visited.add(current)
                candidates = {}
                for target in methods.get((current, name), ()):
                    row = rows_by_owner[current][target]
                    key = current, row[2], row[3], row[4]
                    info = method_info.get(key, {})
                    bounds, signature = info.get('parameter_range'), all_signatures.get(key)
                    if (not bounds or not info.get('supported') or info.get('static') or info.get('arity') or
                            (current != caller and not info.get('inherited')) or signature is None or
                            signature.params or any(signature.modes) or
                            any('!' in t or '~' in t or t.startswith('?') for t in signature)):
                        return None
                    if not bounds[0] <= count <= bounds[1]:
                        continue
                    if any(actual == 'string' and (formal in PRIMITIVES - {'string', 'object'} or
                           bindings.impossible_scalar_external_nominal_conversion(actual, formal))
                           for actual, formal in zip(arguments, signature)):
                        continue
                    candidates[target] = signature
                if candidates:
                    if current == caller:
                        return None  # Existing own-group lookup handles this case.
                    chosen = select_overload(arguments, list(candidates), candidates,
                                             require_scalar=True, bindings=bindings)
                    if chosen is not None and list(candidates[chosen][:count]) == list(arguments):
                        return current
                    return None  # Unknown conversion or no exact winner must not hide this group.
                if current not in bindings.base_types:
                    return None
                current = bindings.resolve(bindings.bases.get(current), base=True)
            return None

        def static_count_mismatch_destination(caller, name, arguments, count):
            # In a static source method the nearest same-name group may have
            # only fewer/more positional parameters, while an inherited static
            # declaration is applicable. Do not infer a conversion or skip a
            # generic/params/unknown group. Only an exact, unique inherited
            # signature (including explicit out mode) can establish this edge.
            modes = list(getattr(arguments, 'modes', ()) or [''] * count)
            if (not arguments or len(arguments) != count or len(modes) != count or
                    any(getattr(arguments, 'names', ())) or getattr(arguments, 'type_arguments', ()) or
                    any(mode not in ('', 'out') for mode in modes) or
                    any(type(value) is not str or value == 'null' or value.startswith(('?', '!', '~'))
                        for value in arguments)):
                return None
            current, visited, crossed = caller, set(), False
            while current:
                if (current in visited or current not in bindings.classes or
                        current in bindings.incomplete_type_bases or bindings.type_parameters.get(current) or
                        (current, name) in nonmethods or (current, name.removeprefix('.')) in bindings.nested_names):
                    return None
                visited.add(current)
                group = methods.get((current, name), ())
                candidates = {}
                for target in group:
                    row = rows_by_owner[current][target]
                    key = current, row[2], row[3], row[4]
                    info = method_info.get(key, {})
                    bounds, signature = info.get('parameter_range'), all_signatures.get(key)
                    if (not bounds or not info.get('supported') or not info.get('static') or info.get('arity') or
                            current != caller and not info.get('inherited') or signature is None or
                            signature.params or signature.generic_arity or
                            any('!' in t or '~' in t or t.startswith('?') for t in signature)):
                        return None
                    if bounds[0] <= count <= bounds[1]:
                        candidates[target] = signature
                if candidates:
                    if current == caller or not crossed or len(candidates) != 1:
                        return None
                    target, signature = next(iter(candidates.items()))
                    if (list(signature) != list(arguments) or list(signature.modes) != modes or
                            any(signature.optional)):
                        return None
                    chosen = select_overload(arguments, [target], candidates,
                                             require_scalar=True, bindings=bindings)
                    return current if chosen == target else None
                crossed |= bool(group)
                if current not in bindings.base_types:
                    return None
                current = bindings.resolve(bindings.bases.get(current), base=True)
            return None

        edges = []
        same_name_call_sites = {(file, receiver[1][2][2], receiver[1][2][3], owner)
                                for receiver, name, owner, file, *_ in accesses
                                if receiver[0] == 'unqualified' and name in bindings.simple_type_names
                                and receiver[1][2] and receiver[1][2][1]}
        value_call_sites = set()
        external_value_call_sites = set()
        for target_owner, target, owner, file, line, column, enclosing_line, enclosing_column, arguments, receiver_kind, arity, count in calls:
            if isinstance(target_owner, tuple) and target_owner[0] in ('extension', 'array_extension', 'array_lambda_extension',
                                                                     'strict_scalar_extension', 'scoped_substring_extension', 'sequence_extension', 'nominal_result_extension', 'verified_selector_extension', 'nullable_extension'):
                if target_owner[0] == 'verified_selector_extension':
                    location = target_owner[1]
                elif target_owner[0] == 'nullable_extension':
                    location = extensions.resolve_nullable(*target_owner[1], bindings)
                elif target_owner[0] == 'nominal_result_extension':
                    name, actual, count, namespaces, arguments = target_owner[1]
                    location = extensions.resolve_external_nominal(name, actual, count, namespaces, arguments, bindings)
                elif target_owner[0] == 'sequence_extension':
                    location = extensions.resolve_string_sequence(*target_owner[1], bindings)
                elif target_owner[0] == 'array_lambda_extension':
                    outer, count, namespaces, safe, name, kind, values = target_owner[1]
                    location = (extensions.resolve(name, kind, len(values), namespaces, values, bindings=bindings,
                                                   require_applicable=bool(values))
                                if extensions.resolve_array(outer, count, namespaces, safe) else None)
                else:
                    location = (extensions.resolve_array(*target_owner[1]) if target_owner[0] == 'array_extension'
                                else extensions.resolve(*target_owner[1], bindings=bindings,
                                                        require_applicable=target_owner[0] in ('strict_scalar_extension', 'scoped_substring_extension'),
                                                        scoped_verified=target_owner[0] == 'scoped_substring_extension'))
                if location:
                    target_owner, target_file, target_line, target_column = location
                    target_id = ids.get((target_owner, target_file, target_line, target_column))
                    enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                    if target_id is not None and enclosing is not None:
                        edges.append((target_owner, target_id, owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_nested_open_call':
                declaring = target_owner[1]
                candidates = []
                for candidate in methods.get((declaring, target), ()):
                    row = rows_by_owner[declaring][candidate]
                    key = declaring, *row[2:5]
                    info = method_info.get(key, {})
                    bounds = info.get('parameter_range')
                    if info.get('arity') == arity and (not bounds or bounds[0] <= count <= bounds[1]):
                        candidates.append(candidate)
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if len(candidates) == 1 and enclosing is not None:
                    edges.append((declaring, candidates[0], owner, enclosing, file, line, column, 0))
                continue
            # Keep the shared declaration-signature index intact for later deferred calls.
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_same_name_local_static_concat':
                declaring = bindings.resolve(target_owner[1])
                group = methods.get((declaring, target), ())
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if (declaring in bindings.classes and declaring not in bindings.base_types and
                        len(group) == 1 and enclosing is not None and (declaring, target) not in nonmethods and
                        (declaring, target[1:]) not in bindings.nested_names):
                    row = rows_by_owner[declaring][group[0]]
                    key = declaring, *row[2:5]
                    info, signature = method_info.get(key, {}), all_signatures.get(key)
                    if (info.get('public') and info.get('static') and info.get('supported') and
                            signature and list(signature) == ['string'] and not signature.generic_arity and
                            not signature.params and not signature.constraints and not any(signature.modes) and
                            count == 1 and list(arguments or ()) == ['string']):
                        # The entire ordinary signature is supplied. A
                        # default on this one string formal is unused.
                        edges.append((declaring, group[0], owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_field_instance_positional':
                declaring = target_owner[1]
                group = methods.get((declaring, target), ())
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if (declaring != owner or len(group) != 1 or enclosing is None or
                        (declaring, target) in nonmethods or (declaring, target[1:]) in bindings.nested_names):
                    continue
                row = rows_by_owner[declaring][group[0]]
                key = declaring, *row[2:5]
                info, signature = method_info.get(key, {}), all_signatures.get(key)
                if (info.get('static') or info.get('override') or not info.get('supported') or
                        signature is None or signature.generic_arity or signature.params or signature.constraints or
                        any(signature.modes) or any(signature.optional) or list(signature) != list(arguments)):
                    continue
                edges.append((declaring, group[0], owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] in ('verified_field_static_out', 'verified_field_static_positional'):
                declaring = target_owner[1]
                if (declaring, target) in nonmethods:
                    continue
                candidates = methods.get((declaring, target), ())
                candidate_group_signatures = {}
                for candidate in candidates:
                    row = rows_by_owner[declaring][candidate]
                    key = declaring, *row[2:5]
                    signature = all_signatures.get(key)
                    if (not signature or signature.generic_arity or signature.params or any(signature.optional) or
                            not method_info.get(key, {}).get('static')):
                        break
                    candidate_group_signatures[candidate] = signature
                else:
                    selected = select_overload(arguments, list(candidate_group_signatures), candidate_group_signatures,
                                               require_scalar=True, bindings=bindings)
                    enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                    if (selected is not None and enclosing is not None and
                            (target_owner[0] == 'verified_field_static_out' or
                             list(candidate_group_signatures[selected]) == arguments and
                             not any(candidate_group_signatures[selected].modes))):
                        edges.append((declaring, selected, owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_method_group_role_shadow':
                declaring = target_owner[1]
                group = methods.get((declaring, target), ())
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if (declaring != owner or not group or enclosing is None or
                        (declaring, target) in nonmethods or (declaring, target[1:]) in bindings.nested_names):
                    continue
                if len(group) > 1:
                    # The lexical method-role proof is independent of
                    # overload ranking. With one exact CLR class argument,
                    # an own full identity signature beats every supported
                    # nonidentity conversion, even an optional competitor.
                    value = arguments[0] if arguments and len(arguments) == 1 else None
                    if (not value or not value.startswith('@external::') or
                            not bindings.exact_closed_nominal_slot(owner,value[1:]) or
                            bindings.external_types.get(value[11:],(None,))[0] != 'class' or
                            value[11:] in bindings.types):
                        continue
                    role_signatures = {}
                    for candidate in group:
                        row = rows_by_owner[declaring][candidate]
                        key = declaring,*row[2:5]
                        info, signature = method_info.get(key,{}),all_signatures.get(key)
                        if (info.get('static') or info.get('override') or not info.get('supported') or
                                signature is None or signature.generic_arity or signature.params or signature.constraints or
                                any(signature.modes) or any('!' in t or '~' in t or t.startswith('?') for t in signature)):
                            break
                        role_signatures[candidate] = signature
                    else:
                        winner = exact_external_identity_winner(arguments,group,role_signatures,bindings)
                        if (winner is not None and list(role_signatures[winner]) == list(arguments) and
                                not any(role_signatures[winner].optional)):
                            edges.append((declaring,winner,owner,enclosing,file,line,column,0))
                    continue
                row = rows_by_owner[declaring][group[0]]
                key = declaring, *row[2:5]
                info, signature = method_info.get(key, {}), all_signatures.get(key)
                if (info.get('static') or info.get('override') or not info.get('supported') or
                        signature is None or signature.generic_arity or signature.params or signature.constraints or
                        any(signature.modes) or any(signature.optional) or list(signature) != list(arguments)):
                    continue
                edges.append((declaring, group[0], owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_type_shadow_array':
                declaring = target_owner[1]
                if (declaring, target) in nonmethods or (declaring, target[1:]) in bindings.nested_names:
                    continue
                candidate_group_signatures = {}
                for candidate in methods.get((declaring, target), ()):
                    row = rows_by_owner[declaring][candidate]
                    key = declaring, *row[2:5]
                    signature = all_signatures.get(key)
                    if (not signature or signature.generic_arity or signature.params or any(signature.modes) or
                            method_info.get(key, {}).get('static') or
                            not method_info.get(key, {}).get('supported')):
                        break
                    candidate_group_signatures[candidate] = signature
                else:
                    selected = select_overload(arguments, list(candidate_group_signatures), candidate_group_signatures, require_scalar=True, bindings=bindings)
                    enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                    if selected is not None and list(candidate_group_signatures[selected]) == arguments and enclosing is not None:
                        edges.append((declaring, selected, owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_source_slot_callback':
                declaring, actual_reference, signature, bound, action_name = target_owner[1]
                group = methods.get((declaring,target), ())
                action = bindings.source_action_methods.get((declaring,action_name))
                action_group = methods.get((declaring,'.' + action_name), ())
                if (bindings.resolve(actual_reference) == declaring and len(group) == 1 and
                        action and len(action_group) == 1 and bindings.substitute(actual_reference,(declaring,action[0])) == bound and
                        bindings.method_owner(declaring,'.' + action_name,methods,nonmethods,'typed') == declaring and
                        bindings.source_slot_callback_methods.get((declaring,target.removeprefix('.'))) == signature and
                        bindings.substitute(actual_reference,(declaring,signature[0])) == bound and
                        bindings.method_owner(declaring,target,methods,nonmethods,'typed') == declaring):
                    candidate = group[0]
                    row = rows_by_owner[declaring][candidate]
                    info = method_info.get((declaring,*row[2:5]), {})
                    action_row = rows_by_owner[declaring][action_group[0]]
                    action_info = method_info.get((declaring,*action_row[2:5]), {})
                    enclosing = ids.get((owner,file,enclosing_line,enclosing_column))
                    if (enclosing is not None and info.get('public') and not info.get('static') and not info.get('arity') and
                            info.get('parameter_range') == (1,len(signature)) and
                            (owner == declaring or action_info.get('public')) and not action_info.get('static') and
                            not action_info.get('arity') and action_info.get('parameter_range') == (1,1)):
                        edges.append((declaring,candidate,owner,enclosing,file,line,column,0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_source_action':
                declaring, actual_reference = target_owner[1]
                # The collector proved exact closed receiver and contextual
                # Action<T> applicability. Confirm its unique source group
                # after the complete constructed CLI base lookup.
                group = methods.get((declaring, target), ())
                action = bindings.source_action_methods.get((declaring, target.removeprefix('.')))
                if (bindings.resolve(actual_reference) == declaring and action and len(group) == 1 and
                        bindings.method_owner(declaring, target, methods, nonmethods, 'typed') == declaring):
                    candidate = group[0]
                    row = rows_by_owner[declaring][candidate]
                    info = method_info.get((declaring, *row[2:5]), {})
                    enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                    if (enclosing is not None and not info.get('static') and not info.get('arity') and
                            info.get('parameter_range') == (1, 1) and (owner == declaring or info.get('public'))):
                        edges.append((declaring, candidate, owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_array_callback':
                # The containing array overload selected this exact argument
                # vector, and the callback proof excluded competing signatures.
                declaring = target_owner[1]
                exact = []
                for candidate in methods.get((declaring, target), ()):
                    row = rows_by_owner[declaring][candidate]
                    signature = all_signatures.get((declaring, *row[2:5]))
                    if (signature and list(signature) == arguments and not signature.generic_arity and
                            not signature.params and not any(signature.modes)):
                        # All formals, including optional ones, were proved
                        # supplied by the enclosing callback selection.
                        exact.append(candidate)
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if len(exact) == 1 and enclosing is not None:
                    edges.append((declaring, exact[0], owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'verified_operator_parameter_call':
                declaring = target_owner[1]
                group = methods.get((declaring, target), ())
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if (declaring != owner or len(group) != 1 or enclosing is None or
                        (declaring, target) in nonmethods or (declaring, target.removeprefix('.')) in bindings.nested_names):
                    continue
                row = rows_by_owner[declaring][group[0]]
                key = declaring, *row[2:5]
                info, signature = method_info.get(key, {}), all_signatures.get(key)
                if (not info.get('public') or info.get('static') or info.get('override') or
                        not info.get('supported') or signature is None or signature.generic_arity or
                        signature.params or signature.constraints or any(signature.modes) or
                        list(signature) != list(arguments)):
                    continue
                edges.append((declaring, group[0], owner, enclosing, file, line, column, 0))
                continue
            if isinstance(target_owner, tuple) and target_owner[0] == 'local':
                local_owner, local_file, local_line, local_column = target_owner[1]
                target_id = ids.get((local_owner, local_file, local_line, local_column))
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if target_id is not None and enclosing is not None:
                    edges.append((local_owner, target_id, owner, enclosing, file, line, column, 0))
                continue
            filtered_lookup = False
            if (arity is None and arguments is not None and isinstance(target_owner, tuple) and
                    target_owner[0] == 'lookup' and target_owner[1][2] in ('unqualified', 'this')):
                current, visited = target_owner[1][0], set()
                while current and current not in visited:
                    if (current, target) in return_only_groups:
                        filtered_lookup = True
                        break
                    visited.add(current)
                    current = bindings.resolve(bindings.bases.get(current), base=True)
            lookup_methods = (implicit_arity_groups if filtered_lookup else methods) if arity is None else explicit_arity_groups.get(arity, {})
            lookup_nonmethods = nonmethods if arity is None else generic_nonmethods
            source_tuple_item = isinstance(target_owner, tuple) and target_owner[0] == 'source_tuple_item'
            if source_tuple_item and (arity is not None or arguments is None or len(arguments) != 1 or
                    type(arguments[0]) is not str or not arguments[0].startswith('@global::') or
                    any(c in arguments[0] for c in ('!', '~', '?', '<', chr(96))) or
                    bindings.resolve(('', arguments[0][1:])) not in bindings.classes or
                    any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
                    getattr(arguments, 'type_arguments', ())):
                continue
            receiver_reference = None
            if isinstance(target_owner, tuple) and target_owner[0] in ('type', 'member', 'chain', 'element', 'iteration',
                                                                         'call_result', 'source_indexer_result', 'source_tuple_item'):
                receiver_reference = receiver_ref(target_owner, owner)
            is_base = receiver_kind == 'base'
            lookup_mode, static_context = None, False
            typed_nearest_exact = False
            base_nearest_exact = False
            lexical_outer_exact = False
            static_nearest_exact = False
            exact_source_out = isinstance(target_owner, tuple) and target_owner[0] == 'source_out_type'
            constrained_type = isinstance(target_owner, tuple) and target_owner[0] == 'constrained_type'
            if isinstance(target_owner, tuple):
                if target_owner[0] == 'recursive_class_constraint':
                    reference = target_owner[1]
                    declaring = bindings.resolve(reference)
                    group = methods.get((declaring, target), ())
                    enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                    if (declaring != owner or len(group) != 1 or enclosing is None or
                            (declaring, target) in nonmethods or
                            (declaring, target.removeprefix('.')) in bindings.nested_names or
                            arity is not None or arguments is None or len(arguments) != count or
                            any(type(value) is not str or value not in PRIMITIVES for value in arguments) or
                            any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ())) or
                            getattr(arguments, 'type_arguments', ())):
                        continue
                    row = rows_by_owner[declaring][group[0]]
                    key = declaring, *row[2:5]
                    info, signature = method_info.get(key, {}), all_signatures.get(key)
                    if (not info.get('public') or info.get('static') or info.get('override') or
                            not info.get('supported') or signature is None or signature.generic_arity or
                            signature.params or signature.constraints or any(signature.optional) or
                            any(signature.modes) or list(signature) != list(arguments)):
                        continue
                    edges.append((declaring, group[0], owner, enclosing, file, line, column, 0))
                    continue
                if constrained_type:
                    receiver_reference = target_owner[1]
                    lookup_mode = 'typed'
                    target_owner = bindings.method_owner(bindings.resolve(receiver_reference), target, lookup_methods, lookup_nonmethods, lookup_mode)
                elif exact_source_out:
                    # A complete own source out group, used only after full
                    # closed-signature applicability. An applicable derived
                    # declaration precedes an external base overload.
                    receiver_reference = target_owner[1]
                    target_owner = bindings.resolve(receiver_reference)
                    lookup_mode = 'typed'
                elif target_owner[0] == 'lookup':
                    owner_key, _, lookup_mode, static_context, *imports = target_owner[1]
                    target_owner = bindings.method_owner(owner_key, target, lookup_methods, lookup_nonmethods, lookup_mode)
                    if not target_owner and lookup_mode in ('unqualified', 'this') and arity is None and count is not None:
                        target_owner = nearest_exact_inherited_destination(owner_key, target, arguments, count, static_context)
                        if not target_owner and not (imports and imports[0]):
                            target_owner = inapplicable_source_groups_destination(
                                owner_key, target, arguments, count, static_context)
                            if not target_owner and arguments is None and lookup_mode == 'unqualified':
                                scoped_values = scoped_inherited_arguments.get((file,line,column,owner))
                                if scoped_values:
                                    target_owner = inapplicable_source_groups_destination(
                                        owner_key,target,scoped_values,count,static_context)
                                    if target_owner:
                                        arguments = scoped_values
                            if not target_owner and static_context and lookup_mode == 'unqualified':
                                target_owner = static_count_mismatch_destination(
                                    owner_key, target, arguments, count)
                    if (not target_owner and lookup_mode == 'unqualified' and arity is None and
                            not filtered_lookup and not (imports and imports[0])):
                        target_owner = lexical_outer_static_destination(owner_key, target, arguments, count)
                        lexical_outer_exact = bool(target_owner)
                    if (not target_owner and lookup_mode == 'unqualified' and imports and imports[0] and
                            owner_key not in bindings.base_types and (owner_key, target) not in methods and
                            (owner_key, target) not in nonmethods and owner_key + '+' + target[1:] not in bindings.types):
                        imported = [bindings.resolve(reference) for reference in imports[0]]
                        candidates = {item for item in imported if (item, target) in methods or (item, target) in nonmethods}
                        if all(imported) and len(candidates) == 1:
                            candidate = candidates.pop()
                            if (candidate, target) in methods and (candidate, target) not in nonmethods:
                                target_owner = candidate
                                lookup_mode = 'static_type'
                    if (not target_owner and lookup_mode in ('unqualified', 'this') and
                            (owner_key, target) not in nonmethods):
                        own = (lookup_methods if filtered_lookup else methods).get((owner_key, target), [])
                        if arity is None:
                            own = [i for i in own if not scalar_cannot_infer(arguments, method_info.get(
                                (owner_key, *rows_by_owner[owner_key][i][2:5]), {}).get('inference_blockers', ()))]
                        if arity is not None:
                            own = [i for i in own if method_info.get((owner_key, *rows_by_owner[owner_key][i][2:5]), {}).get('arity') == arity]
                        own_signatures = {}
                        for i in own:
                            row = rows_by_owner[owner_key][i]
                            key = owner_key, row[2], row[3], row[4]
                            info = method_info.get(key, {})
                            signature = generic_signatures.get(key) if arity is not None else all_signatures.get(key)
                            if ((arity is None and not info.get('supported')) or
                                    lookup_mode == 'this' and info.get('static') or
                                    static_context and not info.get('static')):
                                break
                            own_signatures[i] = signature
                        else:
                            single_by_arity = False
                            if len(own) == 1 and arguments is None and owner_key not in bindings.base_types:
                                row = rows_by_owner[owner_key][own[0]]
                                info = method_info.get((owner_key, *row[2:5]), {})
                                bounds = info.get('parameter_range')
                                single_by_arity = (not info.get('arity') and bounds and
                                                   count is not None and bounds[0] <= count <= bounds[1])
                            if own and (single_by_arity or select_overload(arguments, own, own_signatures,
                                                                          require_scalar=True, bindings=bindings) is not None):
                                target_owner = owner_key
                elif target_owner[0] == 'local_static_getter':
                    owner_key, spelling, qualifier_ref, getter = target_owner[1]
                    getter_owner = bindings.resolve(qualifier_ref)
                    reference = None
                    if (arguments is not None and getter_owner in bindings.classes and
                            not bindings.type_parameters.get(getter_owner) and
                            bindings.unshadowed_qualifier(owner_key, spelling, methods, nonmethods) and
                            (getter_owner, getter) in bindings.assembly_static_readable):
                        reference = bindings.static_chain_reference(qualifier_ref, (getter,), owner_key)
                    value_owner = bindings.resolve(reference)
                    if (not reference or value_owner not in bindings.classes or
                            bindings.type_parameters.get(value_owner) or any(c in reference[1] for c in '<!~?[')):
                        continue
                    lookup_mode = 'typed'
                    receiver_reference = reference
                    target_owner = bindings.method_owner(value_owner, target, lookup_methods, lookup_nonmethods, lookup_mode)
                elif target_owner[0] == 'qualified_receiver':
                    owner_key, spelling, names, reference, root_reference, instance = target_owner[1]
                    if bindings.member_owner(owner_key, '.' + spelling, methods, nonmethods):
                        chain = ('chain', (('member', (owner_key, spelling)), names, owner_key)) if instance else None
                        target_owner = bindings.resolve_receiver(chain) if chain else None
                        if (target_owner and arguments is not None and not arguments and arity is None):
                            receiver_reference = receiver_ref(chain, owner)
                            # The existing chain resolution proved each
                            # readable source member; retain its exact final
                            # type for nonpublic zero-argument access only.
                        lookup_mode = 'typed'
                    elif (bindings.unshadowed_qualifier(owner_key, spelling, methods, nonmethods) and
                          (member := bindings.static_chain_reference(root_reference, names, owner_key))):
                        target_owner = bindings.method_owner(bindings.resolve(member), target, lookup_methods, lookup_nonmethods, 'typed')
                        lookup_mode = 'typed'
                    elif owner_key in bindings.base_types or (owner_key, '.' + spelling) in methods:
                        target_owner = None
                    else:
                        target_owner = bindings.resolve(reference)
                        lookup_mode = 'static_type'
                        if target_owner:
                            target_owner = bindings.method_owner(target_owner, target, lookup_methods, lookup_nonmethods, lookup_mode)
                elif target_owner[0] in ('name', 'static_type'):
                    if target_owner[0] == 'name':
                        owner_key, spelling, reference, instance = target_owner[1]
                        if bindings.member_owner(owner_key, '.' + spelling, methods, nonmethods):
                            same = same_name_instance_type(owner_key, spelling, reference)
                            if same:
                                target_owner, lookup_mode = same_name_method_mode(same, target)
                                if not instance and lookup_mode != 'static_type':
                                    target_owner = None
                            else:
                                member_receiver = ('member', (owner_key, spelling)) if instance else None
                                target_owner = bindings.resolve_receiver(member_receiver)
                                if target_owner:
                                    receiver_reference = receiver_ref(member_receiver, owner)
                                # Resolve inherited groups before filtering arity and
                                # applicability. The previous late lookup skipped
                                # parameter bounds and retained unrelated overloads.
                                if target_owner and (target_owner, target) not in methods:
                                    lookup_mode = 'typed'
                                    target_owner = bindings.method_owner(target_owner, target, lookup_methods, lookup_nonmethods, lookup_mode)
                        else:
                            target_owner = (bindings.resolve(reference) if bindings.unshadowed_qualifier(
                                owner_key, spelling, methods, nonmethods) else None)
                            lookup_mode = 'static_type'
                    else:
                        target_owner = bindings.resolve(target_owner[1])
                        lookup_mode = 'static_type'
                    if lookup_mode == 'static_type' and target_owner:
                        static_receiver = target_owner
                        target_owner = bindings.method_owner(target_owner, target, lookup_methods, lookup_nonmethods, 'typed')
                        if not target_owner and arity is None and not filtered_lookup:
                            target_owner = nearest_exact_static_destination(static_receiver, target, arguments, count)
                            static_nearest_exact = bool(target_owner)
                else:
                    if target_owner[0] in ('chain', 'element', 'type', 'member', 'iteration', 'linq_iteration',
                                                'call_result', 'source_indexer_result', 'source_tuple_item'):
                        lookup_mode = 'typed'
                    target_owner = receiver_target(target_owner, owner)
                    if lookup_mode == 'typed' and target_owner:
                        receiver_owner = target_owner
                        target_owner = bindings.method_owner(target_owner, target, lookup_methods, lookup_nonmethods, lookup_mode)
                        if (not target_owner and arity is None and not is_base and count is not None and
                                receiver_reference and '<' in receiver_reference[1]):
                            target_owner = closed_generic_own_scalar_destination(
                                receiver_owner, receiver_reference, target, arguments, count)
                            typed_nearest_exact = bool(target_owner)
                        if (not target_owner and arity is None and not is_base and count is not None and
                                receiver_reference and bindings.resolve(receiver_reference) == receiver_owner and
                                '<' not in receiver_reference[1] and not receiver_owner.startswith('file:')):
                            nearest_arguments = (arguments if arguments is not None else
                                                 nearest_using_arguments.get((file, line, column, owner)))
                            target_owner = nearest_exact_inherited_destination(
                                receiver_owner, target, nearest_arguments, count, False, typed=True)
                            if (not target_owner and receiver_kind == 'object_creation_expression' and
                                    arguments is not None):
                                target_owner = noninvocable_integer_property_destination(
                                    receiver_owner, receiver_reference, target, arguments, count)
                            typed_nearest_exact = bool(target_owner)
                            if typed_nearest_exact:
                                arguments = nearest_arguments
                    if is_base and target_owner and (target_owner, target) not in methods:
                        lookup_mode = 'base'
                        target_owner = bindings.method_owner(owner, target, lookup_methods, lookup_nonmethods, lookup_mode)
                        enclosing_info = method_info.get((owner, file, enclosing_line, enclosing_column))
                        if target_owner is None and arity is None and enclosing_info and not enclosing_info.get('static'):
                            target_owner = exact_base_override_destination(owner, target, arguments, count)
                            base_nearest_exact = bool(target_owner)
                if not target_owner:
                    continue
            if getattr(arguments, 'nested_lambda_capture', False) and not lexical_outer_exact:
                continue
            if hasattr(arguments, 'guarded_out_callback') and (
                    lookup_mode != 'typed' or target_owner != arguments.guarded_out_callback or
                    len(methods.get((target_owner, target), ())) != 1):
                continue
            if hasattr(arguments, 'captured_loop_scalar') and (
                    lookup_mode != 'typed' or target_owner != arguments.captured_loop_scalar):
                continue
            targets = (lookup_methods if filtered_lookup else methods).get((target_owner, target), [])
            if arity is None:
                targets = [i for i in targets if not scalar_cannot_infer(arguments, method_info.get(
                    (target_owner, *rows_by_owner[target_owner][i][2:5]), {}).get('inference_blockers', ()))]
            if count is not None:
                targets = [i for i in targets if not (bounds := method_info.get(
                    (target_owner, *rows_by_owner[target_owner][i][2:5]), {}).get('parameter_range'))
                    or bounds[0] <= count <= bounds[1]]
            if arity is not None:
                targets = [i for i in targets if method_info.get(
                    (target_owner, *rows_by_owner[target_owner][i][2:5]), {}).get('arity') == arity]
            enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
            if not targets and not lookup_mode and not is_base:
                lookup_mode = 'this' if receiver_kind == 'this' else 'typed'
                target_owner = bindings.method_owner(target_owner, target, lookup_methods, lookup_nonmethods, lookup_mode)
                targets = (lookup_methods if filtered_lookup else methods).get((target_owner, target), [])
            if arguments is not None:
                targets = [i for i in targets if not incompatible_leading_argument(
                    arguments, method_info.get((target_owner, *rows_by_owner[target_owner][i][2:5]), {}).get(
                        'first_parameter'), bindings)]
            # A private static method is not an accessible candidate
            # from a different, unrelated top-level type declaration.
            # Keep lexical family access (nested/containing) and unknown
            # declarations conservative. If filtering changes the group,
            # require full argument applicability rather than arity alone.
            static_access_filtered = False
            if (lookup_mode == 'static_type' and target_owner != owner and arguments is not None and
                    owner in bindings.classes and target_owner in bindings.classes and
                    '+' not in owner and '+' not in target_owner and
                    not owner.startswith('file:') and not target_owner.startswith('file:') and
                    not bindings.type_parameters.get(target_owner)):
                def inaccessible_private_static(i):
                    key = target_owner, *rows_by_owner[target_owner][i][2:5]
                    info, signature = method_info.get(key, {}), all_signatures.get(key)
                    return (info.get('static') and info.get('lexical_private') and
                            not info.get('assembly_accessible') and info.get('supported') and signature is not None)
                accessible = [i for i in targets if not inaccessible_private_static(i)]
                static_access_filtered = len(accessible) != len(targets)
                targets = accessible
            typed_internal_exact = False
            typed_private_exact = False
            typed_own_params_exact = False
            accessibility = None
            if lookup_mode and targets:
                def info_key(i):
                    row = rows_by_owner[target_owner][i]
                    return target_owner, row[2], row[3], row[4]

                infos = [method_info.get(info_key(i), {}) for i in targets]
                # An unqualified call from a static method still participates
                # in overload resolution against instance declarations. Do
                # not discard those candidates merely because of their mode.
                # A unique exact closed external-identity winner across the
                # full applicable source group can prove that the selected
                # declaration is static without guessing incompatibility.
                if (lookup_mode == 'unqualified' and static_context and target_owner == owner and
                        arity is None and arguments and any(not info.get('static') for info in infos) and
                        all(info.get('supported') for info in infos) and
                        (winner := exact_external_identity_winner(
                            arguments, targets, {i: all_signatures.get(info_key(i)) for i in targets}, bindings))
                        is not None and method_info.get(info_key(winner), {}).get('static')):
                    targets = [winner]
                    infos = [method_info[info_key(winner)]]
                    static_access_filtered = True
                point_vector_exact = bool(lookup_mode == 'typed' and
                    getattr(arguments, 'source_control_point_vector', None) == target_owner and
                    len(targets) == 1 and len(methods.get((target_owner,target), ())) == 1 and
                    infos[0].get('assembly_accessible') and not infos[0].get('static') and
                    not infos[0].get('override') and infos[0].get('supported') and
                    (point_sig := all_signatures.get(info_key(targets[0]))) is not None and
                    len(point_sig) == 3 and not point_sig.generic_arity and not point_sig.params and
                    not point_sig.constraints and not any(point_sig.optional) and not any(point_sig.modes) and
                    list(point_sig[1:]) == list(arguments[1:]) and
                    bindings.exact_source_cli_class_upcast(arguments[0], point_sig[0]))
                if hasattr(arguments, 'source_control_point_vector') and not point_vector_exact:
                    if all(info.get('public') for info in infos):
                        arguments = None  # Preserve prior public method-group behavior.
                    else:
                        continue
                if lookup_mode == 'typed' and any(not info.get('public') for info in infos):
                    # The indexed source declarations share an evaluated
                    # compilation. A nonpublic assembly-accessible method
                    # with one fully proved nominal positional argument can
                    # bind exactly; do not infer protected/private or unknown
                    # overload applicability from arity alone.
                    # A proved effective method constraint is also a
                    # reliable same-compilation receiver. Require an exact
                    # own source signature group and positional arguments;
                    # the overload selector below still proves applicability,
                    # including omitted optional slots, without arity fallback.
                    constrained_internal_exact = bool(
                        constrained_type and receiver_reference and bindings.resolve(receiver_reference) == target_owner and
                        arity is None and arguments is not None and
                        not any(getattr(arguments, 'names', ())) and not any(getattr(arguments, 'modes', ())) and
                        not getattr(arguments, 'type_arguments', ()) and all(
                            info.get('assembly_accessible') and not info.get('static') and
                            (signature := all_signatures.get(info_key(i))) is not None and
                            not signature.generic_arity and not signature.params and not any(signature.modes)
                            for i, info in zip(targets, infos)))
                    typed_internal_exact = point_vector_exact or constrained_internal_exact or bool(arity is None and arguments and len(arguments) == 1 and
                        arguments[0].startswith('@global::') and not any(c in arguments[0] for c in ('<', '!', '~', '?', chr(96))) and
                        bindings.resolve(('', arguments[0][1:])) in bindings.classes and
                        not any(getattr(arguments, 'names', ())) and not any(getattr(arguments, 'modes', ())) and
                        not getattr(arguments, 'type_arguments', ()) and all(
                            info.get('public') or info.get('assembly_accessible') and
                            (signature := all_signatures.get(info_key(i))) is not None and
                            not signature.generic_arity and not signature.params and not any(signature.modes) and
                            list(signature) == list(arguments)
                            for i, info in zip(targets, infos)))
                    # A private instance member is accessible in the
                    # declaring class and its lexical nested classes,
                    # not in arbitrary same-assembly or derived callers.
                    # Require a single own closed signature and exact
                    # static receiver/nominal argument, not arity alone.
                    typed_private_exact = bool(
                        not is_base and not constrained_type and target_owner in bindings.classes and
                        not bindings.type_parameters.get(target_owner) and receiver_reference and
                        bindings.resolve(receiver_reference) == target_owner and '<' not in receiver_reference[1] and
                        (owner == target_owner or owner.startswith(target_owner + '+')) and
                        arity is None and arguments and len(arguments) == 1 and
                        type(arguments[0]) is str and arguments[0].startswith('@global::') and
                        not any(c in arguments[0] for c in ('<', '!', '~', '?', chr(96))) and
                        bindings.resolve(('', arguments[0][1:])) in bindings.classes and
                        not any(getattr(arguments, 'names', ())) and not any(getattr(arguments, 'modes', ())) and
                        not getattr(arguments, 'type_arguments', ()) and len(targets) == 1 and
                        len(methods.get((target_owner, target), ())) == 1 and
                        infos[0].get('lexical_private') and not infos[0].get('static') and
                        not infos[0].get('override') and infos[0].get('supported') and
                        (signature := all_signatures.get(info_key(targets[0]))) is not None and
                        not signature.generic_arity and not signature.params and not any(signature.modes) and
                        list(signature) == list(arguments))
                    # Recover exact zero-, scalar-, multi- and ref/out calls
                    # through the same verified own receiver. Never relax
                    # ambiguity: the entire source method group has one
                    # declaration and both full signature and modes match.
                    if (not is_base and not constrained_type and arity is None and len(targets) == 1 and
                            len(methods.get((target_owner, target), ())) == 1):
                        accessibility = exact_closed_nonpublic_instance_access(
                            arguments, all_signatures.get(info_key(targets[0])), receiver_reference,
                            owner, target_owner, infos[0], bindings)
                        typed_internal_exact |= accessibility == 'assembly'
                        typed_private_exact |= accessibility in ('private', 'protected')
                        if not typed_internal_exact:
                            typed_internal_exact = exact_internal_cli_class_argument(
                                arguments, all_signatures.get(info_key(targets[0])), receiver_reference,
                                target_owner, infos[0], bindings)
                if getattr(arguments, 'own_fixed_capture', False) and accessibility != 'protected':
                    arguments = None
                    typed_internal_exact = typed_private_exact = False
                if getattr(arguments, 'own_params_capture', False):
                    typed_own_params_exact = bool(
                        lookup_mode == 'typed' and owner == target_owner and not is_base and arity is None and
                        receiver_reference and bindings.resolve(receiver_reference) == owner and
                        not bindings.type_parameters.get(owner) and len(targets) == 1 and
                        len(methods.get((owner, target), ())) == 1 and infos[0].get('lexical_protected_virtual') and
                        not infos[0].get('static') and not infos[0].get('override') and
                        (signature := all_signatures.get(info_key(targets[0]))) is not None and
                        signature.params and not signature.generic_arity and not any(signature.modes) and
                        not signature.constraints and list(signature) == ['object[]'])
                    if not typed_own_params_exact:
                        arguments = None  # Preserve the pre-existing behavior outside this exact group.
                implicit_interface_exact = bool(lookup_mode == 'typed' and
                    getattr(arguments, 'interface_callback_nominal', None) == target_owner and
                    bindings.kinds.get(target_owner) == 'interface' and len(targets) == 1 and
                    len(methods.get((target_owner, target), ())) == 1 and infos[0].get('implicit_interface_method') and
                    (iface_sig := all_signatures.get(info_key(targets[0]))) is not None and not iface_sig.generic_arity and
                    not iface_sig.params and not iface_sig.constraints and not any(iface_sig.optional) and
                    not any(iface_sig.modes) and list(iface_sig) == list(arguments))
                if hasattr(arguments, 'interface_callback_nominal') and not implicit_interface_exact:
                    if all(info.get('public') for info in infos):
                        arguments = None  # Keep prior explicit-public interface behavior unchanged.
                    else:
                        continue
                if any((arity is None and not info.get('supported')) or
                       target_owner != owner and not info.get('inherited') and not (typed_private_exact or lexical_outer_exact or implicit_interface_exact) or
                       lookup_mode == 'typed' and not info.get('public') and not (typed_internal_exact or typed_private_exact or typed_own_params_exact or implicit_interface_exact) or
                       lookup_mode in ('base', 'this', 'typed') and info.get('static') or
                       lookup_mode == 'static_type' and (not info.get('static') or
                           target_owner != owner and not info.get('assembly_accessible')) or
                       static_context and not info.get('static') for info in infos):
                    continue
                candidate_signatures = generic_signatures if arity is not None else all_signatures
            else:
                candidate_signatures = generic_signatures if arity is not None else base_signatures if is_base else signatures
            if getattr(arguments, 'switch_ref_fields', False):
                if (lookup_mode != 'typed' or not receiver_reference or
                        bindings.resolve(receiver_reference) != target_owner or
                        len(methods.get((target_owner, target), ())) != 1 or len(targets) != 1):
                    continue
                info = method_info.get((target_owner, *rows_by_owner[target_owner][targets[0]][2:5]), {})
                if not info.get('public') or info.get('static') or info.get('override'):
                    continue
            if getattr(arguments, 'static_ref_position', False):
                if lookup_mode != 'static_type' or len(methods.get((target_owner, target), ())) != 1 or len(targets) != 1:
                    continue
                key = target_owner, *rows_by_owner[target_owner][targets[0]][2:5]
                sig, info = all_signatures.get(key), method_info.get(key, {})
                if (not info.get('static') or not info.get('assembly_accessible') or
                        sig is None or sig.generic_arity or sig.params or sig.constraints or any(sig.optional) or
                        list(sig) != list(arguments) or tuple(sig.modes) != tuple(arguments.modes)):
                    continue
            has_generic = any(method_info.get((target_owner, *rows_by_owner[target_owner][i][2:5]), {}).get('arity', 0)
                              for i in targets)
            target_id = select_overload(arguments, targets, {
                i: candidate_signatures.get((target_owner, rows_by_owner[target_owner][i][2],
                                   rows_by_owner[target_owner][i][3], rows_by_owner[target_owner][i][4]))
                for i in targets}, require_scalar=bool(source_tuple_item or lexical_outer_exact or static_nearest_exact or typed_nearest_exact or base_nearest_exact or typed_internal_exact or typed_private_exact or typed_own_params_exact or static_access_filtered or filtered_lookup or constrained_type or exact_source_out or has_generic or arity is not None or is_base and not lookup_mode or
                                                       (target_owner, target) in bindings.require_source_overload),
                bindings=bindings, receiver=receiver_reference, declaring=target_owner)
            if hasattr(arguments, 'captured_loop_scalar') and target_id is not None:
                key = target_owner, *rows_by_owner[target_owner][target_id][2:5]
                sig = candidate_signatures.get(key)
                if (not sig or sig.generic_arity or sig.params or sig.constraints or any(sig.modes) or
                        list(sig) != list(arguments)):
                    target_id = None
            if getattr(arguments, 'assigned_pattern_receiver', False) and target_id is not None:
                key = target_owner, *rows_by_owner[target_owner][target_id][2:5]
                sig = candidate_signatures.get(key)
                if (sig is None or sig.generic_arity or sig.params or sig.constraints or any(sig.modes) or
                        list(sig) != list(arguments)):
                    target_id = None
            if source_tuple_item and target_id is not None:
                # The tuple only proves the receiver type. Require the
                # selected public one-argument source member's exact closed
                # nominal slot, including an inherited class generic slot.
                key = target_owner, *rows_by_owner[target_owner][target_id][2:5]
                signature = candidate_signatures.get(key)
                info = method_info.get(key, {})
                formal = signature[0] if signature and len(signature) == 1 else None
                if formal and formal.startswith('!'):
                    formal = bindings.bound_value(receiver_reference, target_owner, formal)
                if (not receiver_reference or not info.get('public') or info.get('static') or not signature or
                        signature.generic_arity or signature.params or any(signature.modes) or
                        formal != arguments[0]):
                    target_id = None
            if target_id is not None and enclosing is not None:
                edges.append((target_owner, target_id, owner, enclosing, file, line, column, 0))
                if ((file, line, column, owner) in same_name_call_sites and
                        method_info.get((target_owner, *rows_by_owner[target_owner][target_id][2:5]), {}).get('static') is False):
                    value_call_sites.add((file, line, column, owner))
        for (receiver, target, owner, file, line, column, enclosing_line, enclosing_column,
             count, namespaces, arguments) in source_extensions:
            same_name = False
            external_name_reference = None
            if receiver[0] == 'name':
                caller, spelling, type_reference, instance = receiver[1]
                same_name = bool(instance and same_name_instance_type(caller, spelling, type_reference))
                external_name_reference = type_reference if instance else None
                receiver = ('member', (caller, spelling)) if instance else None
            reference = receiver_ref(receiver, owner)
            primitive = (reference[1][1:] if has_indexer(receiver) and reference and
                         reference[1].startswith('#') else None)
            if primitive in PRIMITIVES:
                location = extensions.resolve(target[1:], primitive, count, namespaces, arguments, bindings=bindings)
            else:
                source_type = receiver_target(receiver, owner)
                hierarchy = bindings.source_hierarchy(source_type) if source_type else None
                strict_collision = False
                if hierarchy:
                    if (bindings.kinds.get(source_type) not in ('class', 'struct', 'interface', 'record') or
                            any((parent, target) in methods or (parent, target) in nonmethods for parent in hierarchy)):
                        continue
                elif not bindings.external_extension_safe(reference, target[1:]):
                    if not bindings.external_extension_safe(reference, target[1:], count):
                        continue
                    strict_collision = True
                if strict_collision:
                    actual = '@external::' + reference[1].split('::', 1)[1]
                    location = extensions.resolve_external_nominal(target[1:], actual, count, namespaces, arguments, bindings)
                else:
                    location = extensions.resolve(target[1:], 'boxed', count, namespaces, arguments,
                                                  source_type, bindings, external_reference=reference if not source_type else None)
            if location:
                target_owner, target_file, target_line, target_column = location
                target_id = ids.get((target_owner, target_file, target_line, target_column))
                enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
                if target_id is not None and enclosing is not None:
                    edges.append((target_owner, target_id, owner, enclosing, file, line, column, 0))
                    if same_name:
                        value_call_sites.add((file, line, column, owner))
                    if bindings.same_external_nominal_type(reference, external_name_reference):
                        external_value_call_sites.add((file, line, column, owner))
        member_ids = {}
        for owner_key, rows in rows_by_owner.items():
            for i, (name, kind, *_) in enumerate(rows):
                if kind in ('Field', 'Property'):
                    member_ids.setdefault((owner_key, name), []).append(i)
        # Only member accesses which actually depend on a source call result
        # need a call-site map. Reuse the already selected symbol, not a new
        # name/count-only overload guess for the result receiver.
        result_sites = {receiver[1][0] for receiver, *_ in accesses if receiver[0] in ('bound_call_result', 'bound_local_call_result')}
        for producer_site, _, _, _, outer_site, _ in deferred_array_consumers + deferred_result_consumers:
            result_sites.update((producer_site,outer_site))
        for producer_site, _, _, _, _, outer_site, _ in deferred_local_scalar_extensions:
            result_sites.update((producer_site,outer_site))
        for root_site,arg_site,_,outer_site,_ in deferred_local_result_arguments:
            result_sites.update((root_site,arg_site,outer_site))
        for root_site,arg_site,_,_,outer_site,_ in deferred_local_external_pairs:
            result_sites.update((root_site,arg_site,outer_site))
        bound_results = {}
        if result_sites:
            for declaring, target_id, caller, _, source_file, source_line, source_column, kind in edges:
                site = caller, source_file, source_line, source_column
                if kind == 0 and site in result_sites:
                    bound_results.setdefault(site, set()).add((declaring, target_id))
        for producer_site, allowed, element, location, outer_site, enclosing_site in deferred_array_consumers:
            selected = bound_results.get(producer_site, ())
            if len(selected) != 1 or bound_results.get(outer_site):
                continue
            producer_owner, producer_id = next(iter(selected))
            producer_row = rows_by_owner[producer_owner][producer_id]
            if producer_row[1] != 'Method':
                continue
            producer_location = producer_owner,*producer_row[2:5]
            if producer_location not in allowed or extensions.array_returns.get(producer_location) != element:
                continue
            target_owner = location[0]
            target_id = ids.get(location)
            enclosing = ids.get(enclosing_site)
            owner,file,line,column = outer_site
            if target_id is not None and enclosing is not None:
                edges.append((target_owner,target_id,owner,enclosing,file,line,column,0))
                bound_results.setdefault(outer_site,set()).add((target_owner,target_id))
        for producer_site, name, arguments, namespaces, outer_site, enclosing_site in deferred_result_consumers:
            selected = bound_results.get(producer_site, ())
            if len(selected) != 1 or bound_results.get(outer_site):
                continue
            producer_owner, producer_id = next(iter(selected))
            producer_row = rows_by_owner[producer_owner][producer_id]
            if producer_row[1] != 'Method':
                continue
            producer_location = producer_owner, *producer_row[2:5]
            reference = bound_source_call_return(bindings, rows_by_owner, selected, exact_declaration=True)
            receiver_owner = bindings.resolve(reference)
            owner, file, line, column = outer_site
            location = None
            if (receiver_owner in bindings.classes and receiver_owner not in bindings.base_types and
                    receiver_owner not in bindings.incomplete_type_bases and not bindings.type_parameters.get(receiver_owner) and
                    not receiver_owner.startswith('file:') and '+' not in receiver_owner and
                    (receiver_owner,'.'+name) not in nonmethods and (receiver_owner,name) not in bindings.nested_names):
                group = methods.get((receiver_owner,'.'+name),())
                if len(group) == 1:
                    row = rows_by_owner[receiver_owner][group[0]]
                    key = receiver_owner, *row[2:5]
                    info = method_info.get(key,{})
                    sig = all_signatures.get(key)
                    if (info.get('public') and not info.get('static') and not info.get('override') and
                            info.get('supported') and sig is not None and not sig.generic_arity and
                            not sig.params and not sig.constraints and not any(sig.modes) and not any(sig.optional) and
                            len(sig)==len(arguments) and
                            (('!class-object' not in arguments and
                              select_overload(arguments,group,{group[0]:sig},require_scalar=True,bindings=bindings)==group[0]) or
                             (len(arguments)==2 and arguments[1]=='!class-object' and sig[1]=='object' and
                              sig[0].startswith('@external::') and
                              bindings.external_types.get(sig[0][11:],(None,))[0] in ('class','interface') and
                              sig[0][11:] not in bindings.types and bindings.implicit_conversion(arguments[0],sig[0])))):
                        location = key
            elif ('!class-object' not in arguments and producer_location in exact_object_results and namespaces and not extensions.static_import and
                    extensions.global_scope_complete and bindings.source_extension_inventory_complete and
                    extensions.cli_extension_absent(name,bindings,namespaces) and
                    bindings.external_extension_safe((owner,'external::System.Object'),name)):
                location = extensions.resolve(name,'object',len(arguments),namespaces,arguments,bindings=bindings,
                                               require_applicable=True)
            target_id = ids.get(location) if location else None
            enclosing = ids.get(enclosing_site)
            if target_id is not None and enclosing is not None:
                edges.append((location[0],target_id,owner,enclosing,file,line,column,0))
                bound_results.setdefault(outer_site,set()).add((location[0],target_id))
        for producer_site, getter, name, arguments, namespaces, outer_site, enclosing_site in deferred_local_scalar_extensions:
            if bound_results.get(outer_site):
                continue
            selected = bound_results.get(producer_site, ())
            reference = bound_source_call_return(bindings, rows_by_owner, selected, exact_declaration=True)
            receiver_owner = bindings.resolve(reference)
            owner,file,line,column = outer_site
            if (receiver_owner not in bindings.classes or receiver_owner in bindings.incomplete_type_bases or
                    bindings.scalar_member(receiver_owner,getter,owner,False,reference) != 'string' or
                    not bindings.external_extension_safe((owner,'external::System.String'),name)):
                continue
            # Only an explicit, unconstrained one-receiver generic group
            # whose exact string receiver and type arity are proved.
            candidates = [row for row in extensions.methods.get(name,()) if row[0] in namespaces and
                          extensions.extension_generic_arities.get(row[1]) == len(arguments.type_arguments) and row[9] == 0]
            if len(candidates) != 1:
                continue
            row = candidates[0]
            sig = row[10]
            if (row[2] != 'string' or sig is None or list(sig) != ['string'] or
                    sig.generic_arity != len(arguments.type_arguments) or sig.constraints or sig.params or
                    any(sig.optional) or any(sig.modes)):
                continue
            location = extensions.resolve(name,'string',0,namespaces,arguments,bindings=bindings)
            if location != row[1]:
                continue
            target_id, enclosing = ids.get(location), ids.get(enclosing_site)
            if target_id is not None and enclosing is not None:
                edges.append((location[0],target_id,owner,enclosing,file,line,column,0))
                bound_results.setdefault(outer_site,set()).add((location[0],target_id))
        for root_site,arg_site,name,namespaces,outer_site,enclosing_site in deferred_local_external_pairs:
            if bound_results.get(outer_site):
                continue
            selected = bound_results.get(root_site,())
            if len(selected) != 1 or selected != bound_results.get(arg_site,()):
                continue
            declaring, producer_id = next(iter(selected))
            row = rows_by_owner[declaring][producer_id]
            if row[1] != 'Method' or len(methods.get((declaring,row[0]),())) != 1:
                continue
            location = declaring,*row[2:5]
            info = method_info.get(location,{})
            sig = all_signatures.get(location)
            reference = exact_external_class_results.get(location)
            if (not reference or not info.get('supported') or not info.get('public') or
                    sig is None or sig.generic_arity or sig.constraints or any(sig.modes)):
                continue
            # Complete external class/member lookup plus complete extension
            # scope and a sole ordinary identity signature for BOTH operands.
            actual = '@' + reference[1]
            candidates = [r for r in extensions.methods.get(name,()) if r[0] in namespaces]
            if len(candidates) != 1:
                continue
            candidate = candidates[0]
            signature = candidate[10]
            if (signature is None or list(signature) != [actual,actual] or signature.generic_arity or
                    signature.params or signature.constraints or any(signature.modes) or any(signature.optional)):
                continue
            selected_extension = extensions.resolve_external_nominal(name,actual,1,namespaces,[actual],bindings)
            if selected_extension != candidate[1]:
                continue
            target_id = ids.get(selected_extension)
            enclosing = ids.get(enclosing_site)
            owner,file,line,column = outer_site
            if target_id is not None and enclosing is not None:
                edges.append((selected_extension[0],target_id,owner,enclosing,file,line,column,0))
                bound_results.setdefault(outer_site,set()).add((selected_extension[0],target_id))
        for root_site,arg_site,name,outer_site,enclosing_site in deferred_local_result_arguments:
            if bound_results.get(outer_site):
                continue
            root_reference = bound_source_call_return(bindings,rows_by_owner,bound_results.get(root_site,()),exact_declaration=True)
            argument = bound_source_call_return(bindings,rows_by_owner,bound_results.get(arg_site,()),exact_declaration=True)
            root_owner, actual_owner = bindings.resolve(root_reference), bindings.resolve(argument)
            if (root_owner not in bindings.classes or actual_owner not in bindings.classes or
                    bindings.type_parameters.get(root_owner) or bindings.type_parameters.get(actual_owner)):
                continue
            # The first source group on the exact constructed class path
            # must have one public ordinary method using its own class slot.
            # Both selected producer results fix the receiver and argument;
            # no inference of the argument from the formal is allowed.
            current,seen,location = root_owner,set(),None
            while current in bindings.classes and current not in seen and current not in bindings.incomplete_type_bases:
                seen.add(current)
                if ((current,'.'+name) in nonmethods or (current,name) in bindings.nested_names):
                    break
                group = methods.get((current,'.'+name),())
                if group:
                    if len(group)!=1 or not bindings.type_parameters.get(current):
                        break
                    row = rows_by_owner[current][group[0]]
                    key = current,*row[2:5]
                    info,sig = method_info.get(key,{}),all_signatures.get(key)
                    if (not info.get('public') or info.get('static') or info.get('override') or
                            not info.get('supported') or sig is None or len(sig)!=1 or sig.generic_arity or
                            sig.params or sig.constraints or any(sig.optional) or any(sig.modes) or
                            not sig[0].startswith('!') or sig[0][1:] not in bindings.type_parameters[current]):
                        break
                    formal = bindings.bound_value(root_reference,current,sig[0])
                    if formal and formal.startswith('@global::') and bindings.resolve((root_reference[0],formal[1:]))==actual_owner:
                        location = key
                    break
                current = bindings.resolve(bindings.bases.get(current),base=True)
            target_id = ids.get(location) if location else None
            enclosing = ids.get(enclosing_site)
            owner,file,line,column = outer_site
            if target_id is not None and enclosing is not None:
                edges.append((location[0],target_id,owner,enclosing,file,line,column,0))
                bound_results.setdefault(outer_site,set()).add((location[0],target_id))
        for receiver, name, owner, file, line, column, enclosing_line, enclosing_column, access in accesses:
            if receiver[0] in ('bound_call_result', 'bound_local_call_result'):
                site, fallback = receiver[1]
                selected = bound_results.get(site, ())
                reference = bound_source_call_return(bindings, rows_by_owner, selected,
                                                     exact_declaration=receiver[0] == 'bound_local_call_result')
                if reference:
                    receiver = 'type', reference
                elif not selected and fallback:
                    receiver = fallback
                else:
                    continue
            if receiver[0] == 'source_constant_context':
                scopes, qualifier, declaring = receiver[1]
                if ((declaring, name) not in constant_fields or any(
                        not bindings.unshadowed_qualifier(scope, qualifier, methods, nonmethods) for scope in scopes)):
                    continue
                receiver = 'static_field_constant', declaring
            if receiver[0] == 'relative_static_qualifier':
                caller, qualifier, declaring, fallback = receiver[1]
                if bindings.unshadowed_qualifier(caller, qualifier, methods, nonmethods, require_type_name=False):
                    receiver = ('static_field_constant', declaring)
                elif fallback:
                    receiver = fallback
                else:
                    continue
            unqualified = receiver[0] == 'unqualified'
            static_context = unqualified and receiver[1][1]
            static_qualified = False
            if receiver[0] == 'static_qualifier':
                caller, spelling, reference, fallback, root_reference, chain = receiver[1]
                if not bindings.unshadowed_qualifier(caller, spelling, methods, nonmethods):
                    target_owner = bindings.resolve_receiver(fallback)
                    same = same_name_instance_type(caller, spelling, reference) if not chain else None
                    if same:
                        declaring = bindings.member_owner(same, '.' + name, methods, nonmethods)
                        member_key = declaring, name
                        if member_key in bindings.static_readable or member_key in bindings.static_writable:
                            target_owner = same
                            static_qualified = True
                elif chain and (member := bindings.static_chain_reference(root_reference, chain, caller)):
                    target_owner = bindings.resolve(member)
                else:
                    target_owner = bindings.resolve(reference)
                    static_qualified = True
            elif receiver[0] == 'nested_open_member':
                target_owner = receiver[1]
            elif receiver[0] in ('nested_enum_constant', 'static_field_constant'):
                target_owner = receiver[1]
                static_qualified = True
            elif receiver[0] == 'static_call_result':
                reference, qualifier, called, count = receiver[1]
                declaring = bindings.resolve(reference)
                target_owner = None
                candidates = methods.get((declaring, '.' + called), ())
                entry = bindings.method_returns.get((declaring, called))
                if (declaring and declaring not in bindings.base_types and entry and entry[1] and
                        count is not None and entry[2][0] <= count <= entry[2][1] and
                        len(candidates) == 1 and (declaring, '.' + called) not in nonmethods and
                        bindings.unshadowed_qualifier(owner, qualifier, methods, nonmethods)):
                    row = rows_by_owner[declaring][candidates[0]]
                    info = method_info.get((declaring, *row[2:5]), {})
                    if info.get('assembly_accessible') or declaring == owner:
                        target_owner = bindings.resolve(entry[0])
            else:
                target_owner = receiver[1][0] if unqualified else receiver_target(receiver, owner)
                if not target_owner and not unqualified:
                    target_owner = bindings.constrained_interface_member_receiver(receiver, owner)
            receiver_owner = target_owner
            target_owner = bindings.member_owner(target_owner, '.' + name, methods, nonmethods)
            if (unqualified and not target_owner and receiver[1][3] and owner not in bindings.base_types and
                    (owner, '.' + name) not in methods and owner + '+' + name not in bindings.types):
                imports = [bindings.resolve(reference) for reference in receiver[1][3]]
                if all(imports):
                    candidates = {item for item in imports if (item, '.' + name) in nonmethods or
                                  (item, '.' + name) in methods}
                    if len(candidates) == 1:
                        target_owner = candidates.pop()
                        static_qualified = True
            key = target_owner, name
            if (owner, file, line, column) in constant_case_sites and key not in constant_fields:
                continue
            if unqualified and receiver[1][2]:
                reference = bindings.members.get(key)
                if reference and reference[1].removeprefix('global::').rsplit('.', 1)[-1] == name:
                    member_name, called, member_line, member_column, type_reference, call_count, point_argument, scalar_call_arguments = receiver[1][2]
                    same = same_name_instance_type(owner, name, type_reference)
                    # An exact public instance getter, event or zero-argument
                    # method requires the source value. Static/unknown members
                    # do not prove a source field/property read.
                    external_instance = (bindings.same_external_value_member(reference, type_reference, member_name,
                                                                             called, call_count, scalar_call_arguments) or
                                         called and (file, member_line, member_column, owner) in external_value_call_sites and
                                         bindings.same_external_nominal_type(reference, type_reference))
                    if not external_instance:
                        if not same or not member_name:
                            continue
                        if called:
                            if ((file, member_line, member_column, owner) not in value_call_sites and
                                    not bindings.source_class_point_to_client_value_read(same, member_name, point_argument)):
                                continue
                        else:
                            declaring = bindings.member_owner(same, '.' + member_name, methods, nonmethods)
                            if not (bindings.instance_accessible((declaring, member_name), owner, same) or
                                    bindings.instance_accessible((declaring, member_name), owner, same, write=True) or
                                    not declaring and (bindings.source_class_external_getter(same, member_name, owner) or
                                                       bindings.source_class_external_nominal_getter_exists(same, member_name))):
                                continue
            readable = bindings.instance_accessible(key, owner, receiver_owner, base_access=receiver[0] == 'base')
            writable = bindings.instance_accessible(key, owner, receiver_owner, write=True,
                                                    base_access=receiver[0] == 'base')
            if unqualified:
                if static_context:
                    readable = writable = False
                readable = readable or key in bindings.static_readable and (target_owner == owner or key in bindings.assembly_static_readable)
                writable = writable or key in bindings.static_writable and (target_owner == owner or key in bindings.assembly_static_writable)
            if static_qualified:
                readable = key in bindings.static_readable and (target_owner == owner or key in bindings.assembly_static_readable)
                writable = key in bindings.static_writable and (target_owner == owner or key in bindings.assembly_static_writable)
            constructor_static = constructor_assignments.get((owner, file, line, column))
            if (access == 2 and target_owner == owner and constructor_static is not None and
                    constructor_only_members.get(key) == constructor_static):
                writable = True
            if access == 1 and not readable or access == 2 and not writable or access == 3 and not (readable and writable):
                continue
            targets = member_ids.get((target_owner, '.' + name), [])
            enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
            if len(targets) == 1 and enclosing is not None:
                edges.append((target_owner, targets[0], owner, enclosing, file, line, column, access))
        for receiver, arguments, owner, file, line, column, enclosing_line, enclosing_column, access in indexer_accesses:
            match = indexer_match(receiver, arguments, owner, access)
            location = match[0] if match else None
            target_owner = location[0] if location else None
            target_id = ids.get(location) if location else None
            enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
            if target_id is not None and enclosing is not None:
                edges.append((target_owner, target_id, owner, enclosing, file, line, column, access))
        def initializer_null_proved(arguments, candidates):
            # A null literal cannot justify choosing a target in a competing
            # constructor group. Admit only one complete positional signature
            # with a known reference null conversion.
            if 'null' not in arguments:
                return True
            if len(candidates) != 1 or candidates[0][1] is None or len(candidates[0][1]) != len(arguments):
                return False
            signature = candidates[0][1]
            if all(actual != 'null' or formal in ('string', 'object')
                   for actual, formal in zip(arguments, signature)):
                return True
            # A known closed CLI class can consume null with every other
            # operand an exact identity. No ambiguity or unmodeled user
            # conversion enters the sole complete fixed constructor group.
            return (not signature.generic_arity and not signature.params and not signature.constraints and
                    not any(signature.modes) and not any(signature.optional) and
                    all((actual == formal if actual != 'null' else formal in ('string', 'object') or
                         formal.startswith('@external::') and not any(c in formal for c in ('<','!', '~', '?', '[', chr(96))) and
                         formal[11:] not in bindings.types and
                         bindings.external_types.get(formal[11:], (None,))[0] == 'class')
                        for actual, formal in zip(arguments, signature)))

        for enclosing_location, line, column, arguments, result in constructor_initializers:
            owner, file, _, _ = enclosing_location
            if arguments is None and result:
                reference = receiver_ref(result, owner)
                if reference and reference[1].startswith('#') and reference[1][1:] in PRIMITIVES:
                    arguments = [reference[1][1:]]
                elif reference:
                    target = bindings.resolve(reference)
                    if target in bindings.classes and not bindings.type_parameters.get(target):
                        arguments = ['@global::' + target.replace('+', '.')]
            if (arguments is None or any(getattr(arguments, 'names', ())) or
                    any(getattr(arguments, 'modes', ())) or '\x60' in owner):
                continue
            rows = [(location, signature) for location, signature, bounds in constructors.get(owner, ())
                    if bounds is None or bounds[0] <= len(arguments) <= bounds[1]]
            if (not rows or any(signature is None for _, signature in rows) or
                    not initializer_null_proved(arguments, rows)):
                continue
            locations = [location for location, _ in rows]
            signatures = {location: signature for location, signature in rows}
            chosen = select_overload(arguments, locations, signatures, require_scalar=True,
                                     bindings=bindings, declaring=owner)
            # A recursive constructor never proves a different overload.
            if chosen is not None and chosen != enclosing_location:
                target_id = ids.get(chosen)
                enclosing = ids.get(enclosing_location)
                if target_id is not None and enclosing is not None:
                    edges.append((owner, target_id, owner, enclosing, file, line, column, 0))
        for enclosing_location, line, column, arguments in base_initializers:
            owner, file, _, _ = enclosing_location
            if (owner in bindings.incomplete_type_bases or
                    any(getattr(arguments, 'names', ())) or any(getattr(arguments, 'modes', ()))):
                continue
            actual_base = bindings.bases.get(owner)
            target_owner = bindings.resolve(actual_base, base=True)
            if target_owner not in bindings.classes:
                continue
            # Include inaccessible but possibly applicable overloads in the
            # proof; never choose a different constructor to avoid visibility.
            candidates = [(loc, signature, accessible) for loc, signature, accessible, bounds
                          in base_constructors.get(target_owner, ())
                          if bounds is None or bounds[0] <= len(arguments) <= bounds[1]]
            if (not candidates or any(signature is None for _, signature, _ in candidates) or
                    not initializer_null_proved(arguments, candidates)):
                continue
            locations = [loc for loc, _, _ in candidates]
            signatures = {loc: signature for loc, signature, _ in candidates}
            chosen = select_overload(arguments, locations, signatures, require_scalar=True,
                                     bindings=bindings, receiver=actual_base, declaring=target_owner)
            if chosen is not None and any(loc == chosen and accessible for loc, _, accessible in candidates):
                target_id = ids.get(chosen)
                enclosing = ids.get(enclosing_location)
                if target_id is not None and enclosing is not None:
                    edges.append((target_owner, target_id, owner, enclosing, file, line, column, 0))
        for delegate, owner, file, line, column, enclosing_line, enclosing_column in delegate_invocations:
            # Do not look up by location: the NamedType and synthesized
            # method have the same Roslyn declaration location.
            targets = [i for i, row in enumerate(rows_by_owner[delegate])
                       if row[:2] == ('.Invoke', 'Method')]
            enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
            if len(targets) == 1 and enclosing is not None:
                edges.append((delegate, targets[0], owner, enclosing, file, line, column, 0))
        for synthetic, name, owner, file, line, column, enclosing_line, enclosing_column, kind in anonymous_accesses:
            location = min(anonymous_declarations[synthetic][name])
            target_id = ids.get((synthetic, *location))
            enclosing = ids.get((owner, file, enclosing_line, enclosing_column))
            if target_id is not None and enclosing is not None:
                edges.append((synthetic, target_id, owner, enclosing, file, line, column, kind))
        edge_groups = {owner: [] for owner in groups}
        for edge in edges:
            target_owner, _, owner, *_ = edge
            edge_groups[target_owner].append(edge)
            if owner != target_owner:
                edge_groups[owner].append(edge)
        filenames = set()
        for owner, rows in rows_by_owner.items():
            edges_here = edge_groups[owner]
            files = sorted({r[2] for r in rows} | {edge[4] for edge in edges_here} |
                           {location[0] for declarations in anonymous_declarations.get(owner, {}).values()
                            for location in declarations})
            file_ids = {file: i for i, file in enumerate(files)}
            members = []
            for name, kind, file, line, column in rows:
                counts[kind] += 1
                locations = anonymous_declarations.get(owner, {}).get(name, {(file, line, column)})
                members.append([name, kind, [[file_ids[f], l, c] for f, l, c in sorted(locations)],
                                None, 0, None, None, [], None])
            foreign = sorted({(other, i) for target_owner, target, source_owner, source, *_ in edges_here
                              for other, i in ((target_owner, target), (source_owner, source)) if other != owner})
            foreign_ids = {key: -1 - i for i, key in enumerate(foreign)}
            foreign_types = sorted({other for other, _ in foreign})
            type_ids = {name: i for i, name in enumerate(foreign_types)}
            foreign_rows = [[type_ids[other], rows_by_owner[other][i][0], rows_by_owner[other][i][1], None]
                            for other, i in foreign]
            def endpoint(other, i):
                return i if other == owner else foreign_ids[(other, i)]
            references = sorted([endpoint(target_owner, target), file_ids[file], line, column,
                                 endpoint(source_owner, source), kind]
                                for target_owner, target, source_owner, source, file, line, column, kind in edges_here)
            reference_count += len(references)
            shard = {'Type': owner, 'Files': files, 'Types': foreign_types, 'Strings': [],
                     'Members': members, 'Foreign': foreign_rows, 'References': references}
            raw = json.dumps(shard, ensure_ascii=False, separators=(',', ':')).encode()
            filename = hashlib.sha256(owner.encode()).hexdigest()[:32] + '.json'
            if filename in filenames:
                raise ValueError('Type shard filename collision.')
            filenames.add(filename)
            (folder / 'types' / filename).write_bytes(raw)
            parent = owner.rsplit('+', 1)[0] if '+' in owner else None
            entries.append([owner, 'types/' + filename, None, [], parent,
                            hashlib.sha256(raw).hexdigest(), len(rows), len(references), files])
        reference_count = len(edges)
        manifest = {
            'Format': 2, 'Revision': 5, 'FingerprintMode': 'project-tree-v2',
            'SourceRoot': os.path.relpath(root, output).replace('\\', '/'),
            'SourceCommit': commit, 'SourceFingerprint': fingerprint, 'IsDirty': dirty,
            'Project': project.name, 'Engine': 'PythonTreeSitter', 'AnalysisLevel': 'Syntax',
            'ReferenceOrder': 'target',
            'Scope': 'Evaluated Compile list and DefineConstants. Source type, inheritance, member and overload candidates with restricted external type metadata. Full C# semantic binding is not guaranteed.',
            'CompilerErrors': [], 'WorkspaceDiagnostics': [], 'UnresolvedCandidates': 0,
            'PythonSyntaxSources': sources, 'PythonDefineConstants': symbols, 'ReferenceAssemblies': reference_hashes,
            **({'PythonFileModelCache': persistent.stats()} if persistent is not None else {}),
            **({'PythonAssemblyMetadataCache': metadata_cache.stats()} if metadata_cache is not None else {}),
            'CompileListVerified': False,
            **({'EvaluatedGraphReuse':{'Profile':evaluated_guard.proof['Profile'],
                                      'SealSha256':evaluated_guard.seal_hash,'FreshCompilerClaim':False}}
               if evaluated_guard is not None else {}),
            'Kinds': ['SyntaxInvocation', 'SyntaxRead', 'SyntaxWrite', 'SyntaxReadWrite'],
            'Flags': {}, 'SymbolKinds': dict(counts), 'FileCount': len(sources),
            'SymbolCount': sum(counts.values()), 'ReferenceCount': reference_count, 'Types': entries,
        }
        (folder / 'index.json').write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        if request_hints is not None:
            from csharp_external_receiver_hints import collect,document
            staged_hints=document(manifest,(folder / 'index.json').read_bytes(),evidence['sha256'],
                                  collect(bindings,calls,accesses,edges,hint_calls),
                                  source_collisions=bindings.types & bindings.external_types.keys())
        # Reject changes observed while indexing before publishing the new directory.
        if git('rev-parse', 'HEAD') != commit or any(
                hashlib.sha256((root / file).read_bytes()).hexdigest() != digest for file, digest in sources.items()):
            raise ValueError('Source changed during indexing.')
        if any(not Path(file).is_file() or hashlib.sha256(Path(file).read_bytes()).hexdigest() != digest
               for file, digest in reference_hashes.items()):
            raise ValueError('Reference assembly changed during indexing.')
        lock = output.parent / '.python-syntax.lock'
        with lock.open('x') as handle:
            handle.write(str(os.getpid()))
        try:
            if evaluated_guard is not None:
                evaluated_guard(sources,reference_hashes,evidence['sha256'])
            if output.is_symlink() or output.parent.is_symlink():
                raise ValueError('Refusing linked output directory.')
            if output.exists():
                if not replace:
                    raise ValueError('Output already exists: ' + str(output))
                validate_previous(output, project, root)
                backup = Path(tempfile.mkdtemp(prefix='.python-syntax-backup-', dir=output.parent))
                previous = backup / 'previous'
                published = False
                try:
                    output.rename(previous)
                    try:
                        folder.rename(output)
                        published = True
                    except BaseException:
                        previous.rename(output)
                        raise
                finally:
                    if published:
                        shutil.rmtree(previous)
                    if not any(backup.iterdir()):
                        backup.rmdir()
            else:
                folder.rename(output)
        finally:
            lock.unlink()
    if request_hints is not None:
        request_hints.clear()
        request_hints.update(staged_hints)
    return output / 'index.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--evaluated', type=Path, required=True)
    parser.add_argument('--replace', action='store_true', help='Replace a verified previous Python syntax index')
    parser.add_argument('--model-cache', type=Path, help='Reuse syntax models and exact CLR metadata (not binding results)')
    parser.add_argument('--receiver-hints', type=Path, help='Write advisory external receiver request hints to a new sidecar')
    args = parser.parse_args()
    try:
        hints={} if args.receiver_hints is not None else None
        if hints is not None:
            sidecar=args.receiver_hints
            source_index=args.project.resolve().parent/'analysis-out'/'python-syntax'
            if (sidecar.exists() or sidecar.is_symlink() or sidecar.parent.is_symlink() or not sidecar.parent.is_dir() or
                    sidecar.resolve().is_relative_to(source_index)):
                raise ValueError('Receiver hints must be a new file outside the V2 directory.')
        index=build_index(args.project, args.evaluated, args.replace, args.model_cache,request_hints=hints)
        if hints is not None:
            with sidecar.open('x',encoding='utf-8') as stream:
                json.dump(hints,stream,sort_keys=True,separators=(',',':'))
                stream.write('\n')
        print(index)
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Syntax index failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
