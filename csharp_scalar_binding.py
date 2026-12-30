"""Restricted scalar overload candidates for the syntax index. Never authorizes edits."""
import re

from csharp_method_candidates import SCALAR_TYPES, scalar_best


def text(node, raw, codec):
    return raw[node.start_byte:node.end_byte].decode(codec)


def scalar_signature(method, raw, codec, allow_static=False, allow_generic=False):
    if any(c.type in ('explicit_interface_specifier', 'type_parameter_constraints_clause') or
           c.type == 'type_parameter_list' and not allow_generic or
           not allow_static and c.type == 'modifier' and text(c, raw, codec) == 'static' for c in method.named_children):
        return None
    parameters = method.child_by_field_name('parameters')
    if not parameters or any(c.type == 'params' for c in parameters.children):
        return None
    result = []
    for parameter in parameters.named_children:
        if parameter.type == 'comment':
            continue
        if parameter.type != 'parameter' or any(c.type in ('modifier', '=') for c in parameter.children):
            return None
        kind = parameter.child_by_field_name('type')
        if not kind or kind.type != 'predefined_type' or text(kind, raw, codec) not in SCALAR_TYPES:
            return None
        result.append(text(kind, raw, codec))
    return result


def scalar_arguments(invocation, method, raw, codec, bindings=None):
    parameters = method.child_by_field_name('parameters')
    names = {}
    for parameter in parameters.named_children if parameters else ():
        if parameter.type != 'parameter' or any(c.type == 'modifier' for c in parameter.children):
            continue
        name, kind = parameter.child_by_field_name('name'), parameter.child_by_field_name('type')
        if name and kind and kind.type == 'predefined_type' and text(kind, raw, codec) in SCALAR_TYPES:
            names[text(name, raw, codec).removeprefix('@')] = text(kind, raw, codec)

    blocks, current = [], invocation
    while current != method:
        current = current.parent
        if not current or current.type in ('lambda_expression', 'anonymous_method_expression',
                'local_function_statement', 'for_statement', 'foreach_statement', 'using_statement',
                'catch_clause', 'switch_statement'):
            return None
        if current.type == 'block':
            blocks.append(current)
    if bindings is None:
        from csharp_receiver_binding import ReceiverBindings
        bindings = ReceiverBindings(())

    def identifier_type(spelling):
        for block in blocks:
            entry = bindings.local_declarations(block, raw, codec).get(spelling)
            if not entry:
                continue
            statement, declaration, _, _ = entry
            kind = declaration.named_children[0]
            supported = (kind.type == 'predefined_type' and text(kind, raw, codec) in SCALAR_TYPES and
                         all(c.type in ('variable_declaration', ';') for c in statement.children) and
                         statement.end_byte <= invocation.start_byte)
            return text(kind, raw, codec) if supported else None
        return names.get(spelling)

    def expression(node):
        while node.type == 'parenthesized_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if len(children) != 1:
                return None
            node = children[0]
        if node.type == 'cast_expression':
            kind = node.child_by_field_name('type')
            return text(kind, raw, codec) if kind and kind.type == 'predefined_type' and text(kind, raw, codec) in SCALAR_TYPES else None
        spelling = text(node, raw, codec)
        if node.type == 'interpolated_string_expression':
            return 'string'
        if node.type == 'binary_expression':
            operator = node.child_by_field_name('operator')
            if not operator or text(operator, raw, codec) != '+':
                return None
            left = expression(node.child_by_field_name('left'))
            right = expression(node.child_by_field_name('right'))
            return 'string' if left in SCALAR_TYPES and right in SCALAR_TYPES and 'string' in (left, right) else None
        if node.type == 'identifier':
            return identifier_type(spelling.removeprefix('@'))
        if node.type == 'prefix_unary_expression':
            children = [c for c in node.named_children if c.type != 'comment']
            if (node.children[0].type not in ('+', '-') or len(children) != 1 or
                    children[0].type not in ('integer_literal', 'real_literal')):
                return None
            return expression(children[0])
        if node.type == 'integer_literal' and len(spelling) <= 32:
            spelling = spelling.replace('_', '')
            match = re.fullmatch(r'(0[xX][0-9a-fA-F]+|0[bB][01]+|[0-9]+)([lL]?)', spelling)
            if not match:
                return None
            digits, suffix = match.groups()
            base = 16 if digits[:2].lower() == '0x' else 2 if digits[:2].lower() == '0b' else 10
            number = int(digits[2:] if base != 10 else digits, base)
            return ('long' if number <= 9223372036854775807 else None) if suffix else (
                'int' if number <= 2147483647 else None)
        if node.type == 'real_literal' and re.fullmatch(
                r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[fFdDmM]?', spelling):
            return {'f': 'float', 'm': 'decimal'}.get(spelling[-1].lower(), 'double')
        kind = {'string_literal': 'string', 'verbatim_string_literal': 'string', 'raw_string_literal': 'string',
                'boolean_literal': 'bool', 'character_literal': 'char'}.get(node.type)
        return None if kind == 'string' and spelling.lower().endswith('u8') else kind

    arguments = invocation.child_by_field_name('arguments')
    if not arguments:
        return None
    result = []
    for argument in arguments.named_children:
        if argument.type == 'comment':
            continue
        if (argument.type != 'argument' or argument.child_by_field_name('name') or
                any(c.type in ('ref', 'out', 'in') for c in argument.children) or len(argument.named_children) != 1):
            return None
        kind = expression(argument.named_children[0])
        if kind is None:
            return None
        result.append(kind)
    return result


def select_overload(arguments, targets, signatures, require_scalar=False):
    if len(targets) == 1 and not require_scalar:
        return targets[0]
    winner = scalar_best(arguments, [signatures.get(target) for target in targets])
    return targets[winner] if winner is not None else None
